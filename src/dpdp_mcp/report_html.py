"""Client-ready report: the scan result as a styled HTML page and PDF.

Everything from a scanned site is untrusted, so every value is escaped. The risk score is a screening indicator with a
published formula; it is not a legal finding.
"""
from __future__ import annotations

import datetime as dt
import html
import os
import re
from pathlib import Path
from urllib.parse import urlparse

from playwright.async_api import async_playwright

ENFORCEMENT_DATE = dt.date(2027, 5, 13)
PENALTY_SECURITY, PENALTY_BREACH, PENALTY_OTHER = "up to ₹250 crore", "up to ₹200 crore", "up to ₹50 crore"
IMPACT = {PENALTY_SECURITY: 5, PENALTY_BREACH: 4, PENALTY_OTHER: 3}

# One row per duty. A check may appear in one duty only.
DUTIES = [
    {"name": "Privacy notice", "ref": "Act s.5; Rule 3", "penalty": PENALTY_OTHER, "owner": "Legal",
     "clauses": ["Rule 3(a)", "Rule 3(b)(i)", "Rule 3(b)(ii)", "Rule 3(c)(iii)"],
     "checks": ["CHK-001", "CHK-002", "CHK-003", "CHK-006", "CHK-013", "CHK-025", "CHK-026", "CHK-027"]},
    {"name": "Consent and cookies", "ref": "Act s.4, s.6", "penalty": PENALTY_OTHER, "owner": "Engineering + Marketing",
     "checks": ["CHK-014", "CHK-015", "CHK-017", "CHK-018", "CHK-023"]},
    {"name": "Withdrawing consent", "ref": "Act s.6(4)-(6); Rule 3(c)(i)", "penalty": PENALTY_OTHER, "owner": "Engineering + Legal",
     "clauses": ["Rule 3(c)(i)"], "checks": ["CHK-005", "CHK-016", "CHK-024"]},
    {"name": "Contact and grievance", "ref": "Act s.8(9)-(10), s.13; Rules 9, 14", "penalty": PENALTY_OTHER, "owner": "Legal + Compliance",
     "clauses": ["Rule 9", "Rule 14(3)"], "checks": ["CHK-007", "CHK-022", "CHK-029", "CHK-031"]},
    {"name": "User rights", "ref": "Act s.11-14; Rule 14", "penalty": PENALTY_OTHER, "owner": "Legal + Operations",
     "clauses": ["Rule 3(c)(ii)", "Rule 14(1)(a)", "Rule 14(1)(b)"], "checks": ["CHK-004", "CHK-008", "CHK-028"]},
    {"name": "Security safeguards", "ref": "Act s.8(5); Rule 6", "penalty": PENALTY_SECURITY, "owner": "Engineering",
     "checks": ["CHK-019", "CHK-020", "CHK-032"]},
    {"name": "Children and guardians", "ref": "Act s.9; Rules 10-12", "penalty": PENALTY_BREACH, "owner": "Legal + Product",
     "checks": ["CHK-012", "CHK-021", "CHK-030", "CHK-033"]},
    {"name": "Retention and erasure", "ref": "Act s.8(7); Rule 8", "penalty": PENALTY_OTHER, "owner": "Legal + Engineering",
     "checks": ["CHK-009"]},
    {"name": "Sharing and transfers", "ref": "Act s.8(2), s.16; Rule 15", "penalty": PENALTY_OTHER, "owner": "Legal",
     "checks": ["CHK-010", "CHK-011"]},
]
# What to do about a clause that isn't met. The clause text itself is always the Gazette's.
CLAUSE_FIX = {
    "Rule 3(a)": "Make the notice understandable on its own, without relying on other documents",
    "Rule 3(b)(i)": "Give an itemised description of the personal data in the notice",
    "Rule 3(b)(ii)": "State the specified purposes and the goods, services or uses they enable",
    "Rule 3(c)(i)": "Give the link and means to withdraw consent, as easily as it was given",
    "Rule 3(c)(ii)": "Give the link and means to exercise rights under the Act",
    "Rule 3(c)(iii)": "Give the link and means to complain to the Data Protection Board",
    "Rule 9": "Prominently publish the business contact of the DPO or a person who can answer questions",
    "Rule 14(1)(a)": "Prominently publish how to make a request to exercise rights",
    "Rule 14(1)(b)": "Publish the username or other identifier needed to make a rights request",
    "Rule 14(3)": "Publish the grievance system with a response period of not more than ninety days",
}
CLAUSE_LIKELIHOOD = {"Not found": 4, "Partly met": 3, "Uncertain": 2, "Unverified": 2, "Met": 0}
QUICK_WINS = {"CHK-006", "CHK-008", "CHK-009", "CHK-011", "CHK-016", "CHK-020", "CHK-022", "CHK-027", "CHK-028"}
TOPIC = {c: d["name"] for d in DUTIES for c in d["checks"]}

CSS = """
:root{--ink:#14213d;--text:#1f2937;--muted:#5b6474;--line:#e3e6ed;--soft:#f6f7fa;--orange:#d4560e;--red:#b42318;--amber:#92590a;--blue:#1f4fa3;--green:#177245;--grey:#6b7280}
*{box-sizing:border-box}html,body{margin:0;background:#fff;color:var(--text);font:12.5px/1.55 Inter,-apple-system,"Helvetica Neue",Arial,sans-serif;-webkit-print-color-adjust:exact;print-color-adjust:exact}
main{max-width:860px;margin:0 auto;padding:0 6px}
.page{break-before:page}.sec{margin-bottom:26px}
h1{font-size:30px;line-height:1.2;margin:0 0 6px;font-weight:700;color:var(--ink)}
h2{font-size:21px;line-height:1.25;margin:0 0 6px;padding-bottom:8px;border-bottom:2px solid var(--ink);font-weight:700;color:var(--ink);break-after:avoid}
h2.plain{font-size:16px;border-bottom:1px solid var(--line);padding-bottom:5px;margin-top:22px}h2.plain:first-child{margin-top:0}
h2 .num{color:var(--orange);margin-right:10px}h3{font-size:13.5px;margin:16px 0 5px;color:var(--ink);break-after:avoid}
h4{font-size:10.5px;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);margin:10px 0 3px;break-after:avoid}
p{margin:0 0 8px}.sub{color:var(--muted);margin:0 0 12px}.small{font-size:11px;color:var(--muted)}.url{overflow-wrap:anywhere;margin-top:3px}
.cover{min-height:252mm;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;position:relative}
.kicker{position:absolute;top:0;left:0;right:0;padding-bottom:10px;border-bottom:2px solid var(--ink);font-size:11px;font-weight:700;letter-spacing:.14em;text-transform:uppercase;color:var(--ink);text-align:left}
.logo{display:block;margin:0 auto 22px;max-height:72px;max-width:280px;object-fit:contain}.host{color:var(--muted);font-size:14px;margin-bottom:26px}.ring{display:block;margin:0 auto 12px}
.band{font-size:15px;font-weight:700;letter-spacing:.08em}.counts{font-weight:700;font-size:14px;margin:14px 0 8px}.counts span{margin:0 10px}
.status{font-size:11px;letter-spacing:.08em;font-weight:700;color:var(--muted)}.fine{position:absolute;bottom:0;left:0;right:0;padding-top:10px;border-top:1px solid var(--line);font-size:10.5px;color:var(--muted);line-height:1.6}
.toc a{display:flex;align-items:baseline;gap:10px;padding:4px 0;color:var(--text);text-decoration:none;font-size:13px}.toc b{color:var(--orange);width:16px}.toc i{flex:1;border-bottom:1px dotted #c4c9d4}.toc .pg{color:var(--muted);font-variant-numeric:tabular-nums}
.tocgap{font-size:10.5px;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);margin:10px 0 2px}
.tiles{display:grid;gap:10px;margin-bottom:12px}.four{grid-template-columns:repeat(4,1fr)}.three{grid-template-columns:repeat(3,1fr)}
.tile{background:var(--soft);border-radius:8px;padding:10px 12px}.tile strong{font-size:18px;display:block;color:var(--ink);line-height:1.3}
.stage{display:flex;gap:12px;padding:6px 0;border-top:1px solid var(--line)}.stage i{font-style:normal;font-weight:700;color:var(--orange);width:14px}.stage div{flex:1}.tag{font-size:10px;font-weight:700;letter-spacing:.05em;color:var(--muted)}
table{width:100%;border-collapse:collapse;font-size:11.5px}th{font-size:10px;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);text-align:left;padding:6px 7px;border-bottom:1px solid var(--ink)}
td{padding:7px;border-bottom:1px solid var(--line);vertical-align:top;overflow-wrap:break-word}tr{break-inside:avoid}thead{display:table-header-group}
table.dense{font-size:10.5px}table.dense td{padding:3px 7px;overflow-wrap:anywhere}table.grid td{vertical-align:middle;padding:6px 7px}.riskcell{width:32%;white-space:nowrap}.riskcell b{margin-left:8px}
.meter{display:inline-block;vertical-align:middle;width:72%;height:8px;background:#e7ebf2;border-radius:4px;overflow:hidden}.meter span{display:block;height:100%}
.pill{display:inline-block;font-size:10px;font-weight:700;padding:1px 8px;border-radius:999px;white-space:nowrap}
.pill.Fail{background:#fde8e6;color:var(--red)}.pill.Gap{background:#fdeee3;color:#b84709}.pill.Pass{background:#e4f4ea;color:var(--green)}.pill.Review{background:#fdf3dc;color:var(--amber)}.pill.None{background:#eef0f4;color:var(--grey)}
.Fail{color:var(--red)}.Gap{color:var(--orange)}.Needs{color:var(--blue)}.Pass{color:var(--green)}
.stack{display:flex;height:14px;border-radius:7px;overflow:hidden;gap:2px;margin:6px 0}.seg.Pass,.dot.Pass{background:var(--green)}.seg.Gap,.dot.Gap{background:var(--orange)}.seg.Fail,.dot.Fail{background:var(--red)}.seg.None,.dot.None{background:#aab1bf}
.legend{font-size:11px;color:var(--muted)}.legend span{margin-right:14px}.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:5px}
ol.top{margin:4px 0;padding-left:18px}ol.top li{margin-bottom:4px}ol.top .small{display:block}
ol.board{padding-left:18px;margin:4px 0}ol.board>li{margin-bottom:8px;break-inside:avoid}
ul.find{margin:0;padding-left:15px}ul.find li{margin-bottom:3px}ul.fixes{margin:0;padding:0;list-style:none}ul.fixes li{margin-bottom:3px;padding-left:30px;text-indent:-30px}ul.fixes .ev{display:inline-block;width:30px;text-indent:0;margin:0}ul.fixes .quick,ul.fixes .legal{text-indent:0}
.duty{border-left:4px solid #c4c9d4;padding:2px 0 4px 14px;margin:0 0 20px}.duty.is-Fail{border-color:var(--red)}.duty.is-Gap{border-color:var(--orange)}.duty.is-Pass{border-color:var(--green)}.duty.is-Review{border-color:#d9a441}
.duty header{display:flex;justify-content:space-between;align-items:center;gap:12px;break-after:avoid}.duty h3{font-size:15px;margin:0}.duty h3 .num{color:var(--muted);font-weight:600;margin-right:8px}
.dmeta{font-size:11px;color:var(--muted);margin:2px 0 4px;break-after:avoid}.dmeta span{margin-right:14px}.cites{font-size:11px;color:var(--muted);margin-top:8px}.cites .ev{margin-left:5px;margin-right:0}
.ev{color:var(--blue);font-weight:600;margin-right:6px;white-space:nowrap}
.legal{display:inline-block;font-size:10px;font-weight:700;color:var(--amber);border:1px solid #e7d3ad;background:#fdf7ea;border-radius:5px;padding:0 5px;margin-left:3px;white-space:nowrap}
.quick{display:inline-block;font-size:10px;font-weight:700;color:var(--green);background:#e4f4ea;border-radius:5px;padding:0 5px;margin-left:3px;white-space:nowrap}
.note{background:var(--soft);border-radius:8px;padding:9px 12px;font-size:11px;color:var(--muted)}
.ok{color:var(--green)}.no{color:var(--red)}.hdrs span{margin-right:12px;font-size:11px;color:var(--muted)}
figure{margin:12px 0 4px;break-inside:avoid}figcaption{font-size:12px;font-weight:600;color:var(--ink);margin-bottom:4px}figure img{display:block;max-width:100%;max-height:300px;border:1px solid var(--line);border-radius:5px}figure .small{overflow-wrap:anywhere;display:block;margin-top:3px}
blockquote{margin:4px 0 0;padding-left:9px;border-left:2px solid var(--line);color:var(--muted);font-size:11px}
"""


def e(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _plain(detail: str) -> str:
    """Finding text without the review boilerplate, for reading in a table."""
    text = re.sub(r"^(Model review: (requirement met|partly met)\.|Model review found no matching wording\.)\s*", "", detail)
    return re.sub(r"^Good-practice suggestion, not a stated requirement for the notice\.\s*", "", text).strip()


def _action(remediation: str) -> str:
    """Lead a fix with what to do: 'Rule 3(c): give the link' becomes 'Give the link'."""
    text = re.sub(r"^(Good practice|s\.[\d()a-z]+(, Rule [\d()a-z]+)?|Rules? [\d()a-z]+( and [\d()a-z]+)?):\s*", "", remediation)
    return text[:1].upper() + text[1:]


def build_evidence(report: dict) -> dict[str, str]:
    """Give each finding with evidence an id (E1, E2...), so duties and fixes can cite it."""
    ids, n = {}, 0
    for f in report["findings"]:
        if f["evidence"] and f["status"] not in ("skipped", "na"):
            n += 1
            ids[f["id"]] = f"E{n}"
    return ids


def assess_duties(report: dict) -> list[dict]:
    by_id = {f["id"]: f for f in report["findings"]}
    rc = report.get("rule_clauses") or {}
    clause_rows = {r["id"]: r for r in rc.get("rows", [])} if (rc.get("info") or {}).get("used") else {}
    out = []
    for d in DUTIES:
        fs = [by_id[c] for c in d["checks"] if c in by_id]
        clauses = [clause_rows[c] for c in d.get("clauses", []) if clause_rows.get(c, {}).get("outcome") in CLAUSE_LIKELIHOOD]
        # The Gazette's clauses replace the hand-written notice checks only when every clause got an answer.
        # Otherwise both count, so a duty can't pass on one clause while the rest went unassessed.
        all_answered = bool(clauses) and len(clauses) == len(d.get("clauses", []))
        if all_answered:
            fs = [f for f in fs if f.get("method") != "policy_text"]
        tested = [f for f in fs if f["status"] not in ("skipped", "na", "not_evaluated", "advisory")]
        counted = [f for f in tested if not f.get("under_legal_review")]     # disputed checks never drive the score
        fails = [f for f in counted if f["status"] == "fail"]
        partials = [f for f in counted if f["status"] == "partial"]
        if not tested:
            result, likelihood = "Not tested", 0
        elif fails:
            result = "Fail" if any(f["severity"] == "high" and f["confidence"] == "high" for f in fails) else "Gap"
            likelihood = 5 if result == "Fail" else 4
        elif partials:
            result, likelihood = "Gap", 3
        elif len(counted) < len(tested) and any(f["status"] in ("fail", "partial") for f in tested):
            result, likelihood = "Under legal review", 0
        else:
            result, likelihood = "Pass", 0
        clause_likelihood = max((CLAUSE_LIKELIHOOD[c["outcome"]] for c in clauses), default=0)
        likelihood = max(likelihood, clause_likelihood)
        if clause_likelihood and result != "Fail":
            result = "Gap"
        elif all_answered and result == "Not tested":
            result = "Pass"
        impact = IMPACT[d["penalty"]]
        out.append({**d, "result": result, "likelihood": likelihood, "impact": impact,
                    "risk": min(100, likelihood * impact * 4), "findings": fs, "clause_rows": clauses})
    return out


def overall_risk(duties: list[dict]) -> tuple[int, str]:
    """The mean risk of the duties tested. Duties that pass count as 0, and untested duties don't count."""
    scored = [d for d in duties if d["result"] not in ("Not tested", "Under legal review")]
    score = round(sum(d["risk"] for d in scored) / len(scored)) if scored else 0
    band = "CRITICAL RISK" if score >= 75 else "HIGH RISK" if score >= 50 else "MEDIUM RISK" if score >= 25 else "LOW RISK"
    return score, band


BAND_COLOUR = {"CRITICAL RISK": "#a61b1b", "HIGH RISK": "#d4560e", "MEDIUM RISK": "#b7791f", "LOW RISK": "#177245"}
RESULT_CLASS = {"Fail": "Fail", "Gap": "Gap", "Pass": "Pass", "Under legal review": "Review", "Not tested": "None"}
OUTCOME_CLASS = {"Met": "Pass", "Partly met": "Gap", "Not found": "Fail", "Uncertain": "Review", "Unverified": "Review"}
SHOT_TITLES = {"start": "Start page, before any click", "notice": "Privacy notice as read", "form": "Form flagged in this scan",
               "quote": "The passage behind this result", "sign": "Where the site mentions a service for under-18s", "footer": "Foot of the start page"}
# anchor, number, title. The contents page and the headings both come from this list.
SECTIONS = [("glance", "1", "At a glance"), ("board", "2", "Board summary"), ("findings", "3", "Findings by duty"), ("plan", "4", "Action plan"),
            ("clauses", "A", "DPDP Rules 2025, clause by clause"), ("consent", "B", "What happens before a visitor says yes"),
            ("client", "C", "Needs client data"), ("evidence", "D", "Evidence register"), ("scope", "E", "Scope and limits")]


def _heading(anchor: str) -> str:
    _, number, title = next(s for s in SECTIONS if s[0] == anchor)
    return f'<h2 id="{anchor}"><span class="num">{number}</span>{e(title)}</h2>'


def _ring(score: int, band: str) -> str:
    radius = 74
    circumference = 2 * 3.14159 * radius
    filled = circumference * score / 100
    return f"""<svg class="ring" width="180" height="180" viewBox="0 0 180 180" role="img" aria-label="Risk {score} of 100">
<circle cx="90" cy="90" r="{radius}" fill="none" stroke="#e7ebf2" stroke-width="13"/>
<circle cx="90" cy="90" r="{radius}" fill="none" stroke="{BAND_COLOUR[band]}" stroke-width="13" stroke-linecap="round"
 stroke-dasharray="{filled:.1f} {circumference:.1f}" transform="rotate(-90 90 90)"/>
<text x="90" y="94" text-anchor="middle" font-size="44" font-weight="700" fill="#14213d">{score}</text>
<text x="90" y="116" text-anchor="middle" font-size="12" fill="#5b6474">risk / 100</text></svg>"""


def _legal_tag(f: dict) -> str:
    return '<span class="legal">Under legal review</span>' if f.get("under_legal_review") else ""


def _pill(result: str) -> str:
    return f'<span class="pill {RESULT_CLASS.get(result, OUTCOME_CLASS.get(result, "None"))}">{e(result)}</span>'


def _needs_client_data(report: dict) -> list[dict]:
    return [p for p in report["coverage"]["provisions"]
            if p["level"] == "not_covered" and p["manual_evidence_needed"] and "None (awareness" not in p["manual_evidence_needed"]]


def _ordered(duties: list[dict]) -> list[dict]:
    """One order everywhere: open duties by penalty then risk, then disputed ones, then the rest."""
    rank = {"Fail": 0, "Gap": 0, "Under legal review": 1, "Pass": 2, "Not tested": 3}
    return sorted(duties, key=lambda d: (rank[d["result"]], -d["impact"], -d["risk"]))


def _days_left() -> int:
    return max(0, (ENFORCEMENT_DATE - dt.date.today()).days)


def _cover(report: dict, org: str, score: int, band: str, duties: list[dict], evidence: dict, generated: str) -> str:
    fails = sum(d["result"] == "Fail" for d in duties)
    gaps = sum(d["result"] == "Gap" for d in duties)
    needs = len(_needs_client_data(report))
    host = urlparse(report["final_url"] or report["target"]).hostname or report["target"]
    logo = report.get("logo") or {}
    mark = f'<img class="logo" src="data:{e(logo["type"])};base64,{e(logo["data"])}" alt="{e(org)} logo">' if logo.get("data") else ""
    return f"""<section class="cover"><div class="kicker">DPDP readiness report</div>{mark}
<h1>{e(org)}</h1><div class="host">{e(host)}</div>{_ring(score, band)}
<div class="band" style="color:{BAND_COLOUR[band]}">{e(band)}</div>
<div class="counts"><span class="Fail">{fails} Fail</span><span class="Gap">{gaps} Gap</span><span class="Needs">{needs} Needs client data</span></div>
<div class="status">PRELIMINARY · AWAITING LEGAL REVIEW</div>
<div class="fine">Generated {e(generated)} · {len(report['scope']['pages'])} pages · {len(evidence)} evidence items<br>
A screening of one automated visit to public pages. It is not a certification, a compliance opinion or legal advice.</div></section>"""


def _contents(pages: dict | None) -> str:
    def row(anchor: str, number: str, title: str) -> str:
        page = f'<span class="pg">{pages[anchor]}</span>' if pages and anchor in pages else ""
        return f'<a href="#{anchor}"><b>{number}</b><span>{e(title)}</span><i></i>{page}</a>'
    main = "".join(row(*s) for s in SECTIONS if s[1].isdigit())
    extra = "".join(row(*s) for s in SECTIONS if not s[1].isdigit())
    return f'<h2 class="plain">Contents</h2><nav class="toc">{main}<div class="tocgap">Appendices</div>{extra}</nav>'


def _why_now() -> str:
    return f"""<h2 class="plain">Why now</h2>
<p class="sub">The DPDP Rules were notified on 13 November 2025, and most duties apply from 13 May 2027. This report shows readiness for those duties, not a current breach.</p>
<div class="tiles four"><div class="tile"><strong>{_days_left()} days</strong><span class="small">until most DPDP duties apply (13 May 2027)</span></div>
<div class="tile"><strong>₹250 crore</strong><span class="small">maximum penalty for failing to protect data</span></div>
<div class="tile"><strong>₹200 crore</strong><span class="small">maximum penalty for failing to report a breach, or for children's data violations</span></div>
<div class="tile"><strong>₹50 crore</strong><span class="small">maximum penalty for other violations</span></div></div>"""


def _stages(report: dict, duties: list[dict], score: int, evidence: dict) -> str:
    llm = report["scope"].get("llm") or {}
    tested = sum(d["result"] != "Not tested" for d in duties)
    review = (f"{llm.get('checks_judged', 0)} notice checks reviewed against the legal text, each over "
              f"{llm.get('runs_completed', 1)} run(s)" if llm.get("used") else "Keyword matching only; no LLM review")
    rows = [("Outside-in scan", "COMPLETE", f"{len(report['scope']['pages'])} pages read, {len(evidence)} evidence items"),
            ("Notice review", "COMPLETE" if llm.get("used") else "LIMITED", review),
            ("Obligation testing", "PARTIAL", f"{tested} of {len(duties)} website duties tested; "
             f"{len(_needs_client_data(report))} provisions need client data"),
            ("Risk scoring", "COMPLETE", f"Risk {score}/100, a screening indicator"),
            ("Legal review", "PENDING", "Requirements catalog not yet reviewed by a qualified lawyer")]
    body = "".join(f'<div class="stage"><i>{i}</i><div><b>{e(a)}</b><span class="small"> {e(c)}</span></div><span class="tag">{e(b)}</span></div>'
                   for i, (a, b, c) in enumerate(rows, 1))
    return f'<h2 class="plain">The review in five stages</h2><p class="sub">Stages 1 to 4 use public evidence only. The client\'s documents and a lawyer\'s review complete the picture.</p>{body}'


def _clause_bar(report: dict) -> str:
    rc = report.get("rule_clauses") or {}
    if not (rc.get("info") or {}).get("used"):
        return ""
    rows = [r for r in rc["rows"] if r["testable"]]
    groups = [("Met", "Pass"), ("Partly met", "Gap"), ("Not found", "Fail")]
    counts = [(label, cls, sum(r["outcome"] == label for r in rows)) for label, cls in groups]
    counts.append(("Could not be settled", "None", len(rows) - sum(c[2] for c in counts)))
    bar = "".join(f'<span class="seg {cls}" style="flex:{n}"></span>' for _, cls, n in counts if n)
    legend = "".join(f'<span><i class="dot {cls}"></i>{n} {e(label.lower())}</span>' for label, cls, n in counts if n)
    return f'<h3>The {len(rows)} DPDP Rules clauses a website can show</h3><div class="stack">{bar}</div><div class="legend">{legend}</div>'


def _glance(report: dict, score: int, band: str, duties: list[dict], actions: list[dict]) -> str:
    rc = report.get("rule_clauses") or {}
    open_duties = sum(d["result"] in ("Fail", "Gap") for d in duties)
    review = sum(d["result"] == "Under legal review" for d in duties)
    rows = []
    for d in _ordered(duties):
        bar = (f'<div class="meter"><span style="width:{d["risk"]}%;background:{"#b42318" if d["result"] == "Fail" else "#d4560e"}"></span></div><b>{d["risk"]}</b>'
               if d["risk"] else '<span class="small">Not scored</span>' if d["result"] != "Pass" else '<span class="small">0</span>')
        rows.append(f'<tr><td><b>{e(d["name"])}</b></td><td>{_pill(d["result"])}</td><td class="riskcell">{bar}</td><td class="small">{e(d["penalty"])}</td></tr>')
    top = [a for a in actions if not a["disputed"]][:3]
    items = "".join(f'<li><b>{e(_sentence(a["action"]))}</b> <span class="small">{e(a["duty"]["owner"])}</span></li>' for a in top)
    met = ""
    if (rc.get("info") or {}).get("used"):
        tested = [r for r in rc["rows"] if r["testable"]]
        met = f'<div class="tile"><strong>{sum(r["outcome"] == "Met" for r in tested)} of {len(tested)}</strong><span class="small">Rules clauses met</span></div>'
    return f"""<section class="sec page">{_heading('glance')}<p class="sub">The whole result on one page. Each duty is explained in section 3.</p>
<div class="tiles four"><div class="tile"><strong style="color:{BAND_COLOUR[band]}">{score}/100</strong><span class="small">{e(band.lower())}, a screening indicator</span></div>
<div class="tile"><strong>{open_duties} of {len(duties)}</strong><span class="small">duties need action{f"; {review} more under legal review" if review else ""}</span></div>
{met}<div class="tile"><strong>{_days_left()} days</strong><span class="small">until most duties apply</span></div></div>
<h3>Duties</h3><table class="grid"><thead><tr><th>Duty</th><th>Result</th><th>Risk</th><th>Maximum penalty</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
{_clause_bar(report)}
{f'<h3>First three actions</h3><ol class="top">{items}</ol>' if items else ''}
<p class="note">Risk is a screening indicator: likelihood (1-5, from the worst result) × impact (3-5, from the maximum penalty) × 4. The overall score is the mean across duties tested. Where the Rules set the duty, the result comes from the Gazette clauses (not found 4, partly met 3, uncertain 2). Act-based and technical checks count as before. Checks marked Under legal review do not count.</p></section>"""


def _tidy(text: str) -> str:
    """Review output in plain words: 'Run 1 (partly_met): ... | Run 2 (met): ...'."""
    return text.replace("partly_met", "partly met").replace("not_found", "not found").replace("cannot_assess", "cannot assess").replace(" | ", " ")


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text[-1:] in ".!?" else f"{text}."


def _duty_points(d: dict, report: dict, disputed: bool = False) -> list[str]:
    """What this scan found for one duty, in full. Disputed findings are kept apart from confirmed ones."""
    points = [] if disputed else [f"{c['id']} ({c['outcome'].lower()}): {_tidy(c['reasoning'])}" for c in d["clause_rows"] if c["outcome"] != "Met"]
    points += [_tidy(_plain(f["detail"])) for f in d["findings"]
               if f["status"] in ("fail", "partial") and bool(f.get("under_legal_review")) == disputed]
    vendors = sorted({v["vendor"] for v in (report.get("observations") or {}).get("vendors", [])})
    if d["name"] == "Consent and cookies" and vendors and not disputed:
        points.append(f"Seen before any choice was made: {', '.join(vendors)}")
    return [_sentence(p) for p in points]


def _risk_item(title: str, points: list[str], penalty: str) -> str:
    lines = "".join(f"<li>{e(p)}</li>" for p in points)
    return f'<li><b>{title}</b><ul class="find">{lines}</ul><span class="small">Maximum penalty: {e(penalty)}</span></li>'


def _position(report: dict, org: str, score: int, band: str, duties: list[dict]) -> str:
    scope, rc = report["scope"], report.get("rule_clauses") or {}
    tally = {r: sum(d["result"] == r for d in duties) for r in ("Fail", "Gap", "Pass", "Under legal review", "Not tested")}
    parts = [f"{tally['Fail']} failed", f"{tally['Gap']} have gaps", f"{tally['Pass']} passed",
             f"{tally['Under legal review']} are under legal review", f"{tally['Not tested']} were not tested"]
    notice = scope.get("privacy_notice_url")
    docs = len(scope.get("policy_documents") or [])
    read = f"The privacy notice read was {e(notice)}, along with {docs} other policy document(s)." if notice else "No privacy notice was found."
    if (rc.get("info") or {}).get("used"):
        rows = [r for r in rc["rows"] if r["testable"]]
        n = {k: sum(r["outcome"] == k for r in rows) for k in ("Met", "Partly met", "Not found")}
        missing = ", ".join(r["id"] for r in rows if r["outcome"] == "Not found")
        unsettled = len(rows) - sum(n.values())     # uncertain, unverified or not assessed: the counts must add up
        clauses = (f"Of the {len(rows)} DPDP Rules clauses a website can show, {n['Met']} met, {n['Partly met']} partly met, "
                   f"{n['Not found']} not found{f' ({e(missing)})' if missing else ''}"
                   f"{f' and {unsettled} could not be settled' if unsettled else ''}.")
    else:
        clauses = f"The clause-by-clause review did not run: {e((rc.get('info') or {}).get('reason', 'not run'))}."
    return f"""<p>{e(org)} scores <b>{score}/100 ({e(band.lower())})</b> on this public-website screening of {len(scope.get('pages') or [])} page(s). It covers only what a visitor's browser can see, and it is not a compliance opinion.</p>
<p>Of the {len(duties)} duties assessed, {', '.join(parts)}. {read} {clauses}</p>"""


def _action_groups(actions: list[dict]) -> list[tuple[str, str, list[dict]]]:
    groups = {"soon": [], "next": [], "disputed": []}
    for a in actions:
        groups["disputed" if a["disputed"] else "soon" if "Engineering" in a["duty"]["owner"] else "next"].append(a)
    return [("Next 30 days", "Website and engineering", groups["soon"]), ("Next 90 days", "Notices and published information", groups["next"]),
            ("After the lawyer's answer", "Act only on the items a lawyer confirms", groups["disputed"])]


def _summary(report: dict, org: str, score: int, band: str, duties: list[dict], actions: list[dict]) -> str:
    top = [d for d in _ordered(duties) if d["result"] in ("Fail", "Gap")]
    risks = "".join(_risk_item(f"{e(d['name'])}: {e(d['result'])}, risk {d['risk']}", _duty_points(d, report), d["penalty"]) for d in top)
    review = "".join(_risk_item(e(d["name"]), _duty_points(d, report, disputed=True), d["penalty"])
                     for d in _ordered(duties) if _duty_points(d, report, disputed=True))
    needs = ", ".join(dict.fromkeys(p["ref"] for p in _needs_client_data(report)))
    plan = " ".join(f"<b>{e(t)}:</b> {len(items)} action(s)." for t, _, items in _action_groups(actions) if items)
    return f"""<section class="sec page">{_heading('board')}<p class="sub">Draft for legal review. Built only from what this scan found and the stored legal text.</p>
{_position(report, org, score, band, duties)}
{f'<h3>Top risks, largest penalty first</h3><ol class="board">{risks}</ol>' if risks else '<p>No failures or gaps were recorded on the duties tested.</p>'}
{f'<h3>Under legal review, not in the score</h3><p class="small">These points may not be legal gaps. A lawyer needs to confirm them first.</p><ol class="board">{review}</ol>' if review else ''}
{f'<h3>What this scan cannot show</h3><p>A public website cannot show these, so they stay open until the client supplies evidence: {e(needs)}.</p>' if needs else ''}
<h3>Deadline and suggested plan</h3><p>Most duties apply from 13 May 2027, {_days_left()} days away. This report shows readiness for those duties, not a current breach. {plan} Section 4 lists each action with its owner. Timing is a suggestion to agree with the client.</p></section>"""


def _fix_items(report: dict, duties: list[dict], evidence: dict) -> list[dict]:
    """Every fix, most urgent first, numbered A1, A2... so a duty and the plan can point at the same action."""
    items = []
    for d in duties:
        for f in d["findings"]:
            if f["status"] in ("fail", "partial"):
                key = (bool(f.get("under_legal_review")), {"high": 0, "medium": 1, "low": 2}[f["severity"]], -IMPACT[d["penalty"]],
                       f["status"] != "fail", f["id"])
                items.append({"key": key, "action": _action(f["remediation"]), "quick": f["id"] in QUICK_WINS, "disputed": key[0], "duty": d})
        for c in d["clause_rows"]:
            if c["outcome"] != "Met":
                key = (False, 0 if c["outcome"] == "Not found" else 1, -IMPACT[d["penalty"]], False, c["id"])
                items.append({"key": key, "action": CLAUSE_FIX.get(c["id"], f"Meet {c['id']}"), "quick": False, "disputed": False, "duty": d, "clause": c["id"]})
    items.sort(key=lambda x: x["key"])
    for i, item in enumerate(items, 1):
        item["ref"] = f"A{i}"
    return items


def _shot_numbers(report: dict, duties: list[dict]) -> dict[str, str]:
    """Number the screenshots in reading order, so they run S1, S2, S3 with no gaps."""
    kept = {s["id"] for s in report.get("screenshots") or []}
    order = [x for d in _ordered(duties) for item in [*d["clause_rows"], *d["findings"]] for x in item.get("shots", []) if x in kept]
    order = list(dict.fromkeys([*order, *(s["id"] for s in report.get("screenshots") or [])]))
    return {old: f"S{i}" for i, old in enumerate(order, 1)}


def _figure(s: dict, number: str) -> str:
    title = e(SHOT_TITLES.get(s["kind"], "Screenshot"))
    return f"""<figure><figcaption><span class="ev">{e(number)}</span>{title}</figcaption><img src="data:image/jpeg;base64,{e(s['data'])}" alt="{title}">
<div class="small">{e(s['url'])} · captured {e(s['taken_at'])} · supports {e(', '.join(s['checks']))}</div></figure>"""


def _duty_block(number: int, d: dict, evidence: dict, actions: list[dict], shots: dict, numbers: dict, shown: set) -> str:
    lines = "".join(f"<li><b>{e(c['id'])}:</b> {e(_tidy(c['reasoning']))}</li>" for c in d["clause_rows"] if c["outcome"] != "Met")
    lines += "".join(f"<li>{e(_tidy(_plain(f['detail'])))} {_legal_tag(f)}</li>" for f in d["findings"]
                     if f["status"] in ("fail", "partial", "not_evaluated", "advisory"))
    if not lines:
        lines = "<li>No gaps recorded on the checks run.</li>" if d["result"] == "Pass" else "<li>Not tested in this scan.</li>"
    fixes = "".join(f'<li><span class="ev">{e(a["ref"])}</span>{e(_sentence(a["action"]))}{" <span class=quick>Quick win</span>" if a["quick"] else ""}'
                    f'{" <span class=legal>Under legal review</span>" if a["disputed"] else ""}</li>' for a in actions if a["duty"]["name"] == d["name"])
    ids = list(dict.fromkeys(x for item in [*d["clause_rows"], *d["findings"]] for x in item.get("shots", []) if x in shots))
    chips = "".join(f'<span class="ev">{e(evidence[f["id"]])}</span>' for f in d["findings"] if f["id"] in evidence)
    chips += "".join(f'<span class="ev">{e(numbers[x])}</span>' for x in ids)
    new = [x for x in ids if x not in shown]
    shown.update(new)
    risk = f'Risk <b>{d["risk"]}</b> (L{d["likelihood"]} × I{d["impact"]})' if d["risk"] else "Not scored" if d["result"] != "Pass" else "Risk 0"
    return f"""<article class="duty is-{RESULT_CLASS[d['result']]}"><header><h3><span class="num">3.{number}</span>{e(d['name'])}</h3>{_pill(d['result'])}</header>
<div class="dmeta"><span>{e(d['ref'])}</span><span>{risk}</span><span>Maximum penalty {e(d['penalty'])}</span><span>Owner: {e(d['owner'])}</span></div>
<h4>What we found</h4><ul class="find">{lines}</ul>
{f'<h4>What to do</h4><ul class="fixes">{fixes}</ul>' if fixes else ''}
{f'<div class="cites">Evidence {chips}</div>' if chips else ''}{''.join(_figure(shots[x], numbers[x]) for x in new)}</article>"""


def _findings(report: dict, duties: list[dict], evidence: dict, actions: list[dict], numbers: dict) -> str:
    shots = {s["id"]: s for s in report.get("screenshots") or []}
    shown: set = set()
    blocks = "".join(_duty_block(i, d, evidence, actions, shots, numbers, shown) for i, d in enumerate(_ordered(duties), 1))
    rest = "".join(_figure(s, numbers[k]) for k, s in shots.items() if k not in shown)
    note = ("<p class=\"note\">Screenshots were taken during the scan, with nothing clicked. They show what a visitor saw, except that the orange outline and yellow "
            "background were added by the scanner to mark the passage. Trackers and missing wording can't be seen in a picture. These are findings, not legal conclusions.</p>"
            if shots else "")
    return f"""<section class="sec page">{_heading('findings')}<p class="sub">One block per duty: what we found, what to do, and the evidence beside it. A numbers are actions in section 4, E numbers are in appendix D, and S numbers are screenshots.</p>
{note}{blocks}{f'<h3>Other screenshots</h3>{rest}' if rest else ''}</section>"""


def _plan(report: dict, actions: list[dict]) -> str:
    blocks = []
    for title, sub, items in _action_groups(actions):
        rows = "".join(f'<tr><td class="ev">{e(a["ref"])}</td><td>{e(_sentence(a["action"]))}{" <span class=quick>Quick win</span>" if a["quick"] else ""}</td>'
                       f'<td class="small">{e(a["duty"]["name"])}</td><td class="small">{e(a["duty"]["owner"])}</td></tr>' for a in items)
        if rows:
            blocks.append(f'<h3>{e(title)}</h3><p class="small">{e(sub)}</p><table class="actions"><thead><tr><th>#</th><th>Action</th><th>Duty</th><th>Owner</th></tr></thead><tbody>{rows}</tbody></table>')
    deadline = ENFORCEMENT_DATE.strftime("%d %B %Y").lstrip("0")
    last = [f"Gather the client evidence for the {len(_needs_client_data(report))} obligations a website cannot show (appendix C).", "Re-scan and re-score after the fixes."]
    closing = "".join(f"<li>{e(x)}</li>" for x in last)
    return f"""<section class="sec page">{_heading('plan')}<p class="sub">Most urgent first within each group. Timing is a suggestion to agree with the client.</p>
{''.join(blocks) or '<p>No fixes recorded.</p>'}<h3>Before {e(deadline)}</h3><ul class="find">{closing}</ul></section>"""


def _rule_clauses(report: dict, numbers: dict) -> str:
    rc = report.get("rule_clauses") or {}
    rows = rc.get("rows", [])
    tested = [r for r in rows if r["testable"]]
    if not rows:
        return ""
    if not (rc.get("info") or {}).get("used"):
        reason = (rc.get("info") or {}).get("reason", "not run")
        return f'<section class="sec page">{_heading("clauses")}<p class="sub">Not assessed in this scan: {e(reason)}.</p></section>'
    body = []
    for r in tested:
        quote = f"<blockquote>{e(r['quote'][:260])}</blockquote>" if r["quote"] else ""
        src = f'<div class="small url">{e(r["source_url"])}</div>' if r["source_url"] else ""
        chips = "".join(f'<span class="ev">{e(numbers.get(s, s))}</span>' for s in r.get("shots", []))
        body.append(f'<tr><td style="width:15%"><b>{e(r["id"])}</b><br>{_pill(r["outcome"])}</td><td style="width:33%" class="small">{e(r["text"])}</td>'
                    f'<td>{e(_tidy(r["reasoning"]))}{quote}{src}{chips}</td></tr>')
    other = [r for r in rows if not r["testable"]]
    summary = " · ".join(f"{e(k)}: {v}" for k, v in rc["counts"].items())
    ids = ", ".join(e(r["id"]) for r in other)
    return f"""<section class="sec page">{_heading('clauses')}
<p class="sub">Each clause below is the exact Gazette text, taken from the stored PDF by code. The site was tested against that wording. These results feed the risk score.</p>
<p class="small">{summary}</p>
<table><thead><tr><th>Clause</th><th>Gazette text</th><th>Assessment</th></tr></thead><tbody>{''.join(body)}</tbody></table>
<h3>Not testable from a website ({len(other)} clauses)</h3><p class="small">{ids}</p></section>"""


def _before_consent(report: dict) -> str:
    o = report.get("observations") or {}
    vendors, cookies, headers = o.get("vendors", []), o.get("cookies", []), o.get("headers", {})
    ticks = "".join(f'<span class="{"ok" if ok else "no"}">{"✓" if ok else "✗"}</span><span>{e(name)}</span>' for name, ok in headers.items())
    grouped: dict[tuple, list[str]] = {}
    for v in vendors:
        grouped.setdefault((v["vendor"], v["kind"]), []).append(v["host"])
    vrows = "".join(f'<tr><td><b>{e(name)}</b></td><td>{e(kind)}</td><td class="small">{e(", ".join(hosts))}</td></tr>' for (name, kind), hosts in grouped.items())
    crows = "".join(f'<tr><td>{e(c["name"])}</td><td>{e(c["domain"])}</td><td>{e(c["purpose"])}</td></tr>' for c in cookies)
    banner = "yes" if o.get("banner") else "none detected"
    return f"""<section class="sec">{_heading('consent')}
<p class="sub">We loaded the start page in a real browser and clicked nothing. Everything below happened without any consent.</p>
<div class="tiles three"><div class="tile"><strong>{len(cookies)}</strong><span class="small">cookies set</span></div>
<div class="tile"><strong>{o.get('third_party_count', 0)}</strong><span class="small">third-party domains</span></div>
<div class="tile"><strong>{len(grouped)}</strong><span class="small">known vendors</span></div></div>
<p><b>Consent banner:</b> <span class="{'ok' if o.get('banner') else 'no'}"><b>{e(banner)}</b></span></p>
<p class="hdrs"><b>HTTPS:</b> <span class="{'ok' if o.get('https') else 'no'}"><b>{'yes' if o.get('https') else 'no'}</b></span> {ticks}</p>
{f'<table><thead><tr><th>Vendor</th><th>Category</th><th>Domains</th></tr></thead><tbody>{vrows}</tbody></table><br>' if vrows else ''}
{f'<table class="dense"><thead><tr><th>Cookie</th><th>Set by</th><th>Likely purpose</th></tr></thead><tbody>{crows}</tbody></table>' if crows else ''}
</section>"""


def _client_data(report: dict) -> str:
    rows = "".join(f'<tr><td style="width:40%"><b>{e(p["ref"])}</b><br><span class="small">{e(p["title"])}</span></td><td>{e(p["manual_evidence_needed"])}</td></tr>'
                   for p in _needs_client_data(report))
    return f"""<section class="sec">{_heading('client')}<p class="sub">A public website cannot show these obligations. They stay open until the client supplies the evidence.</p>
<table><thead><tr><th>Provision</th><th>Evidence to request</th></tr></thead><tbody>{rows}</tbody></table></section>"""


def _evidence(report: dict, evidence: dict) -> str:
    notice = report["scope"].get("privacy_notice_url") or report["final_url"]
    rows = []
    for f in report["findings"]:
        if f["id"] not in evidence:
            continue
        source = f.get("source_url") or (notice if f.get("method") == "policy_text" else report["final_url"])
        quote = "".join(f"<blockquote>{e(x[:300])}</blockquote>" for x in f["evidence"][:2])
        rows.append(f'<tr><td class="ev" style="width:6%">{e(evidence[f["id"]])}</td><td style="width:18%">{e(TOPIC.get(f["id"], ""))}</td>'
                    f'<td>{e(f["title"])}{quote}<div class="small url">{e(source)}</div></td></tr>')
    return f"""<section class="sec">{_heading('evidence')}<p class="sub">Every cited finding traces back to these items.</p>
<table><thead><tr><th>ID</th><th>Topic</th><th>Observation and source</th></tr></thead><tbody>{''.join(rows)}</tbody></table></section>"""


def _scope(report: dict) -> str:
    sc = report["scope"]
    hosts = sc["crawl"].get("external_hosts") or []
    pages = "".join(f'<tr><td>{e(p["url"])}</td><td style="width:7%">{e(p["status"])}</td><td style="width:7%">{e(p["forms"])}</td></tr>' for p in sc["pages"])
    limits = "".join(f"<li>{e(x)}</li>" for x in sc["not_tested"])
    notice_url = sc.get("privacy_notice_url")
    docs = "".join(f"<li>{e(d['title'] or d['url'])}<br><span class=\"small\">{e(d['url'])}</span></li>" for d in sc.get("policy_documents", []))
    read = (f'<h3>Policy documents read</h3><ul class="find"><li>Main notice<br><span class="small">{e(notice_url)}</span></li>{docs}</ul>'
            if notice_url else "")
    stopped = sc["crawl"].get("stopped_early")
    sources = "; ".join(f"{d['id']} ({d['kind']}, sha256 {d['sha256'][:12]}…)" for d in sc.get("legal_sources", []))
    return f"""<section class="sec">{_heading('scope')}
<p class="sub">A screening of one automated visit. It is not a certification or legal advice, and the requirements catalog has not been reviewed by a lawyer.</p>
{f'<p class="note"><b>The crawl stopped early:</b> {e(stopped)}. Findings cover only the pages below.</p>' if stopped else ''}
{f'<p><b>Outside domains followed:</b> {e(", ".join(hosts))}. Confirm each belongs to the same organisation.</p>' if hosts else ''}
{read}<h3>Not tested</h3><ul class="find">{limits}</ul>
<h3>Pages assessed</h3><table class="dense"><thead><tr><th>Page</th><th>HTTP</th><th>Forms</th></tr></thead><tbody>{pages}</tbody></table>
{f'<p class="small">Legal text read from the stored files: {e(sources)}.</p>' if sources else ''}
<p class="small">Catalog v{e(report['catalog']['catalog_version'])}. {e(report['catalog']['rules'])}, {e(report['catalog']['law_snapshot']['rules_notification'])}.</p></section>"""


def _blocked(report: dict, org: str, generated: str) -> str:
    return f"""<section class="cover"><div class="band">SCAN INCONCLUSIVE</div><h1>{e(org)}</h1>
<p>{e(report['blocked'])}</p><div class="fine">Generated {e(generated)}. Nothing here is a finding about this site. Ask the client to allow-list the scanner, then rescan.</div></section>"""


def render_html(report: dict, organisation: str = "", pages: dict | None = None) -> str:
    """`pages` maps a section to its page number. It is known only after a first print, so write_pdf prints twice."""
    org = organisation or urlparse(report["final_url"] or report["target"]).hostname or report["target"]
    generated = dt.datetime.now().strftime("%d/%m/%Y, %I:%M %p")
    if report.get("blocked"):
        body = _blocked(report, org, generated)
    else:
        duties = assess_duties(report)
        score, band = overall_risk(duties)
        evidence = build_evidence(report)
        actions = _fix_items(report, duties, evidence)
        numbers = _shot_numbers(report, duties)
        front = f'<section class="sec page">{_contents(pages)}{_why_now()}{_stages(report, duties, score, evidence)}</section>'
        body = "".join([_cover(report, org, score, band, duties, evidence, generated), front, _glance(report, score, band, duties, actions),
                        _summary(report, org, score, band, duties, actions), _findings(report, duties, evidence, actions, numbers), _plan(report, actions),
                        _rule_clauses(report, numbers), _before_consent(report), _client_data(report), _evidence(report, evidence), _scope(report)])
    return f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>DPDP readiness report: {e(org)}</title><style>{CSS}</style></head><body><main>{body}</main></body></html>'


def reports_dir() -> Path:
    return Path(os.environ.get("DPDP_REPORTS_DIR") or Path(__file__).resolve().parents[2] / "reports")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "site"


def section_pages(pdf_path: Path) -> dict[str, int]:
    """Where each section starts in a printed report. The cover and contents pages are skipped."""
    from pypdf import PdfReader
    found: dict[str, int] = {}
    texts = [p.extract_text() or "" for p in PdfReader(str(pdf_path)).pages]
    for anchor, number, title in SECTIONS:
        heading = re.compile(rf"^\s*{number}\s*{re.escape(title)}\s*$", re.M)
        page = next((i for i, text in enumerate(texts[2:], 3) if heading.search(text)), None)
        if page:
            found[anchor] = page
    return found


async def write_pdf(report: dict, organisation: str = "") -> dict:
    """Save the report as HTML and PDF. Returns their paths."""
    host = urlparse(report["final_url"] or report["target"]).hostname or report["target"]
    out = reports_dir()
    out.mkdir(parents=True, exist_ok=True)
    stem = out / f"{_slug(host)}-{dt.date.today().isoformat()}"
    html_path, pdf_path = Path(f"{stem}.html"), Path(f"{stem}.pdf")
    footer = ('<div style="width:100%;font:8px Arial;color:#7a8394;padding:0 14mm;display:flex;justify-content:space-between">'
              f'<span>DPDP readiness report: {e(host)} · Preliminary, not legal advice</span>'
              '<span><span class="pageNumber"></span>/<span class="totalPages"></span></span></div>')
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page(java_script_enabled=False)    # the page holds site text: run nothing

            async def print_pdf(doc: str) -> None:
                await page.set_content(doc, wait_until="load")
                await page.pdf(path=str(pdf_path), format="A4", print_background=True, display_header_footer=True,
                               header_template="<span></span>", footer_template=footer,
                               margin={"top": "14mm", "bottom": "16mm", "left": "13mm", "right": "13mm"})

            doc = render_html(report, organisation)
            await print_pdf(doc)
            if not report.get("blocked"):
                doc = render_html(report, organisation, section_pages(pdf_path))
                await print_pdf(doc)
        finally:
            await browser.close()
    html_path.write_text(doc, encoding="utf-8")
    return {"pdf": str(pdf_path), "html": str(html_path)}
