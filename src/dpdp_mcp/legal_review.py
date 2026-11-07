"""AI legal review: challenge the scanner's checks and legal assumptions against the stored legal text.

`audit.py` asks "does each catalog entry summarise the law accurately?". This module asks a harder question:
"is what each check demands actually required by the law, or is it our interpretation?"

It produces a memo for a human lawyer. It is NOT legal advice and NOT a legal review: it never edits the catalog and
never changes `legal_review_status`. Every 'stated' or 'reasonable_inference' classification must quote the legal
text, and that quote is verified in code. Anything else is downgraded to 'unverified'.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
from importlib import resources

import yaml

from . import legal_store as ls
from . import llm
from .audit import _act_section, _rule_nums
from .judge import _legal_block, quote_in_text

CLASSES = ["stated", "reasonable_inference", "debatable", "unsupported"]
NEEDS_QUOTE = ("stated", "reasonable_inference")
CHUNK = 12
MAX_ROUNDS = 3

SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "classification": {"type": "string", "enum": CLASSES},
            "reasoning": {"type": "string"},
            "quote": {"type": "string"},
            "severity_appropriate": {"type": "boolean"},
            "suggested_change": {"type": "string"},
            "question_for_counsel": {"type": "string"},
        },
        "required": ["id", "classification", "reasoning", "quote", "severity_appropriate", "suggested_change",
                     "question_for_counsel"],
        "additionalProperties": False,
    }}},
    "required": ["items"],
    "additionalProperties": False,
}

SYSTEM_HEAD = """You are acting as a sceptical senior Indian data-protection lawyer reviewing a compliance scanner before it is used with clients. Your job is to find where the tool claims more than the law says. Do not be agreeable: an unsupported claim on a client report is the worst outcome.

For each <item>, decide how the claim relates to the <legal_text> blocks it cites:
  stated                the text expressly requires what the item demands;
  reasonable_inference  not express, but the natural reading of the text supports it;
  debatable             a careful lawyer could reasonably argue either way, or it depends on guidance, case law or facts not in the text;
  unsupported           the text does not support it, or the item overstates or misapplies it.

Rules:
- Use only the legal text provided. Never cite case law, regulator guidance or foreign law (such as GDPR) as authority. If the answer depends on them, classify as debatable and say so.
- Keep what the law requires apart from good practice. Good practice presented as a legal gap is 'unsupported', and suggested_change should propose making it advisory.
- quote: copy a passage VERBATIM (under 400 characters) from the legal text that best supports your classification. Required for stated and reasonable_inference. For debatable and unsupported, give the closest relevant passage, or an empty string if there is none.
- reasoning: at most three sentences, tied to specific wording.
- severity_appropriate: for checks, whether the severity fits what the law says. For assumptions, use true.
- suggested_change: a concrete fix to the item, or an empty string if none is needed.
- question_for_counsel: the precise question a human lawyer should answer, or an empty string if the text is clear.
- Legal text marked kind="secondary" is an unofficial copy of the Act.
- Return exactly one result per item id."""


def load_assumptions() -> list[dict]:
    text = resources.files("dpdp_mcp").joinpath("assumptions.yaml").read_text(encoding="utf-8")
    return yaml.safe_load(text)["assumptions"]


def _provision_refs(provisions: list[str]) -> list[str]:
    refs: list[str] = []
    for pid in provisions:
        rules = _rule_nums(pid)
        section = _act_section(pid)
        refs += [f"rule:{n}" for n in rules] or ([f"act:{section}"] if section and section <= 19 else [])
    return list(dict.fromkeys(refs))


def gather(catalog: dict) -> list[dict]:
    """All reviewable items: the 32 checks and the explicit assumptions, each with the legal text it rests on."""
    items = []
    for c in catalog["checks"]:
        claim = (f"Check: {c['title']}. "
                 + (f"Requirement applied: {c['requirement']} " if c.get("requirement") else "")
                 + f"Fix it recommends: {c['remediation']} Severity: {c['severity']}."
                 + (" Reported as advisory only." if c.get("advisory") else " A failure is reported as a gap."))
        refs = list(dict.fromkeys(c.get("legal_basis", []) + _provision_refs(c["provisions"])))
        items.append({"id": c["id"], "kind": "check", "claim": claim, "refs": refs})
    items += [{"id": a["id"], "kind": "assumption", "claim": a["claim"], "refs": a["legal_basis"],
               "affects": a.get("affects", [])} for a in load_assumptions()]
    return items


def _prompt(items: list[dict]) -> tuple[str, str, dict[str, str]]:
    texts: dict[str, str] = {}
    blocks = []
    for ref in dict.fromkeys(r for i in items for r in i["refs"]):
        _, attrs, text = _legal_block(ref)
        texts[ref] = text
        blocks.append(f'<legal_text id="{ref}" {attrs}>\n{text}\n</legal_text>')
    legal = "\n".join(blocks)
    body = "\n".join(f'<item id="{i["id"]}" kind="{i["kind"]}" legal_text_ids="{",".join(i["refs"])}">{i["claim"]}</item>'
                     for i in items)
    return (f"{SYSTEM_HEAD}\n\n<legal_texts>\n{legal}\n</legal_texts>",
            f"<items>\n{body}\n</items>\n\nReview every item.", texts)


def _verify(items: list[dict], raw: list[dict], texts: dict[str, str]) -> list[dict]:
    by_id = {i["id"]: i for i in items}
    out, done = [], set()
    for r in raw:
        item = by_id.get(r.get("id"))
        if not item or item["id"] in done or r.get("classification") not in CLASSES:
            continue
        done.add(item["id"])
        legal = " ".join(texts[k] for k in item["refs"])
        verified = quote_in_text(r.get("quote", ""), legal)
        status = r["classification"]
        if status in NEEDS_QUOTE and not verified:
            status = "unverified"      # claimed support it couldn't quote: treat as unreviewed, never as confirmed
        out.append({"id": item["id"], "kind": item["kind"], "claim": item["claim"], "affects": item.get("affects", []),
                    "status": status, "model_classification": r["classification"], "quote_verified": verified,
                    "quote": r.get("quote", "") if verified else "", "reasoning": r.get("reasoning", ""),
                    "severity_appropriate": r.get("severity_appropriate", True),
                    "suggested_change": r.get("suggested_change", ""),
                    "question_for_counsel": r.get("question_for_counsel", "")})
    return out


def review(catalog: dict | None = None, client=None, write: bool = True) -> dict:
    from .report import load_catalog
    catalog = catalog or load_catalog()
    if client is None and not llm.credentials_present():
        return {"status": "unavailable", "detail": "No credentials found. Set ANTHROPIC_API_KEY or run `ant auth login`."}
    try:
        client = client or llm.get_client()
        items = gather(catalog)
        usage = dict.fromkeys(("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"), 0)
        results: list[dict] = []
        for start in range(0, len(items), CHUNK):
            pending = items[start:start + CHUNK]
            for _ in range(MAX_ROUNDS):      # the model sometimes stops early on a list: re-ask for what it skipped
                if not pending:
                    break
                system_text, user_text, texts = _prompt(pending)
                data, used = llm.call_json(client, system_text, user_text, SCHEMA)
                for k in usage:
                    usage[k] += used.get(k, 0)
                got = _verify(pending, data.get("items", []), texts)
                results += got
                answered = {g["id"] for g in got}
                pending = [i for i in pending if i["id"] not in answered]
            results += [{"id": i["id"], "kind": i["kind"], "claim": i["claim"], "affects": i.get("affects", []),
                         "status": "not_reviewed", "model_classification": "", "quote_verified": False, "quote": "",
                         "reasoning": "", "severity_appropriate": True, "suggested_change": "", "question_for_counsel": ""}
                        for i in pending]
    except Exception as e:
        return {"status": "error", "detail": f"{type(e).__name__}: {str(e)[:300]}"}
    counts = {s: sum(1 for r in results if r["status"] == s) for s in CLASSES + ["unverified", "not_reviewed"]}
    rep = {"status": "ok", "reviewed_on": dt.date.today().isoformat(), "model": llm.model(),
           "catalog_version": catalog["meta"]["catalog_version"], "counts": counts, "usage": usage, "results": results,
           "legal_sources": [f"{d['id']} ({d['kind']})" for d in ls.verify_store() if d["status"] == "ok"]}
    if write:
        d = ls.store_dir() / "proposals"
        d.mkdir(parents=True, exist_ok=True)
        stem = f"legal-review-{rep['reviewed_on']}-v{rep['catalog_version']}"      # version has dots: no with_suffix
        (d / f"{stem}.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
        (d / f"{stem}.md").write_text(memo(rep), encoding="utf-8")
        rep["written_to"] = str(d / f"{stem}.md")
    return rep


def memo(rep: dict) -> str:
    """A memo for a human lawyer: what to look at first, and the exact questions to answer."""
    c = rep["counts"]
    L = ["# DPDP scanner: AI legal review memo", "",
         f"_{rep['reviewed_on']} · {rep['model']} · catalog v{rep['catalog_version']}_", "",
         "> **Not legal advice and not a legal review.** Prepared by an AI model acting in a reviewer role, using only the "
         "stored legal text, for a qualified lawyer to check. Corrigendum G.S.R. 892(E), any 2026 amendments, case law and "
         "regulator guidance were not considered. The Act text is an unofficial copy.", "",
         f"**Result:** {c['stated']} stated · {c['reasonable_inference']} reasonable inference · {c['debatable']} debatable · "
         f"{c['unsupported']} unsupported · {c['unverified']} unverified · {c['not_reviewed']} not reviewed", ""]
    for status, title in (("unsupported", "Unsupported: fix or downgrade first"), ("debatable", "Debatable: needs a lawyer's view"),
                          ("unverified", "Unverified: support claimed but not quotable"), ("not_reviewed", "Not reviewed")):
        rows = [r for r in rep["results"] if r["status"] == status]
        if not rows:
            continue
        L += [f"## {title} ({len(rows)})", ""]
        for r in rows:
            L += [f"### {r['id']}", "", f"**Claim:** {r['claim']}", ""]
            if r["affects"]:
                L += [f"**Affects:** {', '.join(r['affects'])}", ""]
            if r["reasoning"]:
                L += [f"**Reasoning:** {r['reasoning']}", ""]
            if r["quote"]:
                L += [f"> {' '.join(r['quote'].split())}", ""]
            if r["suggested_change"]:
                L += [f"**Suggested change:** {r['suggested_change']}", ""]
            if r["question_for_counsel"]:
                L += [f"**Question for counsel:** {r['question_for_counsel']}", ""]
    sev = [r for r in rep["results"] if r["kind"] == "check" and not r["severity_appropriate"]]
    if sev:
        L += ["## Severity to reconsider", ""] + [f"- **{r['id']}:** {r['suggested_change'] or r['reasoning']}" for r in sev] + [""]
    ok = [r for r in rep["results"] if r["status"] in NEEDS_QUOTE]
    if ok:
        L += ["## Supported by the text (spot-check)", "", "| Item | Classification | Quote |", "|---|---|---|"]
        L += [f"| {r['id']} | {r['status']} | {' '.join(r['quote'].split())[:150].replace('|', '/')} |" for r in ok]
        L.append("")
    return "\n".join(L)


def summarise(rep: dict) -> str:
    if rep["status"] != "ok":
        return f"Legal review {rep['status']}: {rep['detail']}"
    c = rep["counts"]
    L = [f"AI legal review ({rep['model']}, catalog v{rep['catalog_version']}). Not legal advice; for a qualified lawyer to check.",
         f"stated {c['stated']} · inference {c['reasonable_inference']} · debatable {c['debatable']} · unsupported {c['unsupported']} · "
         f"unverified {c['unverified']} · not reviewed {c['not_reviewed']}"]
    for r in rep["results"]:
        if r["status"] in ("unsupported", "debatable", "unverified"):
            L.append(f"\n[{r['status']}] {r['id']}: {re.sub(r'^Check: ', '', r['claim'])[:110]}\n  {r['reasoning'][:300]}")
    if rep.get("written_to"):
        L.append(f"\nFull memo: {rep['written_to']}")
    return "\n".join(L)


if __name__ == "__main__":
    print(summarise(review()))
    sys.exit(0)
