"""Passage screenshots: real captures, the limits on where they go, and how they link into the report."""
import asyncio
import base64

import pytest

from dpdp_mcp import shots
from dpdp_mcp.report import build_report, screenshots
from dpdp_mcp import report_html as rh
from test_report_html import ev
from test_scan import _serve

PAGE = """<html><body><h1>Policy</h1><div style="height:2000px"></div>
<p>We may use your data for any other purpose among other things.</p>
<p style="display:none">Hidden wording stays hidden.</p>
<div style="height:0;overflow:hidden"><p>Wording inside a closed menu.</p></div>
<div class="accordion"><h3>How to get in touch</h3><div style="display:none"><p>Wording inside a collapsed section.</p></div></div><footer>Foot</footer></body></html>"""


@pytest.fixture
def site(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text(PAGE)
    srv = _serve(tmp_path)
    monkeypatch.setenv("DPDP_ALLOW_PRIVATE", "1")
    yield f"http://127.0.0.1:{srv.server_port}/"
    srv.shutdown()


def run(url, *items, known=True):
    e = ev(final_url=url, page_texts={url: "text"} if known else {})
    asyncio.run(shots._visit_all(e, list(items)))
    return e


def item(url, text, kind="quote"):
    return {"for": ["Rule 3(a)"], "kind": kind, "url": url, "text": text}


def test_a_found_passage_gives_a_real_jpeg_that_names_what_it_proves(site):
    e = run(site, item(site, "any other purpose among other things"))
    assert len(e.shots) == 1 and e.shots[0]["for"] == ["Rule 3(a)"] and e.shots[0]["kind"] == "quote"
    assert base64.b64decode(e.shots[0]["data"])[:3] == b"\xff\xd8\xff"


@pytest.mark.parametrize("text", ["Wording that is not on this page at all", "Hidden wording stays hidden.", "Wording inside a closed menu.", "Wording inside a collapsed section."])
def test_no_picture_when_the_wording_is_absent_or_hidden(site, text):
    assert run(site, item(site, text)).shots == []


def test_results_resting_on_one_passage_share_one_picture(site):
    first, second = item(site, "any other purpose among other things"), {**item(site, "We may use your data for any other"), "for": ["Rule 3(b)(ii)"]}
    e = run(site, first, second)
    assert len(e.shots) == 1 and e.shots[0]["for"] == ["Rule 3(a)", "Rule 3(b)(ii)"]


def test_the_picture_is_cropped_close_to_the_passage(site):
    e = run(site, item(site, "any other purpose among other things"))
    data = base64.b64decode(e.shots[0]["data"])
    start = data.index(b"\xff\xc0")      # JPEG frame header holds the height
    assert int.from_bytes(data[start + 5:start + 7], "big") < 900 * 1.5


def test_footer_shot_needs_no_wording(site):
    assert run(site, item(site, "", "footer")).shots[0]["kind"] == "footer"


def test_only_pages_already_assessed_are_revisited(site, monkeypatch):
    called = []

    async def spy(e, items):
        called.extend(items)
    monkeypatch.setattr(shots, "_visit_all", spy)
    monkeypatch.setattr(shots, "evidence_items", lambda e: [item("https://elsewhere.example/x", "words")])
    asyncio.run(shots.evidence_shots(ev()))
    assert called == []


def test_private_addresses_are_refused(monkeypatch):
    monkeypatch.delenv("DPDP_ALLOW_PRIVATE", raising=False)
    called = []

    async def spy(e, items):
        called.extend(items)
    url = "http://127.0.0.1:9/"
    monkeypatch.setattr(shots, "_visit_all", spy)
    monkeypatch.setattr(shots, "evidence_items", lambda e: [item(url, "words")])
    asyncio.run(shots.evidence_shots(ev(final_url=url)))
    assert called == []


def test_a_failure_never_reaches_the_scan(monkeypatch):
    def boom(e):
        raise RuntimeError("no")
    monkeypatch.setattr(shots, "evidence_items", boom)
    asyncio.run(shots.evidence_shots(ev()))


def rows(outcome, quote="q"):
    return [{"id": "Rule 3(a)", "testable": True, "outcome": outcome, "quote": quote, "reasoning": "why", "source_url": "https://shop.example/privacy"}]


def shot(sid="S1", kind="quote", owners=("Rule 3(a)",)):
    return {"id": sid, "kind": kind, "url": "u", "taken_at": "t", "data": "eA==", "for": list(owners)}


def test_a_passage_links_to_its_unmet_clause():
    r = rows("Partly met")
    out = screenshots(ev(shots=[shot()]), [], r)
    assert out[0]["checks"] == ["Rule 3(a)"] and out[0]["details"] == ["Rule 3(a): why"] and r[0]["shots"] == ["S1"]


def test_a_met_clause_keeps_no_picture():
    assert screenshots(ev(shots=[shot()]), [], rows("Met")) == []


def test_a_not_found_clause_points_at_the_notice_read():
    r = rows("Not found", "")
    out = screenshots(ev(shots=[shot(kind="notice", owners=())]), [], r)
    assert out[0]["checks"] == ["Rule 3(a)"] and r[0]["shots"] == ["S1"]


def test_the_report_says_the_highlight_was_added():
    report = build_report(ev())
    report["screenshots"] = [{**shot(), "checks": ["Rule 3(a)"], "details": ["x"]}]
    doc = rh.render_html(report, "Shop")
    assert "added by the scanner" in doc and "The passage behind this result" in doc
