import asyncio
import http.server
import threading
from urllib.parse import urlparse

import pytest

from dpdp_mcp.collector import MAX_EXTERNAL_PAGES, collect, host_is_public, is_form_link
from dpdp_mcp.report import build_report, to_markdown


def serve(routes):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = routes.get(self.path.split("?")[0])
            if body is None:
                self.send_response(404); self.end_headers(); return
            ctype = "text/plain" if self.path == "/robots.txt" else "text/html"
            self.send_response(200); self.send_header("Content-Type", ctype); self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


FORM = '<html lang="en"><body><form><input name="email" type="email"></form><a href="/next">Apply now</a></body></html>'


@pytest.fixture()
def sites(monkeypatch):
    """Main site on 127.0.0.1, a second site on the different host name 'localhost'."""
    monkeypatch.setenv("DPDP_ALLOW_PRIVATE", "1")
    other = serve({"/form": FORM, "/next": FORM, "/blocked": FORM, "/plain": FORM,
                   "/robots.txt": "User-agent: *\nDisallow: /blocked\n"})
    o = f"http://localhost:{other.server_port}"
    main = serve({"/": f'''<html lang="en"><body><a href="{o}/form">Apply now</a> <a href="{o}/blocked">Sign up</a>
                  <a href="{o}/plain">Our partner</a> <a href="https://www.facebook.com/x">Register</a></body></html>'''})
    yield f"http://127.0.0.1:{main.server_port}", o
    main.shutdown(); other.shutdown()


def run(url, **kw):
    return asyncio.run(collect(url, delay_s=0.05, **kw))


def paths(ev):
    return {urlparse(p["url"]).path for p in ev.pages}


@pytest.mark.parametrize("url,text,expected", [
    ("https://forms.anything.example/x", "Apply now", True),
    ("https://portal.other.example/", "Open an account", True),
    ("https://shop.example/x", "Sign up", True),
    ("https://partner.example/", "Our partner", False),
    ("https://www.facebook.com/x", "Register", False),
    ("https://www.linkedin.com/company", "Sign up", False),
])
def test_form_links_are_recognised_for_any_site(url, text, expected):
    assert is_form_link(url, text) is expected


def test_offsite_form_page_is_assessed_automatically_and_named(sites):
    ev = run(sites[0])
    assert "/form" in paths(ev) and any(f["page"].endswith("/form") for f in ev.forms)
    assert ev.crawl_settings["external_hosts"] == ["localhost"]
    assert "Outside domains followed:** localhost" in to_markdown(build_report(ev))


def test_only_form_links_leave_the_site(sites):
    ev = run(sites[0])
    assert "/plain" not in paths(ev)                                       # ordinary off-site link
    assert not any("facebook" in p["url"] for p in ev.pages)               # general platform, even with 'Register'


def test_no_onward_crawling_from_another_domain(sites):
    assert "/next" not in paths(run(sites[0]))


def test_each_host_has_its_own_robots_txt(sites):
    ev = run(sites[0])
    assert "/blocked" not in paths(ev)
    assert any(s["url"].endswith("/blocked") and "robots.txt" in s["reason"] for s in ev.crawl_skipped)


def test_can_be_turned_off(sites):
    ev = run(sites[0], follow_external=False)
    assert "/form" not in paths(ev) and ev.crawl_settings["external_hosts"] == []


def test_outside_pages_are_capped(monkeypatch):
    monkeypatch.setenv("DPDP_ALLOW_PRIVATE", "1")
    other = serve({f"/f{i}": FORM for i in range(9)})
    o = f"http://localhost:{other.server_port}"
    links = " ".join(f'<a href="{o}/f{i}">Apply now</a>' for i in range(9))
    main = serve({"/": f'<html lang="en"><body>{links}</body></html>'})
    try:
        ev = run(f"http://127.0.0.1:{main.server_port}")
    finally:
        main.shutdown(); other.shutdown()
    assert sum("outside form link" in p["why"] for p in ev.pages) == MAX_EXTERNAL_PAGES
    assert any("outside-domain page limit" in s["reason"] for s in ev.crawl_skipped)


def test_a_site_cannot_point_the_scanner_at_a_private_address(sites, monkeypatch):
    monkeypatch.delenv("DPDP_ALLOW_PRIVATE")
    ev = run(sites[0])
    assert "/form" not in paths(ev)
    assert any("non-public address" in s["reason"] for s in ev.crawl_skipped)


def test_host_is_public_guard(monkeypatch):
    monkeypatch.delenv("DPDP_ALLOW_PRIVATE", raising=False)
    assert host_is_public("127.0.0.1") is False and host_is_public("169.254.169.254") is False
    assert host_is_public("10.0.0.5") is False and host_is_public("no-such-host.invalid") is False
