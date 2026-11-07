"""Failure handling: a scan must keep what it has, stop when it should, and never score a block page."""
import asyncio
import http.server
import threading
import time

import pytest

from dpdp_mcp import collector
from dpdp_mcp.collector import _clean, collect, looks_blocked
from dpdp_mcp.report import blocked_reason, build_report, to_markdown


def serve(routes):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            r = routes.get(self.path.split("?")[0])
            if r is None:
                self.send_response(404); self.end_headers(); return
            if isinstance(r, tuple):                       # ("redirect", location) or ("slow", seconds)
                if r[0] == "redirect":
                    self.send_response(302); self.send_header("Location", r[1]); self.end_headers(); return
                time.sleep(r[1]); r = "<html lang='en'><body>slow</body></html>"
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
            self.wfile.write(r.encode())

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


def run(url, **kw):
    return asyncio.run(collect(url, delay_s=0.02, **kw))


SITE = {"/": '<html lang="en"><body><a href="/a">A</a> <a href="/b">B</a></body></html>',
        "/a": "<html lang='en'><body>A</body></html>", "/b": "<html lang='en'><body>B</body></html>"}


def test_crash_mid_crawl_keeps_the_evidence_and_says_so(monkeypatch):
    srv, url = serve(SITE)

    async def boom(self):
        raise RuntimeError("browser died")
    monkeypatch.setattr(collector._Crawl, "_crawl_links", boom)
    try:
        ev = run(url)
    finally:
        srv.shutdown()
    r = build_report(ev)
    assert ev.error is None and r["blocked"] is None and len(ev.pages) == 1
    assert "browser died" in ev.crawl_settings["stopped_early"]
    assert "Crawl stopped early" in to_markdown(r)
    assert not all(f["status"] == "not_evaluated" for f in r["findings"])      # evidence was scored, not thrown away


def test_failure_on_the_start_page_is_still_inconclusive():
    ev = run("http://127.0.0.1:9/")                     # nothing listens here
    assert ev.error and blocked_reason(ev)


def test_time_limit_stops_the_crawl_and_keeps_what_it_has():
    srv, url = serve(SITE)
    try:
        ev = run(url, max_seconds=0)
    finally:
        srv.shutdown()
    assert ev.crawl_settings["stopped_early"] == "time limit reached" and len(ev.pages) == 1


def test_a_stuck_page_is_skipped_not_fatal(monkeypatch):
    monkeypatch.setattr(collector, "PAGE_BUDGET_SECONDS", 1)
    srv, url = serve({"/": '<html lang="en"><body><a href="/slow">Slow</a> <a href="/a">A</a></body></html>',
                      "/slow": ("slow", 3), "/a": SITE["/a"]})
    try:
        ev = run(url)
    finally:
        srv.shutdown()
    assert any(s["url"].endswith("/slow") and "Timeout" in s["reason"] for s in ev.crawl_skipped)
    assert any(p["url"].endswith("/a") for p in ev.pages)


@pytest.mark.parametrize("text,blocked", [
    ("Just a moment... Checking your browser before accessing the site.", True),
    ("Access Denied. You don't have permission to access this server.", True),
    ("Verify you are human by completing the action below.", True),
    ("Welcome to our shop.", False),
    ("Our article explains why access denied errors happen. " * 60, False),     # a long real page
    ("", False),
])
def test_block_page_detection(text, blocked):
    assert looks_blocked(text) is blocked


def test_block_page_with_http_200_is_inconclusive_and_not_crawled():
    srv, url = serve({"/": "<html><body>Just a moment... verify you are human <a href='/a'>x</a></body></html>", "/a": SITE["/a"]})
    try:
        ev = run(url)
    finally:
        srv.shutdown()
    r = build_report(ev)
    assert len(ev.pages) == 1                          # no follow-up crawling
    assert "bot-check" in r["blocked"] and {f["status"] for f in r["findings"]} == {"not_evaluated"}


def test_redirect_to_a_private_address_is_refused(monkeypatch):
    monkeypatch.delenv("DPDP_ALLOW_PRIVATE", raising=False)
    target, target_url = serve({"/secret": "<html lang='en'><body>internal</body></html>"})
    srv, url = serve({"/": '<html lang="en"><body><a href="/go">Go</a></body></html>',
                      "/go": ("redirect", target_url.replace("127.0.0.1", "localhost") + "/secret")})
    try:
        ev = run(url)
    finally:
        srv.shutdown(); target.shutdown()
    assert not any("secret" in p["url"] for p in ev.pages) and "internal" not in " ".join(ev.page_texts.values())
    assert any("non-public address" in s["reason"] for s in ev.crawl_skipped)


def test_client_side_routing_to_a_known_page_is_not_counted_twice():
    srv, url = serve({"/": '<html lang="en"><body><a href="/spa">App</a> <a href="/a">A</a></body></html>',
                      "/spa": "<html lang='en'><body><script>history.replaceState({}, '', '/a')</script>x</body></html>",
                      "/a": SITE["/a"]})
    try:
        ev = run(url)
    finally:
        srv.shutdown()
    assert sum(p["url"].endswith("/a") for p in ev.pages) == 1


@pytest.mark.parametrize("name", ["llms.txt", "data.csv", "feed.rss", "font.woff2", "notes.md"])
def test_non_page_files_are_not_crawled(name):
    assert _clean(f"https://x.example/{name}") is None


def test_consent_wording_late_in_a_long_multi_step_form_is_seen():
    long_form = ('<html lang="en"><body><form><input name="full_name"><input name="email_id" type="email"><p>'
                 + "Step one details. " * 60 + "</p><p>I agree to the Privacy Notice.</p></form></body></html>")
    srv, url = serve({"/": long_form})
    try:
        ev = run(url)
    finally:
        srv.shutdown()
    assert next(f for f in build_report(ev)["findings"] if f["id"] == "CHK-018")["status"] == "pass"


def test_progress_is_reported_and_a_broken_callback_cannot_stop_a_scan():
    srv, url = serve(SITE)
    seen = []

    async def cb(done, total, message):
        seen.append((done, message))
        raise RuntimeError("client went away")
    try:
        ev = run(url, on_progress=cb)
    finally:
        srv.shutdown()
    assert len(ev.pages) == 3 and len(seen) == 3 and seen[0] == (1, "start page read")


def test_report_limits_match_what_actually_ran():
    ev = collector.Evidence(url="https://x.example", final_url="https://x.example/", status=200)
    assert any("keywords detect" in x for x in build_report(ev)["scope"]["not_tested"])
    ev.llm_info = {"used": True, "model": "m", "effort": "high", "checks_judged": 1, "checks_requested": 1,
                   "input_tokens": 1, "output_tokens": 1, "cache_creation_input_tokens": 500}
    r = build_report(ev)
    assert not any("keywords detect" in x for x in r["scope"]["not_tested"])
    assert "500 written to cache" in to_markdown(r)
