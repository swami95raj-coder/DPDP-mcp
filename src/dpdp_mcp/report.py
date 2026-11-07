"""Runs the catalog against Evidence and builds the report, including coverage gaps."""
from __future__ import annotations

import datetime as dt
from dataclasses import asdict
from importlib import resources
from urllib.parse import urlparse

import yaml

from .checks import Finding, build_registry, cookie_purpose, tracker_rows
from .collector import Evidence, looks_blocked
from .legal_store import verify_store

SEV_ORDER = {"high": 0, "medium": 1, "low": 2}
MISSING_STATUSES = ("fail", "partial", "not_evaluated")
ICON = {"pass": "✅", "fail": "❌", "partial": "⚠️", "na": "➖", "not_evaluated": "⏸️", "skipped": "⏭️", "advisory": "💡"}

NOT_TESTED = [
    "{consent_limit}",
    "Pages behind login, checkout or onboarding; mobile apps; APIs.",
    "{crawl_limit}",
    "Server-side handling: storage, retention, deletion, breach response, processor contracts.",
    "{notice_limit}",
]


def load_catalog() -> dict:
    text = resources.files("dpdp_mcp").joinpath("catalog.yaml").read_text(encoding="utf-8")
    return yaml.safe_load(text)


def blocked_reason(ev: Evidence) -> str | None:
    """Why the scan produced no usable evidence (so findings must not be scored)."""
    if ev.error:
        return f"Scan failed: {ev.error}"
    if ev.status and ev.status >= 400:
        return (f"The site returned HTTP {ev.status} (access denied / bot protection / error page), so no "
                "real page content could be assessed.")
    if looks_blocked(ev.page_text):
        return "The site served a bot-check or access-denied page, so no real page content could be assessed."
    return None


def run_checks(ev: Evidence, catalog: dict | None = None) -> list[dict]:
    catalog = catalog or load_catalog()
    registry = build_registry(catalog["checks"])
    blocked = blocked_reason(ev)
    results = []
    for c in catalog["checks"]:
        if blocked:  # never score a block/error page as if it were the client's site
            results.append({**c, **asdict(Finding(c["id"], "not_evaluated", "high", blocked))})
            continue
        try:
            f: Finding = registry[c["id"]](ev)
        except Exception as e:  # a broken check must never sink the whole report
            f = Finding(c["id"], "not_evaluated", "high", f"Check errored: {type(e).__name__}: {e}")
        if c.get("advisory") and f.status in ("fail", "partial"):
            # good practice, not a stated legal duty: never reported as a compliance gap
            f.status = "advisory"
            f.detail = f"Good-practice suggestion, not a stated requirement for the notice. {f.detail}"
        results.append({**c, **asdict(f)})
    return results


def coverage(findings: list[dict], catalog: dict) -> dict:
    """Which provisions were covered by at least one *evaluated* check, and which were not."""
    by_prov: dict[str, list[dict]] = {}
    for f in findings:
        for p in f["provisions"]:
            by_prov.setdefault(p, []).append(f)

    rows = []
    for p in catalog["provisions"]:
        fs = by_prov.get(p["id"], [])
        evaluated = [f for f in fs if f["status"] not in ("not_evaluated", "na", "skipped")]
        if p["assess"] == "manual" or not fs:
            level = "not_covered"
        elif not evaluated:
            level = "not_covered"      # checks exist but none could run / apply
        elif p["assess"] == "partial":
            level = "partial"          # website evidence is only ever part of the story
        else:
            level = "covered"
        rows.append({
            "id": p["id"], "ref": p["ref"], "title": p["title"], "assess": p["assess"],
            "effective_from": p.get("effective_from"),
            "level": level, "checks": [f["id"] for f in fs],
            # "structural": can never be verified from a website; "this_scan": could have been, but wasn't
            "gap_kind": ("structural" if p["assess"] == "manual" or not fs else "this_scan")
            if level == "not_covered" else "",
            "why_not_covered": p.get("why") or (
                "Checks exist but could not be evaluated in this scan." if fs and not evaluated else
                "No automated check implemented." if not fs and p["assess"] != "manual" else ""),
            "manual_evidence_needed": p.get("manual", ""),
        })
    counts = {k: sum(1 for r in rows if r["level"] == k) for k in ("covered", "partial", "not_covered")}
    return {"provisions": rows, "counts": counts, "total": len(rows)}


def applies_from(prov_ids: list[str], prov_by_id: dict[str, dict], today: dt.date | None = None) -> str:
    """When the Rule-based obligations behind a finding bite. Act-only provisions carry no date."""
    today = today or dt.date.today()
    dates = sorted({p["effective_from"] for i in prov_ids
                    if (p := prov_by_id.get(i)) and p.get("effective_from")})
    if not dates:
        return "Act (date unverified)"
    last = dates[-1]
    return "in force" if dt.date.fromisoformat(last) <= today else f"Rules from {last}"


def _legal_sources() -> list[dict]:
    """The stored documents behind this report. A scan must still work if the store is absent."""
    try:
        return [{"id": d["id"], "kind": d["kind"], "sha256": d["sha256"]} for d in verify_store() if d["status"] == "ok"]
    except Exception:
        return []


START_PAGE_CHECKS = ("CHK-014", "CHK-015", "CHK-016")


def screenshots(ev: Evidence, findings: list[dict], clause_rows: list[dict] = ()) -> list[dict]:
    """Only screenshots tied to a finding or an unmet clause are kept. Links those to the screenshots as well."""
    open_findings = [f for f in findings if f["status"] in ("fail", "partial")]
    by_kind = {s["kind"]: s for s in reversed(ev.shots)}
    if "start" in by_kind:
        for f in open_findings:
            if f["id"] in START_PAGE_CHECKS:
                f["shots"] = [by_kind["start"]["id"]]
    if "notice" in by_kind:
        for f in open_findings:
            if f.get("method") == "policy_text" and not f["evidence"]:    # wording absent: show the document read
                f["shots"] = [by_kind["notice"]["id"]]
    unmet = [r for r in clause_rows if r["testable"] and r["outcome"] not in ("Met", "Cannot assess", "Not reviewed")]
    for r in unmet:
        r["shots"] = [by_kind["notice"]["id"]] if r["outcome"] == "Not found" and "notice" in by_kind else []
    for s in ev.shots:      # passage screenshots name what they prove
        owners = s.get("for", [])
        for x in [*open_findings, *unmet]:
            if x["id"] in owners:
                x["shots"] = [*x["shots"], s["id"]]
    out = []
    for s in ev.shots:
        found = [f for f in open_findings if s["id"] in f["shots"]]
        clauses = [r for r in unmet if s["id"] in r["shots"]]
        if found or clauses:
            out.append({**s, "checks": [x["id"] for x in [*clauses, *found]],
                        "details": [f"{r['id']}: {r['reasoning']}" for r in clauses] + [f"{f['title']}: {f['detail']}" for f in found]})
    return out


def rule_outcome(v: dict | None) -> str:
    """A clause result in plain words. Support without a verbatim quote never counts as met."""
    if not v:
        return "Not reviewed"
    if v.get("agreed") is False:
        return "Uncertain"
    if v["verdict"] in ("met", "partly_met") and not v["quote_verified"]:
        return "Unverified"
    return {"met": "Met", "partly_met": "Partly met", "not_found": "Not found", "cannot_assess": "Cannot assess"}[v["verdict"]]


def rule_clauses(ev: Evidence) -> dict:
    """Clause-by-clause results against the stored Rules PDF."""
    info = {k: v for k, v in ev.rule_info.items() if k != "clauses"}
    rows = []
    for c in ev.rule_info.get("clauses", []):
        v = ev.rule_results.get(c["id"])
        rows.append({"id": c["id"], "text": c["text"], "applies_to": c["applies_to"], "testable": c["testable"],
                     "outcome": rule_outcome(v) if c["testable"] else "Not testable from a website",
                     "reasoning": (v or {}).get("reasoning", "") if c["testable"] else c["reason"],
                     "quote": (v or {}).get("quote", "") if (v or {}).get("quote_verified") else "",
                     "source_url": (v or {}).get("source_url", "")})
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["outcome"]] = counts.get(r["outcome"], 0) + 1
    return {"info": info, "rows": rows, "counts": counts}


def observations(ev: Evidence) -> dict:
    """What the start page did before any interaction: the facts behind the 'before a visitor says yes' section."""
    home = ev.final_url or ev.url
    site = _registrable(home)
    requests = [r for r in ev.requests if r.get("page") == home]
    h = ev.response_headers
    return {
        "banner": bool(ev.banners), "https": ev.is_https, "vendors": tracker_rows(requests),
        "third_party_count": len({r["host"] for r in requests if r["host"] and _registrable("https://" + r["host"]) != site}),
        "cookies": [{"name": c["name"], "domain": c["domain"],
                     "purpose": cookie_purpose(c["name"])}
                    for c in ev.cookies_pre_consent],
        "headers": {"HSTS": "strict-transport-security" in h, "CSP": "content-security-policy" in h,
                    "x-frame-options": "x-frame-options" in h, "x-content-type-options": "x-content-type-options" in h,
                    "referrer-policy": "referrer-policy" in h, "permissions-policy": "permissions-policy" in h},
    }


_SECOND_LEVEL = {"ac", "bank", "co", "com", "edu", "firm", "gen", "gov", "ind", "net", "nic", "org", "res"}


def _registrable(url: str) -> str:
    """Approximate site identity: the last two labels of the host, or three for hosts like x.bank.in or x.co.uk."""
    labels = (urlparse(url).hostname or "").lower().split(".")
    second_level = len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL
    return ".".join(labels[-3:] if second_level else labels[-2:])


def build_report(ev: Evidence, catalog: dict | None = None) -> dict:
    catalog = catalog or load_catalog()
    findings = run_checks(ev, catalog)
    counts = {s: sum(1 for f in findings if f["status"] == s) for s in ICON}
    missing = sorted(
        (f for f in findings if f["status"] in MISSING_STATUSES),
        key=lambda f: (SEV_ORDER[f["severity"]], f["id"]),
    )
    cov = coverage(findings, catalog)
    prov_by_id = {p["id"]: p for p in catalog["provisions"]}
    for f in findings:
        f["applies_from"] = applies_from(f["provisions"], prov_by_id)
    clauses = rule_clauses(ev)
    shots = screenshots(ev, findings, clauses["rows"])
    return {
        "target": ev.url,
        "final_url": ev.final_url,
        "scanned_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "scan_error": ev.error,
        "blocked": blocked_reason(ev),
        "catalog": catalog["meta"],
        "observations": observations(ev),
        "screenshots": shots,
        "logo": ev.logo,
        "rule_clauses": clauses,
        "scope": {"pages_visited": ev.pages_visited, "privacy_notice_url": ev.privacy_url,
                  "legal_sources": _legal_sources(),
                  "policy_documents": [{"url": d["url"], "title": d["title"]} for d in ev.policy_docs],
                  "pages": ev.pages, "skipped": ev.crawl_skipped, "crawl": ev.crawl_settings,
                  "llm": ev.llm_info,
                  "consent_test": {k: v for k, v in ev.consent_test.items()
                                   if k in ("status", "clicked", "banner_after_reload", "error")},
                  "not_tested": [
                      x.format(
                          crawl_limit=(
                              f"Pages beyond the crawl limits (max {ev.crawl_settings.get('max_pages', '?')} pages, "
                              f"depth {ev.crawl_settings.get('max_depth', '?')}), and pages reachable only by interaction."),
                          notice_limit=(
                              "Legal correctness of the notice: the LLM review is a screening opinion, and borderline "
                              "results can vary between scans."
                              if ev.llm_info.get("used") else
                              "Quality of the notice wording: keywords detect English wording only, not whether it is "
                              "adequate, and non-English notices are not assessed."),
                          consent_limit=(
                              "Behaviour after the user ACCEPTS cookies (not clicked, to avoid inflating the client's analytics); "
                              "only 'reject' and a reload were tested."
                              if ev.consent_test else
                              "Behaviour after consent is given or refused (no banner button was clicked; "
                              "scan with test_consent=true to test 'reject')."),
                      ) for x in NOT_TESTED]},
        "summary": {"checks_run": len(findings), "status_counts": counts,
                    "provision_coverage": cov["counts"], "provisions_total": cov["total"]},
        "findings": findings,
        "missing": [{"id": f["id"], "title": f["title"], "severity": f["severity"], "status": f["status"],
                     "detail": f["detail"], "provisions": f["provisions"], "remediation": f["remediation"],
                     "applies_from": f["applies_from"]}
                    for f in missing],
        "coverage": cov,
    }


def _ref(catalog_prov: dict[str, dict], ids: list[str]) -> str:
    return ", ".join(catalog_prov[i]["ref"] for i in ids if i in catalog_prov)


def to_markdown(r: dict) -> str:
    prov = {p["id"]: p for p in r["coverage"]["provisions"]}
    s, cov = r["summary"], r["summary"]["provision_coverage"]
    c = s["status_counts"]
    L = [f"# DPDP Readiness Scan - {r['target']}", "",
         f"_Scanned {r['scanned_at']} · catalog v{r['catalog']['catalog_version']}_", "",
         f"> **Not a certification.** This is an automated assessment of what is observable on a public website. "
         f"Catalog status: *{r['catalog']['legal_review_status']}*.", "",
         f"**Law snapshot:** {r['catalog']['rules']} - {r['catalog']['law_snapshot']['rules_notification']}; "
         f"catalogue last verified {r['catalog']['law_snapshot']['verified_on']}. "
         "Rule commencement: " + "; ".join(
             f"Rules {c['rules']} from {c['effective']}" for c in r['catalog']['law_snapshot']['commencement']) + ".", ""]
    if r["blocked"]:
        L += ["## ⛔ Scan inconclusive", "", r["blocked"], "",
              "**Nothing below is a finding about this site** - every check is marked not evaluated. "
              "Ask the client to allow-list the scanner (or scan a staging copy), then rescan. "
              "This tool does not attempt to bypass bot protection.", ""]
    L += ["## Summary", "",
          f"- **Checks run:** {s['checks_run']} → ✅ {c['pass']} pass · ⚠️ {c['partial']} partial · "
          f"❌ {c['fail']} fail · ⏸️ {c['not_evaluated']} not evaluated · ➖ {c['na']} n/a"
          + (f" · ⏭️ {c['skipped']} skipped (opt-in or needs LLM review)" if c.get("skipped") else "")
          + (f" · 💡 {c['advisory']} advisory" if c.get("advisory") else ""),
          f"- **DPDP provisions tracked:** {s['provisions_total']} → {cov['covered']} covered by website evidence · "
          f"{cov['partial']} partly covered · **{cov['not_covered']} not covered by this scan**", ""]

    L += ["## What is missing", ""]
    if not r["missing"]:
        L += ["Nothing missing among the checks that were run.", ""]
    else:
        L += ["| Sev | Check | Status | Finding | Provision | Applies | Fix |", "|---|---|---|---|---|---|---|"]
        for m in r["missing"]:
            L.append(f"| {m['severity']} | {m['id']} {m['title']} | {ICON[m['status']]} {m['status']} | "
                     f"{m['detail']} | {_ref(prov, m['provisions'])} | {m['applies_from']} | {m['remediation']} |")
        L.append("")

    tips = [f for f in r["findings"] if f["status"] == "advisory"]
    if tips:
        L += ["## Good-practice suggestions", "", "Not stated legal requirements, so not counted as gaps:", ""]
        L += [f"- **{f['id']} {f['title']}:** {f['remediation']}" for f in tips]
        L.append("")

    rc = r.get("rule_clauses") or {}
    tested = [x for x in rc.get("rows", []) if x["testable"]]
    if tested:
        L += ["## DPDP Rules 2025, clause by clause", "",
              "Clause text is verbatim from the stored Gazette PDF. " + ", ".join(f"{k}: {v}" for k, v in rc["counts"].items()) + ".", "",
              "| Clause | Result | Reasoning |", "|---|---|---|"]
        L += [f"| {x['id']} | {x['outcome']} | {x['reasoning']} |" for x in tested]
        L.append("")

    L += ["## All check results", "", "| Check | Result | Confidence | Detail |", "|---|---|---|---|"]
    for f in r["findings"]:
        ev = f" _(e.g. {f['evidence'][0][:100]})_" if f["evidence"] else ""
        L.append(f"| {f['id']} {f['title']} | {ICON[f['status']]} {f['status']} | {f['confidence']} | {f['detail']}{ev} |")
    L.append("")

    gaps = [p for p in r["coverage"]["provisions"] if p["level"] == "not_covered"]
    structural = [p for p in gaps if p["gap_kind"] == "structural"]
    this_scan = [p for p in gaps if p["gap_kind"] == "this_scan"]
    L += ["## Rules NOT covered by this scan", "",
          f"### A. Cannot be verified from a public website ({len(structural)})", "",
          "These always need evidence from the client:", "",
          "| Provision | Why not covered | Evidence to request from client |", "|---|---|---|"]
    for p in structural:
        L.append(f"| **{p['ref']}** - {p['title']} | {p['why_not_covered']} | {p['manual_evidence_needed']} |")
    L.append("")
    if this_scan:
        L += [f"### B. Checkable, but not evaluated in this scan ({len(this_scan)})", "",
              "Automated checks exist for these, but could not run here (typically because the privacy "
              "notice could not be found or read). Fix the cause and rescan:", "",
              "| Provision | Blocked checks | Evidence to request from client |", "|---|---|---|"]
        for p in this_scan:
            L.append(f"| **{p['ref']}** - {p['title']} | {', '.join(p['checks'])} | {p['manual_evidence_needed'] or '-'} |")
        L.append("")

    L += ["## Rules only PARTLY covered", "",
          "Website evidence is necessary but not sufficient; the internal side still needs review:", "",
          "| Provision | Checks used | Still needed from client |", "|---|---|---|"]
    for p in r["coverage"]["provisions"]:
        if p["level"] == "partial":
            L.append(f"| **{p['ref']}** - {p['title']} | {', '.join(p['checks'])} | {p['manual_evidence_needed']} |")
    L.append("")

    sc = r["scope"]
    L += ["## Scope and limitations", "",
          f"**Crawl:** up to {sc['crawl'].get('max_pages', '?')} same-site pages, depth {sc['crawl'].get('max_depth', '?')}; "
          f"{sc['crawl'].get('robots', 'robots.txt status unknown')}. {len(sc['pages'])} page(s) assessed.", ""]
    if sc["crawl"].get("stopped_early"):
        L += [f"**Crawl stopped early** ({sc['crawl']['stopped_early']}). Findings cover only the pages listed below.", ""]
    if r.get("screenshots"):
        L += [f"**Screenshots:** {len(r['screenshots'])} captured; see the PDF report.", ""]
    if sc.get("policy_documents"):
        L += ["**Other policy documents read:** " + ", ".join(d["url"] for d in sc["policy_documents"]) + ".", ""]
    hosts = sc["crawl"].get("external_hosts") or []
    if hosts:
        L += ["**Outside domains followed:** " + ", ".join(hosts) + ". The site's own form links led here. Confirm each "
              "belongs to the same organisation before relying on findings from it.", ""]
    li = sc.get("llm") or {}
    if li.get("used"):
        L += [f"**Notice review:** judged by `{li['model']}` (effort {li['effort']}) against the official rule text in the "
              f"legal store - {li['checks_judged']}/{li['checks_requested']} checks answered over {li.get('runs_completed', 1)} "
              f"independent run(s); {li.get('disagreements', 0)} check(s) where the runs disagreed are flagged as uncertain. "
              f"Every 'met' needs a quote verified verbatim in the notice. "
              f"Tokens: {li['input_tokens']} in / {li['output_tokens']} out"
              + (f", {li['cache_read_input_tokens']} read from cache" if li.get("cache_read_input_tokens") else "")
              + (f", {li['cache_creation_input_tokens']} written to cache" if li.get("cache_creation_input_tokens") else "")
              + ("; **notice was truncated before review**" if li.get("notice_truncated") else "") + ".", ""]
    else:
        L += ["**Notice review:** keyword matching only (low confidence) - "
              + (li.get("reason") or "not requested")
              + (f" [{li['error']}]" if li.get("error") else "") + ".", ""]
    if sc["pages"]:
        L += ["| Page | HTTP | Depth | Forms | Why visited |", "|---|---|---|---|---|"]
        L += [f"| {p['url']} | {p['status']} | {p['depth']} | {p['forms']} | {p['why']} |" for p in sc["pages"]]
        L.append("")
    if sc["skipped"]:
        shown = sc["skipped"][:15]
        L += [f"**Skipped ({len(sc['skipped'])}):** " + "; ".join(f"{s['url']} ({s['reason']})" for s in shown)
              + (" …" if len(sc["skipped"]) > len(shown) else ""), ""]
    L += ["**Not tested in this scan:**", ""] + [f"- {x}" for x in sc["not_tested"]]
    L += ["", f"_{r['catalog']['note'].strip()}_"]
    return "\n".join(L)
