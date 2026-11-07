import asyncio
from urllib.parse import urlparse

import pytest

from dpdp_mcp.collector import collect
from dpdp_mcp.report import build_report, to_markdown
from test_scan import FIXTURES, _serve


@pytest.fixture(scope="module")
def site():
    srv = _serve(FIXTURES / "crawl")
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def paths(ev):
    return {urlparse(p["url"]).path for p in ev.pages}


def run(url, **kw):
    return asyncio.run(collect(url, delay_s=0.05, **kw))


def test_crawls_same_site_pages_and_finds_form_on_subpage(site):
    ev = run(site)
    assert {"/", "/privacy-policy", "/contact", "/about", "/deep1", "/deep2"} <= paths(ev)
    report = build_report(ev)
    f018 = next(f for f in report["findings"] if f["id"] == "CHK-018")
    assert f018["status"] == "fail"
    assert any("/contact" in e for e in f018["evidence"])      # names the page the form is on


def test_skips_robots_external_assets_and_too_deep(site):
    ev = run(site, max_depth=2)
    visited = paths(ev)
    assert "/private" not in visited
    assert any("robots.txt" in s["reason"] and s["url"].endswith("/private") for s in ev.crawl_skipped)
    assert not any("external.example.org" in p["url"] for p in ev.pages)
    assert not any(p["url"].endswith(".pdf") for p in ev.pages)
    assert "/deep3" not in visited                              # depth 3 > max_depth 2


def test_respect_robots_can_be_disabled(site):
    assert "/private" in paths(run(site, respect_robots=False))


def test_page_limit_and_priority_order(site):
    ev = run(site, max_pages=3)
    assert len(ev.pages) == 3
    # homepage, privacy notice, then the highest-priority page (contact beats about/deep)
    assert paths(ev) == {"/", "/privacy-policy", "/contact"}
    assert any("page limit" in s["reason"] for s in ev.crawl_skipped)


def test_report_lists_crawled_pages(site):
    md = to_markdown(build_report(run(site, max_pages=4)))
    assert "| Page | HTTP | Depth | Forms | Why visited |" in md
    assert "/contact" in md and "robots.txt honoured" in md


def test_blocked_homepage_is_not_crawled():
    import http.server, threading

    hits = []
    class Deny(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path); self.send_response(403); self.end_headers(); self.wfile.write(b"no")
        def log_message(self, *a): pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Deny)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ev = run(f"http://127.0.0.1:{srv.server_port}")
    finally:
        srv.shutdown()
    assert len(ev.pages) == 1                                   # no follow-up crawling of a blocking site
    assert [h for h in hits if h not in ("/", "/robots.txt")] == []


def test_sibling_variants_cannot_crowd_out_other_pages():
    srv = _serve(FIXTURES / "siblings")
    try:
        ev = run(f"http://127.0.0.1:{srv.server_port}", max_pages=5)
    finally:
        srv.shutdown()
    got = paths(ev)
    cookie_pages = {p for p in got if p.startswith("/cookie-policy/")}
    assert "/contact" in got                       # not starved by the four cookie-policy variants
    assert len(cookie_pages) <= 2                  # sibling penalty caps near-duplicate sections


def test_defaults_are_25_pages_and_depth_3(site):
    import inspect
    from dpdp_mcp import collector, server
    assert (collector.DEFAULT_MAX_PAGES, collector.DEFAULT_MAX_DEPTH) == (25, 3)
    sig = inspect.signature(server.scan_website).parameters
    assert (sig["max_pages"].default, sig["max_depth"].default) == (25, 3)
    ev = run(site)                                   # no limits given: the new defaults apply
    assert ev.crawl_settings["max_pages"] == 25 and ev.crawl_settings["max_depth"] == 3
    assert "/deep3" in paths(ev)                     # depth 3 is now reached by default
    assert "/deep3" not in paths(run(site, max_depth=2))     # and an explicit depth of 2 still stops short of it


def test_hard_cap_still_applies_above_the_default(site):
    ev = run(site, max_pages=500)
    assert ev.crawl_settings["max_pages"] == 30
