"""The report's layout: nothing lost, nothing shown twice, and a contents page that tells the truth."""
import asyncio
import html
import re

from pypdf import PdfReader

from dpdp_mcp import report_html as rh
from dpdp_mcp.report import build_report
from test_report_html import TRACKER, clause_report, ev

SHOT = {"kind": "quote", "url": "u", "taken_at": "t", "data": "eA=="}


def section(doc, start, end):
    return doc.split(f'id="{start}"')[1].split(f'id="{end}"')[0]


def test_every_open_finding_and_unmet_clause_appears_in_its_duty_block():
    report = clause_report({"Rule 3(c)(iii)": "Not found", "Rule 14(3)": "Partly met"})
    doc = html.unescape(section(rh.render_html(report, "Shop"), "findings", "plan"))
    for d in rh.assess_duties(report):
        for f in d["findings"]:
            if f["status"] in ("fail", "partial"):
                assert rh._plain(f["detail"]) in doc
        for c in d["clause_rows"]:
            if c["outcome"] != "Met":
                assert c["reasoning"] in doc


def test_every_action_is_in_the_plan_and_numbered_once():
    report = clause_report({"Rule 3(c)(iii)": "Not found"})
    doc = rh.render_html(report, "Shop")
    actions = rh._fix_items(report, rh.assess_duties(report), rh.build_evidence(report))
    plan = html.unescape(section(doc, "plan", "clauses"))
    assert [a["ref"] for a in actions] == [f"A{i}" for i in range(1, len(actions) + 1)]
    assert all(f">{a['ref']}<" in plan and a["action"] in plan for a in actions)


def test_disputed_actions_are_kept_apart_from_the_dated_plan():
    report = build_report(ev(requests=[TRACKER]))
    duties = rh.assess_duties(report)
    groups = {t: items for t, _, items in rh._action_groups(rh._fix_items(report, duties, {}))}
    assert all(a["disputed"] for a in groups["After the lawyer's answer"])
    assert not any(a["disputed"] for a in groups["Next 30 days"] + groups["Next 90 days"])


def report_with_shots():
    report = clause_report({"Rule 3(a)": "Partly met", "Rule 14(3)": "Partly met"})
    rows = {r["id"]: r for r in report["rule_clauses"]["rows"]}
    rows["Rule 3(a)"]["shots"] = ["S9", "S4"]
    rows["Rule 14(3)"]["shots"] = ["S4"]
    report["screenshots"] = [{**SHOT, "id": i, "checks": ["x"], "details": ["d"]} for i in ("S4", "S9", "S12")]
    return report


def test_each_screenshot_appears_once_and_numbers_run_without_gaps():
    doc = rh.render_html(report_with_shots(), "Shop")
    assert doc.count("<figure>") == 3
    numbers = re.findall(r'<figcaption><span class="ev">(S\d+)', doc)
    assert sorted(numbers) == ["S1", "S2", "S3"]


def test_a_screenshot_no_duty_claims_is_still_shown():
    doc = rh.render_html(report_with_shots(), "Shop")
    assert "Other screenshots" in doc


def test_the_at_a_glance_page_covers_every_duty_and_stays_out_of_disputed_actions():
    report = build_report(ev(requests=[TRACKER]))
    doc = html.unescape(section(rh.render_html(report, "Shop"), "glance", "board"))
    assert all(d["name"] in doc for d in rh.DUTIES)
    assert "Not scored" in doc


def test_contents_page_numbers_match_the_printed_pdf(tmp_path, monkeypatch):
    monkeypatch.setenv("DPDP_REPORTS_DIR", str(tmp_path))
    paths = asyncio.run(rh.write_pdf(clause_report({"Rule 3(a)": "Not found"}), "Shop"))
    reader = PdfReader(paths["pdf"])
    found = rh.section_pages(paths["pdf"])
    assert set(found) == {s[0] for s in rh.SECTIONS}
    contents = reader.pages[1].extract_text()
    for anchor, number, title in rh.SECTIONS:
        assert title in reader.pages[found[anchor] - 1].extract_text()
        assert re.search(rf"{re.escape(title)}[\s.]*{found[anchor]}\b", contents), title


def test_raw_review_wording_never_reaches_the_client():
    report = clause_report({"Rule 9": "Uncertain"})
    row = next(r for r in report["rule_clauses"]["rows"] if r["id"] == "Rule 9")
    row["reasoning"] = "Run 1 (met): yes | Run 2 (partly_met): no"
    doc = rh.render_html(report, "Shop")
    assert "partly_met" not in doc and "Run 1 (met): yes Run 2 (partly met): no" in doc


def test_status_colour_marks_the_bar_not_the_text():
    doc = rh.render_html(clause_report({"Rule 3(a)": "Not found"}), "Shop")
    assert 'class="duty is-Gap"' in doc and 'class="duty Gap"' not in doc
