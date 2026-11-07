"""LLM audit of catalog.yaml against the official legal text in the store.

This replaces re-reading the law by hand each time it changes: Claude compares every catalog entry with the
rule/section it summarises and reports discrepancies (wrong figures, missing obligations, overstated scope).
Each reported issue must quote the legal text verbatim and the code verifies that quote.

It PROPOSES; it never edits catalog.yaml. Proposals are written to <store>/proposals/ for a person to approve.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys

from . import legal_store as ls
from . import llm
from .judge import _esc, quote_in_text

ISSUE_TYPES = ["wrong_figure", "missing_obligation", "overstated", "wrong_scope", "other"]
SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "verdict": {"type": "string", "enum": ["consistent", "discrepancy"]},
            "issues": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": ISSUE_TYPES},
                    "catalog_says": {"type": "string"},
                    "legal_text_says": {"type": "string"},
                    "quote": {"type": "string"},
                },
                "required": ["type", "catalog_says", "legal_text_says", "quote"],
                "additionalProperties": False,
            }},
            "suggested_title": {"type": "string"},
            "suggested_manual": {"type": "string"},
        },
        "required": ["id", "verdict", "issues", "suggested_title", "suggested_manual"],
        "additionalProperties": False,
    }}},
    "required": ["items"],
    "additionalProperties": False,
}

SYSTEM_HEAD = """You audit entries of a compliance catalog against the legal text they summarise (India's DPDP Act 2023 and DPDP Rules 2025).

For each <catalog_item>, compare its title, manual_evidence and why-not-covered note with the <legal_text> blocks it cites:
- Report a discrepancy only when you can point to specific legal text: a wrong or missing figure (days, hours, years, amounts, thresholds), an obligation the legal text imposes that the entry omits and that matters for compliance, a claim broader or narrower than the text supports, or the wrong party/scope.
- Do not flag stylistic compression. An entry may summarise; it may not misstate.
- For every issue give a quote copied VERBATIM (under 400 characters) from the cited legal text. If you cannot quote supporting text, do not report the issue.
- verdict is 'consistent' when there are no issues. suggested_title / suggested_manual: give a corrected replacement ONLY when the verdict is 'discrepancy' (otherwise empty strings), keeping the entry's style and staying faithful to the legal text.
- Legal text marked kind="secondary" is an unofficial copy; mention that in an issue's legal_text_says if it matters.
- Return exactly one result per catalog_item id."""


def _rule_nums(pid: str) -> list[int]:
    m = re.fullmatch(r"R(\d+)(?:-(\d+))?", pid)
    if not m:
        return []
    a, b = int(m.group(1)), int(m.group(2) or m.group(1))
    return list(range(a, b + 1))


def _act_section(pid: str) -> int | None:
    m = re.match(r"S(\d+)", pid)
    return int(m.group(1)) if m else None


def gather(catalog: dict) -> dict[str, dict]:
    """Group provisions by the legal document they cite: {'rules': {...}, 'act': {...}} with items + texts."""
    groups = {"rules": {"items": [], "texts": {}}, "act": {"items": [], "texts": {}}}
    for p in catalog["provisions"]:
        nums = _rule_nums(p["id"])
        sec = _act_section(p["id"])
        if nums:
            g, refs = groups["rules"], []
            for n in nums:
                g["texts"][f"rule:{n}"] = ("official", f"DPDP Rules 2025, Rule {n}", ls.get_rule(n)["text"])
                refs.append(f"rule:{n}")
        elif sec and sec <= 19:
            g, refs = groups["act"], [f"act:{sec}"]
            g["texts"][f"act:{sec}"] = ("secondary", f"DPDP Act 2023, section {sec}", ls.get_act_section(sec)["text"])
        else:
            continue
        g["items"].append({"id": p["id"], "ref": p["ref"], "title": p["title"], "manual_evidence": p.get("manual", ""),
                           "why_not_covered": p.get("why", ""), "legal_text_ids": refs})
    return groups


def _prompt(group: dict) -> tuple[str, str]:
    legal = "\n".join(f'<legal_text id="{k}" kind="{kind}" label="{label}">\n{text}\n</legal_text>'
                      for k, (kind, label, text) in group["texts"].items())
    items = "\n".join(
        f'<catalog_item id="{i["id"]}" ref="{_esc(i["ref"])}" legal_text_ids="{",".join(i["legal_text_ids"])}">\n'
        f'title: {i["title"]}\nmanual_evidence: {i["manual_evidence"]}\nwhy_not_covered: {i["why_not_covered"]}\n</catalog_item>'
        for i in group["items"])
    return (f"{SYSTEM_HEAD}\n\n<legal_texts>\n{legal}\n</legal_texts>",
            f"<catalog_items>\n{items}\n</catalog_items>\n\nAudit every catalog item.")


def _subgroup(group: dict, ids: set[str]) -> dict:
    items = [i for i in group["items"] if i["id"] in ids]
    needed = {k for i in items for k in i["legal_text_ids"]}
    return {"items": items, "texts": {k: v for k, v in group["texts"].items() if k in needed}}


MAX_ROUNDS = 3   # the model sometimes stops early on a long list; re-ask for whatever it skipped


def _audit_group(client, group: dict, usage_total: dict) -> list[dict]:
    """Audit one group, re-asking (up to MAX_ROUNDS) for any items the model did not answer."""
    pending = {i["id"] for i in group["items"]}
    answered: list[dict] = []
    for _ in range(MAX_ROUNDS):
        if not pending:
            break
        sub = _subgroup(group, pending)
        system_text, user_text = _prompt(sub)
        data, usage = llm.call_json(client, system_text, user_text, SCHEMA)
        for k in usage_total:
            usage_total[k] += usage.get(k, 0)
        got = [r for r in _verify(sub, data.get("items", [])) if r["status"] != "not_audited"]
        answered += got
        pending -= {r["id"] for r in got}
    by_id = {i["id"]: i for i in group["items"]}
    return answered + [{"id": m, "ref": by_id[m]["ref"], "status": "not_audited", "issues": [],
                        "current_title": by_id[m]["title"], "suggested_title": "", "suggested_manual": ""}
                       for m in sorted(pending)]


def _verify(group: dict, raw: list[dict]) -> list[dict]:
    by_id = {i["id"]: i for i in group["items"]}
    out = []
    for r in raw:
        item = by_id.get(r.get("id"))
        if not item:
            continue
        legal = " ".join(group["texts"][k][2] for k in item["legal_text_ids"])
        issues = [{**iss, "quote_verified": quote_in_text(iss["quote"], legal)} for iss in r.get("issues", [])]
        verified = [i for i in issues if i["quote_verified"]]
        if r["verdict"] == "consistent" or not issues:
            status = "consistent"
        elif verified:
            status = "discrepancy"
        else:
            status = "unverified"      # model alleged a problem but could not quote the law: do not act on it
        out.append({"id": item["id"], "ref": item["ref"], "status": status, "issues": issues,
                    "current_title": item["title"],
                    "suggested_title": r.get("suggested_title", "") if status == "discrepancy" else "",
                    "suggested_manual": r.get("suggested_manual", "") if status == "discrepancy" else ""})
    missing = [i["id"] for i in group["items"] if i["id"] not in {o["id"] for o in out}]
    out += [{"id": m, "ref": by_id[m]["ref"], "status": "not_audited", "issues": [], "current_title": by_id[m]["title"],
             "suggested_title": "", "suggested_manual": ""} for m in missing]
    return out


def audit_catalog(catalog: dict | None = None, client=None, write: bool = True) -> dict:
    from .report import load_catalog
    catalog = catalog or load_catalog()
    if client is None and not llm.credentials_present():
        return {"status": "unavailable",
                "detail": "No credentials found. Either run `ant auth login` (no key to manage) or set ANTHROPIC_API_KEY "
                          "in the shell that runs the server."}
    try:
        client = client or llm.get_client()
        results = []
        usage_total = dict.fromkeys(("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"), 0)
        for name, group in gather(catalog).items():
            if not group["items"]:
                continue
            results += [{**r, "group": name} for r in _audit_group(client, group, usage_total)]
    except Exception as e:
        return {"status": "error", "detail": f"{type(e).__name__}: {str(e)[:300]}"}
    counts = {s: sum(1 for r in results if r["status"] == s)
              for s in ("consistent", "discrepancy", "unverified", "not_audited")}
    report = {"status": "ok", "audited_on": dt.date.today().isoformat(), "model": llm.model(),
              "catalog_version": catalog["meta"]["catalog_version"], "counts": counts, "usage": usage_total,
              "legal_sources": [d["id"] + f" ({d['kind']})" for d in ls.verify_store() if d["status"] == "ok"],
              "results": results,
              "note": "Proposals only. Review each discrepancy, then edit catalog.yaml. 'unverified' means the model "
                      "alleged a problem but could not quote the law, so it should be ignored."}
    if write:
        d = ls.store_dir() / "proposals"
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"audit-{report['audited_on']}-v{report['catalog_version']}.json"   # never overwrite an approved record
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        report["written_to"] = str(path)
    return report


def summarise(rep: dict) -> str:
    if rep["status"] != "ok":
        return f"Catalog audit {rep['status']}: {rep['detail']}"
    c = rep["counts"]
    L = [f"Catalog audit ({rep['model']}, catalog v{rep['catalog_version']}, {rep['audited_on']})",
         f"consistent {c['consistent']} · discrepancies {c['discrepancy']} · unverified {c['unverified']} · not audited {c['not_audited']}"]
    for r in rep["results"]:
        if r["status"] == "discrepancy":
            L.append(f"\n{r['ref']} [{r['id']}]")
            for i in r["issues"]:
                if i["quote_verified"]:
                    L.append(f"  - {i['type']}: catalog says {i['catalog_says']!r}; law says {i['legal_text_says']!r}\n"
                             f"    quote: \"{i['quote'][:200]}\"")
            L.append(f"  suggested title: {r['suggested_title']}")
    if rep.get("written_to"):
        L.append(f"\nFull proposals: {rep['written_to']}")
    L.append(rep["note"])
    return "\n".join(L)


if __name__ == "__main__":
    print(summarise(audit_catalog()))
    sys.exit(0)
