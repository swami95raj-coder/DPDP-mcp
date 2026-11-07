import asyncio
import datetime as dt
from pathlib import Path

import pytest


from dpdp_mcp import report_html as rh
from dpdp_mcp.collector import Evidence
from dpdp_mcp.report import build_report, load_catalog


def ev(**kw):
    base = dict(url="https://shop.example", final_url="https://shop.example/", status=200, html_lang="en",
                privacy_url="https://shop.example/privacy", privacy_text="We collect your name. " * 40,
                pages=[{"url": "https://shop.example/", "status": 200, "depth": 0, "title": "t", "forms": 0, "why": "start page"}])
    return Evidence(**{**base, **kw})


TRACKER = {"url": "https://www.google-analytics.com/g", "host": "www.google-analytics.com", "type": "xhr", "page": "https://shop.example/"}


def test_every_check_belongs_to_exactly_one_duty():
    ids = [c for d in rh.DUTIES for c in d["checks"]]
    assert len(ids) == len(set(ids))
    assert set(ids) == {c["id"] for c in load_catalog()["checks"]}


def test_all_sections_are_present_and_nothing_is_branded_as_another_product():
    doc = rh.render_html(build_report(ev(requests=[TRACKER])), "Shop Ltd")
    for title in ("Why now", "The review in five stages", "Contents", "At a glance", "Board summary", "Findings by duty", "Action plan",
                  "What happens before a visitor says yes", "Needs client data", "Evidence register", "Scope and limits"):
        assert title in doc, title
    assert "Shop Ltd" in doc and "PRELIMINARY · AWAITING LEGAL REVIEW" in doc
    assert "salient" not in doc.lower() and "cert-in" not in doc.lower()      # no unverified claims


def test_site_text_is_escaped():
    evil = '<script>alert(1)</script>'
    doc = rh.render_html(build_report(ev(banners=[{"text": evil, "buttons": [evil]}],
                                         cookies_pre_consent=[{"name": evil, "domain": "x"}])), evil)
    assert "<script>" not in doc and "&lt;script&gt;" in doc


def test_disputed_checks_are_labelled_and_never_drive_the_score():
    report = build_report(ev())
    duties = {d["name"]: d for d in rh.assess_duties(report)}
    assert duties["Retention and erasure"]["result"] == "Under legal review"   # CHK-009 only
    assert duties["Retention and erasure"]["risk"] == 0
    doc = rh.render_html(report)
    assert "Under legal review" in doc


def test_score_formula_and_bands():
    d = lambda r, risk: {"result": r, "risk": risk}
    assert rh.overall_risk([d("Fail", 60), d("Pass", 0)]) == (30, "MEDIUM RISK")
    assert rh.overall_risk([d("Fail", 100), d("Gap", 60)]) == (80, "CRITICAL RISK")
    assert rh.overall_risk([d("Not tested", 0), d("Under legal review", 0)]) == (0, "LOW RISK")


def test_failed_consent_duty_scores_as_a_fail():
    r = build_report(ev(requests=[TRACKER]))
    consent = next(d for d in rh.assess_duties(r) if d["name"] == "Consent and cookies")
    assert consent["result"] == "Fail" and (consent["likelihood"], consent["impact"], consent["risk"]) == (5, 3, 60)


def test_days_to_enforcement_is_live():
    doc = rh.render_html(build_report(ev()))
    assert f"{(rh.ENFORCEMENT_DATE - dt.date.today()).days} days" in doc


def test_evidence_ids_are_cited_and_listed():
    report = build_report(ev(requests=[TRACKER]))
    ids = rh.build_evidence(report)
    doc = rh.render_html(report)
    assert ids and all(f">{v}<" in doc for v in ids.values())


def test_blocked_scan_produces_an_inconclusive_page_with_no_score():
    doc = rh.render_html(build_report(ev(status=403)), "Shop Ltd")
    assert "SCAN INCONCLUSIVE" in doc and "risk / 100" not in doc


def test_observations_separate_first_and_third_parties():
    o = build_report(ev(requests=[TRACKER, {"url": "https://cdn.shop.example/a.js", "host": "cdn.shop.example", "type": "script",
                                            "page": "https://shop.example/"}]))["observations"]
    assert o["third_party_count"] == 1 and o["vendors"][0]["vendor"] == "Google Analytics"


def test_a_real_pdf_is_written(tmp_path, monkeypatch):
    monkeypatch.setenv("DPDP_REPORTS_DIR", str(tmp_path))
    paths = asyncio.run(rh.write_pdf(build_report(ev(requests=[TRACKER])), "Shop Ltd"))
    pdf = Path(paths["pdf"]).read_bytes()
    assert pdf.startswith(b"%PDF-") and len(pdf) > 20000
    import pypdf
    reader = pypdf.PdfReader(paths["pdf"])
    text = " ".join(p.extract_text() or "" for p in reader.pages)
    assert len(reader.pages) >= 5 and "Findings by duty" in text and "Shop Ltd" in text


def test_pdf_format_through_the_tool(tmp_path, monkeypatch):
    from dpdp_mcp import server
    from test_scan import FIXTURES, _serve
    monkeypatch.setenv("DPDP_REPORTS_DIR", str(tmp_path))
    monkeypatch.setenv("DPDP_ALLOW_PRIVATE", "1")
    srv = _serve(FIXTURES / "good")
    try:
        out = asyncio.run(server.scan_website(f"http://127.0.0.1:{srv.server_port}", format="pdf", max_pages=2, use_llm="no"))
    finally:
        srv.shutdown()
    assert "PDF report:" in out and ".pdf" in out and list(tmp_path.glob("*.pdf"))


@pytest.mark.parametrize("raw,expected", [
    ("Rules 3(c)(ii) and 14(1): describe the rights.", "Describe the rights."),
    ("Rule 3(b)(i): give an itemised description.", "Give an itemised description."),
    ("s.13(1), Rule 14(3): describe how to raise a grievance.", "Describe how to raise a grievance."),
    ("Good practice: say how consent is obtained.", "Say how consent is obtained."),
    ("Block analytics tags until opt-in.", "Block analytics tags until opt-in."),
])
def test_fix_titles_lead_with_the_action(raw, expected):
    assert rh._action(raw) == expected


@pytest.mark.parametrize("name,purpose", [("__cf_bm", "Cloudflare (security)"), ("PHPSESSID", "session / security"),
                                          ("AMCV_abc", "Adobe (analytics or targeting)"), ("_ga_XYZ", "Google Analytics"),
                                          ("_fbp", "Meta Pixel"), ("mystery", "unknown")])
def test_known_cookies_are_named(name, purpose):
    from dpdp_mcp.checks import cookie_purpose
    assert cookie_purpose(name) == purpose


def clause_report(outcomes):
    """A report whose Rules clause results are given directly. Clauses not named are Met."""
    outcomes = {**dict.fromkeys(rh.CLAUSE_FIX, "Met"), **outcomes}
    report = build_report(ev())
    report["rule_clauses"] = {"info": {"used": True}, "counts": {}, "rows": [
        {"id": k, "text": "t", "applies_to": "Data Fiduciary", "testable": True, "outcome": v, "reasoning": f"why {k}", "quote": "", "source_url": ""}
        for k, v in outcomes.items()]}
    return report


def duty(report, name):
    return next(d for d in rh.assess_duties(report) if d["name"] == name)


def test_clauses_drive_the_duty_and_replace_the_notice_checks():
    r = clause_report({"Rule 3(c)(iii)": "Not found", "Rule 3(a)": "Met"})
    d = duty(r, "Privacy notice")
    assert d["result"] == "Gap" and d["likelihood"] == 4 and d["risk"] == 48
    assert not any(f.get("method") == "policy_text" for f in d["findings"])


@pytest.mark.parametrize("outcome,likelihood", [("Not found", 4), ("Partly met", 3), ("Uncertain", 2), ("Unverified", 2)])
def test_each_clause_outcome_sets_likelihood(outcome, likelihood):
    assert duty(clause_report({"Rule 14(1)(b)": outcome}), "User rights")["likelihood"] == likelihood


def test_a_duty_whose_clauses_are_all_met_is_not_a_gap():
    d = duty(clause_report({"Rule 3(c)(ii)": "Met", "Rule 14(1)(a)": "Met", "Rule 14(1)(b)": "Met"}), "User rights")
    assert d["result"] == "Pass" and d["risk"] == 0


def test_act_based_checks_still_count_alongside_clauses():
    r = build_report(ev(requests=[TRACKER]))
    r["rule_clauses"] = {"info": {"used": True}, "counts": {}, "rows": []}
    assert duty(r, "Consent and cookies")["result"] == "Fail"


def test_without_clause_results_the_old_checks_apply():
    d = duty(build_report(ev()), "User rights")
    assert d["clause_rows"] == [] and any(f["id"] == "CHK-004" for f in d["findings"])


def test_fix_list_and_findings_cite_the_clause():
    doc = rh.render_html(clause_report({"Rule 3(c)(iii)": "Not found", "Rule 9": "Met"}))
    assert "Give the link and means to complain to the Data Protection Board" in doc and "why Rule 3(c)(iii)" in doc
    assert "why Rule 9" not in doc.split('id="plan"')[1].split('id="clauses"')[0]
    assert "These results feed the risk score" in doc


def test_every_testable_clause_has_a_duty_and_a_fix():
    mapped = {c for d in rh.DUTIES for c in d.get("clauses", [])}
    assert mapped == set(rh.CLAUSE_FIX) and len(mapped) == 10


def test_a_duty_cannot_pass_on_one_met_clause_while_others_are_unassessed():
    r = clause_report({"Rule 3(c)(ii)": "Met", "Rule 14(1)(a)": "Cannot assess", "Rule 14(1)(b)": "Not reviewed"})
    d = duty(r, "User rights")
    assert any(f.get("method") == "policy_text" for f in d["findings"])     # the notice checks still count
    assert d["result"] != "Pass"


def test_unanswered_clauses_with_only_a_gap_still_show_the_gap():
    d = duty(clause_report({"Rule 3(c)(ii)": "Not found", "Rule 14(1)(a)": "Cannot assess"}), "User rights")
    assert d["result"] in ("Gap", "Fail") and d["likelihood"] >= 4
