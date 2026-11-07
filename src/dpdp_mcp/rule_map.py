"""Trace the whole stored Rules document to the checks: every obligation, whether a website can show it, and its check.

The checks were written by hand. This reads every rule and schedule in legal_sources/files, lists each obligation with a
verbatim quote (verified in code), and maps it to a check or reports a gap. It proposes only: it never edits the catalog,
and it is not legal advice.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys

from . import legal_store as ls
from . import llm
from .judge import quote_in_text

CHUNK = 5
MAX_ROUNDS = 3
OBSERVABLE = ["website", "partly", "not_website"]
ORDINALS = ["FIRST", "SECOND", "THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH"]

SCHEMA = {
    "type": "object",
    "properties": {"sections": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "obligations": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "obligation": {"type": "string"},
                    "quote": {"type": "string"},
                    "applies_to": {"type": "string"},
                    "observable": {"type": "string", "enum": OBSERVABLE},
                    "check_ids": {"type": "array", "items": {"type": "string"}},
                    "proposed_check": {"type": "string"},
                },
                "required": ["obligation", "quote", "applies_to", "observable", "check_ids", "proposed_check"],
                "additionalProperties": False,
            }},
        },
        "required": ["id", "obligations"],
        "additionalProperties": False,
    }}},
    "required": ["sections"],
    "additionalProperties": False,
}

SYSTEM_HEAD = """You analyse India's Digital Personal Data Protection Rules, 2025 for a website scanner. For every <section>, list each distinct obligation it imposes on anyone.

For each obligation:
- obligation: one short sentence in plain words.
- quote: copied VERBATIM from the section (under 300 characters).
- applies_to: Data Fiduciary, Significant Data Fiduciary, Consent Manager, the State, the Board, the Central Government, or similar.
- observable: "website" if an outside visitor could fully verify it from public pages; "partly" if public pages give some evidence; "not_website" if they cannot.
- check_ids: ids from <checks> that test this obligation. Use only real ids, and only when the check truly tests it. Otherwise an empty list.
- proposed_check: if observable is website or partly and no check covers it, one sentence describing a check that could. Otherwise an empty string.

Definitions, commencement clauses and purely procedural text create no obligation: return an empty list for them. Do not invent obligations, and do not use outside knowledge. Return exactly one result per section id."""


def document_sections(doc_id: str = ls.DEFAULT_RULES_ID) -> dict[str, str]:
    """The whole English text of the Rules: Rule 1 to Rule 23, then Schedules 1 to 7."""
    pages = ls._pages(doc_id)
    sections = {f"Rule {n}": r["text"] for n, r in ls.rule_texts(pages, doc_id).items()}
    flat = re.sub(r"\s+", " ", " ".join(pages))
    starts = [(name, flat.rfind(f"{name} SCHEDULE")) for name in ORDINALS]
    for i, (name, at) in enumerate(starts):
        if at >= 0:
            end = starts[i + 1][1] if i + 1 < len(starts) and starts[i + 1][1] > at else len(flat)
            sections[f"{name.title()} Schedule"] = flat[at:end].strip()
    return sections


def _prompt(chunk: dict[str, str], catalog: dict) -> tuple[str, str]:
    checks = "\n".join(f'<check id="{c["id"]}">{c["title"]}. {c.get("requirement", "")}</check>' for c in catalog["checks"])
    body = "\n".join(f'<section id="{k}">\n{v}\n</section>' for k, v in chunk.items())
    return f"{SYSTEM_HEAD}\n\n<checks>\n{checks}\n</checks>", f"{body}\n\nAnalyse every section."


def _verify(raw: list[dict], chunk: dict[str, str], valid_ids: set[str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for s in raw:
        sid = s.get("id")
        if sid not in chunk or sid in out:
            continue
        rows = []
        for o in s.get("obligations", []):
            real = quote_in_text(o.get("quote", ""), chunk[sid])
            ids = [c for c in o.get("check_ids", []) if c in valid_ids]
            status = "unverified" if not real else "not_website" if o.get("observable") == "not_website" else "covered" if ids else "gap"
            rows.append({**o, "section": sid, "check_ids": ids, "status": status, "quote": o.get("quote", "") if real else ""})
        out[sid] = rows
    return out


def build_map(catalog: dict | None = None, client=None, write: bool = True) -> dict:
    from .report import load_catalog
    catalog = catalog or load_catalog()
    if client is None and not llm.credentials_present():
        return {"status": "unavailable", "detail": "No credentials found. Set ANTHROPIC_API_KEY or run `ant auth login`."}
    try:
        client = client or llm.get_client()
        sections = document_sections()
        valid = {c["id"] for c in catalog["checks"]}
        keys = list(sections)
        mapped: dict[str, list[dict]] = {}
        for start in range(0, len(keys), CHUNK):
            pending = {k: sections[k] for k in keys[start:start + CHUNK]}
            for _ in range(MAX_ROUNDS):
                if not pending:
                    break
                system_text, user_text = _prompt(pending, catalog)
                data, _usage = llm.call_json(client, system_text, user_text, SCHEMA)
                got = _verify(data.get("sections", []), pending, valid)
                mapped.update(got)
                pending = {k: v for k, v in pending.items() if k not in got}
    except Exception as e:
        return {"status": "error", "detail": f"{type(e).__name__}: {str(e)[:300]}"}
    rows = [o for k in keys for o in mapped.get(k, [])]
    source = next((d for d in ls.verify_store() if d["id"] == ls.DEFAULT_RULES_ID), {})
    used = sorted({c for o in rows for c in o["check_ids"]})
    rep = {"status": "ok", "generated_on": dt.date.today().isoformat(), "model": llm.model(),
           "catalog_version": catalog["meta"]["catalog_version"], "source_sha256": source.get("sha256", ""),
           "sections_total": len(keys), "sections_mapped": sum(k in mapped for k in keys),
           "sections_missed": [k for k in keys if k not in mapped],
           "counts": {s: sum(o["status"] == s for o in rows) for s in ("covered", "gap", "not_website", "unverified")},
           "checks_with_no_rule": sorted(valid - set(used)), "obligations": rows}
    if write:
        d = ls.store_dir() / "proposals"
        d.mkdir(parents=True, exist_ok=True)
        stem = f"rule-map-{rep['generated_on']}-v{rep['catalog_version']}"
        (d / f"{stem}.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
        (d / f"{stem}.md").write_text(to_markdown(rep), encoding="utf-8")
        rep["written_to"] = str(d / f"{stem}.md")
    return rep


def to_markdown(rep: dict) -> str:
    c = rep["counts"]
    L = ["# DPDP Rules 2025: obligations traced to checks", "",
         f"_{rep['generated_on']} · {rep['model']} · catalog v{rep['catalog_version']} · source sha256 {rep['source_sha256'][:16]}…_", "",
         "> AI analysis of the stored Gazette PDF, for a lawyer to check. Not legal advice. The corrigendum G.S.R. 892(E) is not included.", "",
         f"**{rep['sections_mapped']} of {rep['sections_total']} sections read.** Obligations: {c['covered']} covered by a check · "
         f"{c['gap']} checkable but no check · {c['not_website']} not visible on a website · {c['unverified']} unverified.", ""]
    if rep["sections_missed"]:
        L += [f"**Not mapped:** {', '.join(rep['sections_missed'])}", ""]
    for status, title in (("gap", "Gaps: checkable, but no check yet"), ("covered", "Covered"), ("not_website", "Not visible on a website"),
                          ("unverified", "Unverified: quote not found")):
        rows = [o for o in rep["obligations"] if o["status"] == status]
        if rows:
            L += [f"## {title} ({len(rows)})", "", "| Section | Obligation | Applies to | Checks / proposal |", "|---|---|---|---|"]
            L += [f"| {o['section']} | {o['obligation']} | {o['applies_to']} | {', '.join(o['check_ids']) or o['proposed_check']} |" for o in rows]
            L.append("")
    if rep["checks_with_no_rule"]:
        L += ["## Checks not traced to any Rule", "", "These may rest on the Act or on good practice: " + ", ".join(rep["checks_with_no_rule"]), ""]
    return "\n".join(L)


def summarise(rep: dict) -> str:
    if rep["status"] != "ok":
        return f"Rule map {rep['status']}: {rep['detail']}"
    c = rep["counts"]
    L = [f"Rules traced to checks: {rep['sections_mapped']}/{rep['sections_total']} sections. covered {c['covered']} · gaps {c['gap']} · "
         f"not on a website {c['not_website']} · unverified {c['unverified']}"]
    L += [f"[gap] {o['section']}: {o['obligation']}\n   proposed: {o['proposed_check']}" for o in rep["obligations"] if o["status"] == "gap"]
    if rep["checks_with_no_rule"]:
        L.append("Checks not traced to any Rule: " + ", ".join(rep["checks_with_no_rule"]))
    if rep.get("written_to"):
        L.append(f"Full map: {rep['written_to']}")
    return "\n".join(L)


if __name__ == "__main__":
    print(summarise(build_map()))
    sys.exit(0)
