import asyncio
import base64
import json


from dpdp_mcp import report_html as rh
from dpdp_mcp import server
from dpdp_mcp.collector import MAX_FORM_SHOTS, Evidence, collect
from dpdp_mcp.report import build_report, to_markdown
from test_hardening import serve
from test_scan import FIXTURES, _serve


def scan(name, **kw):
    srv = _serve(FIXTURES / name)
    try:
        return asyncio.run(collect(f"http://127.0.0.1:{srv.server_port}", delay_s=0.02, **kw))
    finally:
        srv.shutdown()


def finding(report, cid):
    return next(f for f in report["findings"] if f["id"] == cid)


def test_real_jpegs_are_captured_for_the_start_page_and_forms():
    ev = scan("bad")
    kinds = [s["kind"] for s in ev.shots]
    assert "start" in kinds and "form" in kinds
    assert all(base64.b64decode(s["data"])[:3] == b"\xff\xd8\xff" for s in ev.shots)


def test_start_page_shot_backs_tracker_and_banner_findings():
    report = build_report(scan("bad"))
    start = next(s for s in report["screenshots"] if s["kind"] == "start")
    assert {"CHK-014", "CHK-015"} <= set(start["checks"]) and finding(report, "CHK-014")["shots"] == [start["id"]]


def test_flagged_and_pre_ticked_forms_are_shown():
    report = build_report(scan("bad"))
    form = next(s for s in report["screenshots"] if s["kind"] == "form")
    assert {"CHK-017", "CHK-018"} <= set(form["checks"])


def test_notice_shot_backs_absent_wording_only():
    ev = scan("lang_bad", max_pages=2)
    report = build_report(ev)
    notice = next(s for s in report["screenshots"] if s["kind"] == "notice")
    assert "CHK-006" in notice["checks"]


def test_no_finding_means_no_screenshot():
    report = build_report(scan("good", max_pages=2))
    assert all(s["checks"] for s in report["screenshots"])
    assert not any(s["kind"] == "form" for s in report["screenshots"])       # its form passes


def test_the_same_form_is_photographed_once_and_shots_are_capped():
    form = '<form><input name="email" type="email"></form>'
    routes = {"/": '<html lang="en"><body>' + form + "".join(f'<a href="/p{i}">P</a>' for i in range(3)) + "</body></html>"}
    routes.update({f"/p{i}": f'<html lang="en"><body>{form}</body></html>' for i in range(3)})
    srv, url = serve(routes)
    try:
        ev = asyncio.run(collect(url, delay_s=0.02))
    finally:
        srv.shutdown()
    assert sum(s["kind"] == "form" for s in ev.shots) == 1
    assert MAX_FORM_SHOTS == 8


def test_screenshot_failure_never_stops_a_scan(monkeypatch):
    from playwright.async_api import Page

    async def boom(self, **kw):
        raise RuntimeError("no screenshot")
    monkeypatch.setattr(Page, "screenshot", boom)
    ev = scan("bad")
    assert all(s["kind"] != "start" for s in ev.shots)
    assert ev.pages and ev.error is None


def test_pdf_embeds_the_images_and_uses_finding_language(tmp_path, monkeypatch):
    import pypdf
    monkeypatch.setenv("DPDP_REPORTS_DIR", str(tmp_path))
    report = build_report(scan("bad"))
    html = rh.render_html(report, "Shop")
    assert "data:image/jpeg;base64," in html and "findings, not legal conclusions" in html
    assert "violation" not in html.split('id="findings"')[1].split('id="plan"')[0].lower()    # no legal conclusion is attached to a picture
    paths = asyncio.run(rh.write_pdf(report, "Shop"))
    assert sum(len(p.images) for p in pypdf.PdfReader(paths["pdf"]).pages) >= 2


def test_evidence_chips_cite_the_screenshot():
    report = build_report(scan("bad"))
    sid = finding(report, "CHK-014")["shots"][0]
    assert f'<span class="ev">{sid}</span>' in rh.render_html(report)


def test_captions_are_escaped():
    ev = Evidence(url="https://x.example", final_url="https://x.example/", status=200,
                  banners=[], requests=[{"url": "https://www.google-analytics.com/g", "host": "www.google-analytics.com", "type": "xhr", "page": ""}],
                  shots=[{"id": "S1", "kind": "start", "url": "https://x.example/<script>", "taken_at": "now", "data": "AA=="}])
    assert "<script>" not in rh.render_html(build_report(ev))


def test_json_output_omits_image_data_and_markdown_mentions_them(monkeypatch):
    monkeypatch.setenv("DPDP_ALLOW_PRIVATE", "1")
    srv = _serve(FIXTURES / "bad")
    try:
        out = asyncio.run(server.scan_website(f"http://127.0.0.1:{srv.server_port}", format="json", max_pages=1, use_llm="no"))
    finally:
        srv.shutdown()
    shots = json.loads(out)["screenshots"]
    assert shots and all("data" not in s for s in shots)
    assert "Screenshots:" in to_markdown(build_report(scan("bad", max_pages=1)))


def test_no_shots_leaves_the_section_out():
    assert "<figure>" not in rh.render_html(build_report(Evidence(url="https://x.example", final_url="https://x.example/", status=200)))


def test_form_with_no_visible_size_falls_back_to_the_page():
    srv, url = serve({"/": '<html lang="en"><body><h1>Update details</h1><form style="height:0;overflow:hidden">'
                           '<input name="full_name"><input name="mobile" type="tel"></form></body></html>'})
    try:
        ev = asyncio.run(collect(url, delay_s=0.02))
    finally:
        srv.shutdown()
    assert ev.forms[0].get("shot") and any(s["kind"] == "form" for s in build_report(ev)["screenshots"])
