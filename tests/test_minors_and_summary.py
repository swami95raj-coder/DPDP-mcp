"""CHK-033 (services for under-18s) and the Board summary."""
import pytest

from dpdp_mcp import checks
from dpdp_mcp import report_html as rh
from dpdp_mcp.report import build_report
from test_report_html import TRACKER, ev

AD = {"url": "https://connect.facebook.net/en_US/fbevents.js", "host": "connect.facebook.net", "type": "xhr", "page": "https://shop.example/junior"}
JUNIOR = {"https://shop.example/junior": "Open a Junior Savings Account for your child today."}


def find(report, check):
    return next(f for f in report["findings"] if f["id"] == check)


def test_signs_plus_ad_trackers_is_a_low_confidence_finding_that_claims_no_proof():
    f = checks.chk_033(ev(page_texts=JUNIOR, requests=[AD]))
    assert (f.status, f.confidence) == ("partial", "low")
    assert "suggests, but does not show" in f.detail and "'Junior Savings Account' on /junior" in f.detail and "on /junior itself" in f.detail


def test_signs_without_ad_trackers_are_advisory():
    assert checks.chk_033(ev(page_texts=JUNIOR, requests=[TRACKER])).status == "advisory"


def test_no_signs_is_never_a_pass():
    f = checks.chk_033(ev(page_texts={"https://shop.example/": "Great shoes."}, requests=[AD]))
    assert f.status == "not_evaluated" and "does not show that none" in f.detail


@pytest.mark.parametrize("text", ["This service is not for minors account holders.", "A minor change to your account.", "Children must not open a child account here.",
                                  "Minor repairs to accounts payable."])
def test_wording_that_does_not_suggest_a_service_for_minors(text):
    assert checks.chk_033(ev(page_texts={"https://shop.example/x": text})).status == "not_evaluated"


@pytest.mark.parametrize("text", ["Minor Account", "Kids' savings account", "Accounts for minors", "Apply on behalf of a minor", "Natural guardian details"])
def test_wording_that_does(text):
    assert checks.chk_033(ev(page_texts={"https://shop.example/x": text})).status == "advisory"


def test_the_notice_itself_is_not_a_sign():
    url = "https://shop.example/privacy"
    assert checks.chk_033(ev(page_texts={url: "Junior account holders have rights."})).status == "not_evaluated"


def test_the_check_is_disputed_and_stays_out_of_the_score():
    r = build_report(ev(page_texts=JUNIOR, requests=[AD]))
    assert find(r, "CHK-033")["under_legal_review"] is True
    d = next(x for x in rh.assess_duties(r) if x["name"] == "Children and guardians")
    assert "CHK-033" in d["checks"]
    assert not [f for f in d["findings"] if f["id"] == "CHK-033" and not f["under_legal_review"]]


def board(doc):
    return doc.split('id="board"')[1].split("</section>")[0]


def test_board_summary_has_every_part_and_keeps_disputed_points_apart():
    text = board(rh.render_html(build_report(ev(page_texts=JUNIOR, requests=[AD, TRACKER])), "Shop Ltd"))
    for part in ("Top risks, largest penalty first", "Under legal review, not in the score", "What this scan cannot show", "Deadline and suggested plan", "Next 30 days"):
        assert part in text
    disputed = text.split("Under legal review, not in the score")[1].split("What this scan cannot show")[0]
    assert "suggests, but does not show" in disputed
    assert "suggests, but does not show" not in text.split("Under legal review, not in the score")[0]
    assert "up to ₹200 crore" in disputed


def test_board_summary_names_vendors_and_says_why_clauses_did_not_run():
    text = board(rh.render_html(build_report(ev(requests=[{**AD, "page": "https://shop.example/"}])), "Shop"))
    assert "Seen before any choice was made" in text and "clause-by-clause review did not run" in text


def test_board_summary_escapes_site_text():
    doc = rh.render_html(build_report(ev(privacy_url="https://shop.example/<script>", requests=[AD])), "Shop")
    assert "<script>" not in board(doc)


def test_board_summary_makes_no_claims_outside_the_store():
    text = board(rh.render_html(build_report(ev(requests=[AD])), "Shop"))
    for word in ("CERT-In", "SEBI", "43A", "RBI"):
        assert word not in text


def test_clause_counts_in_the_summary_add_up():
    report = build_report(ev())
    outcomes = ["Met", "Partly met", "Not found", "Uncertain"]
    report["rule_clauses"] = {"info": {"used": True}, "counts": {}, "rows": [
        {"id": f"Rule {i}", "text": "t", "applies_to": "x", "testable": True, "outcome": o, "reasoning": "r", "quote": "", "source_url": ""}
        for i, o in enumerate(outcomes)]}
    assert "1 met, 1 partly met, 1 not found (Rule 2) and 1 could not be settled" in board(rh.render_html(report, "Shop"))
