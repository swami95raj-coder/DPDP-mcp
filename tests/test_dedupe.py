import asyncio
import http.server
import threading

import pytest

from dpdp_mcp.checks import distinct_forms
from dpdp_mcp.collector import Evidence, _clean, collect
from dpdp_mcp.report import run_checks


# ------------------------------------------------------------------ URL normalisation
@pytest.mark.parametrize("raw,expected", [
    ("https://x.example/deposits/?pid=hp_quicklinks_accounts", "https://x.example/deposits/"),
    ("https://x.example/a?utm_source=mail&utm_medium=x", "https://x.example/a"),
    ("https://x.example/a/?", "https://x.example/a/"),
    ("https://x.example/a?id=7&utm_campaign=z", "https://x.example/a?id=7"),     # real parameters are kept
    ("https://x.example/search?q=privacy", "https://x.example/search?q=privacy"),
    ("https://x.example/", "https://x.example"),
    ("https://x.example/a#section", "https://x.example/a"),
])
def test_clean_strips_tracking_and_dangling_question_marks(raw, expected):
    assert _clean(raw) == expected


@pytest.mark.parametrize("raw", ["https://x.example/report.pdf", "mailto:a@b.c", "javascript:void(0)", ""])
def test_clean_still_rejects_assets_and_non_http(raw):
    assert _clean(raw) is None


# ------------------------------------------------------------------ redirects and duplicate pages (real browser)
PAGES = {
    "/": '<html lang="en"><body><a href="/page">Page</a> <a href="/page?pid=hp_a">Page again</a> '
         '<a href="/page/?">Page third</a> <a href="/alias">Alias</a> <a href="/home-alias">Home alias</a> <a href="/other">Other</a> '
         '<a href="/more">More</a></body></html>',
    "/page": "<html lang='en'><body><h1>The page</h1></body></html>",
    "/other": "<html lang='en'><body><h1>Other</h1></body></html>",
    "/more": "<html lang='en'><body><h1>More</h1></body></html>",
}


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0].rstrip("/") or "/"
        if path in ("/alias", "/home-alias"):
            self.send_response(302); self.send_header("Location", "/page" if path == "/alias" else "/"); self.end_headers(); return
        body = PAGES.get(path)
        if body is None:
            self.send_response(404); self.end_headers(); return
        self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def site():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_duplicate_and_redirected_urls_are_assessed_once(site):
    ev = asyncio.run(collect(site, max_pages=10, delay_s=0.05))
    paths = [p["url"].replace(site, "") or "/" for p in ev.pages]
    assert sorted(paths) == ["/", "/more", "/other", "/page"]            # /page once; no repeats
    # /alias redirects to /page (recorded once, via whichever link came first); /home-alias redirects to the
    # already-assessed homepage, which must be skipped with an explanation
    assert any("same page as one already assessed" in s["reason"] and s["url"].endswith("/home-alias") for s in ev.crawl_skipped)


def test_duplicates_no_longer_use_up_the_page_budget(site):
    ev = asyncio.run(collect(site, max_pages=4, delay_s=0.05))           # exactly the 4 distinct pages fit
    assert len(ev.pages) == 4 and len({p["url"] for p in ev.pages}) == 4


# ------------------------------------------------------------------ forms: counted once; OTP steps not asked for a notice
def fld(t, n, ph=""):
    return {"type": t, "name": n, "placeholder": ph}


def form(fields, page, boxes=(), text=""):
    return {"action": "", "fields": fields, "checkboxes": list(boxes), "text": text, "links": [], "page": page}


MAIN = [fld("text", "mobile_number"), fld("text", "full_name"), fld("text", "email_id")]
OTP = [fld("tel", "verifymobile"), fld("tel", "otpmobile"), fld("hidden", "otpvalue"), fld("submit", "go")]
CONSENT = [{"name": "chk", "checked": False, "label": "I consent and agree to the Terms"}]


def chk18(forms):
    return next(f for f in run_checks(Evidence(url="https://x.example", final_url="https://x.example/", status=200,
                                               forms=forms)) if f["id"] == "CHK-018")


def test_the_same_form_fetched_twice_counts_once():
    d = distinct_forms([form(MAIN, "https://x.example/a"), form(MAIN, "https://x.example/a/?")])
    assert len(d) == 1 and len(d[0]["pages"]) == 2


def test_bank_style_case_counts_distinct_forms_and_skips_the_otp_step():
    forms = [form(MAIN, "https://x.example/apply", CONSENT), form(OTP, "https://x.example/apply"),
             form(MAIN, "https://x.example/apply/?", CONSENT), form(OTP, "https://x.example/apply/?")]
    f = chk18(forms)
    assert f["status"] == "pass" and "1 distinct" in f["detail"] and "OTP/verification" in f["detail"]


def test_a_real_collection_form_without_notice_still_fails_once():
    f = chk18([form(MAIN, "https://x.example/c"), form(MAIN, "https://x.example/c/?"), form(OTP, "https://x.example/c")])
    assert f["status"] == "fail" and "1 of 1 distinct" in f["detail"]


def test_only_an_otp_step_is_not_applicable():
    f = chk18([form(OTP, "https://x.example/v")])
    assert f["status"] == "na" and "OTP/verification" in f["detail"]


def test_plain_mobile_form_is_not_mistaken_for_an_otp_step():
    f = chk18([form([fld("tel", "mobile", "Mobile number"), fld("submit", "go")], "https://x.example/cb")])
    assert f["status"] == "fail"                                          # a callback form does collect personal data


# ------------------------------------------------------------------ merged links keep the best priority
RANK_PAGES = {
    "/": '<html lang="en"><body><a href="/zzz">Deposits</a> <a href="/zzz?pid=hp_a">Savings accounts</a> '
         '<a href="/aaa">Plain page</a> <a href="/bbb">Another page</a> <a href="/contact">Contact us</a> '
         '<a href="/form">Apply now</a></body></html>',
}


class RankH(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path != "/" and path not in ("/zzz", "/aaa", "/bbb", "/contact", "/form"):
            self.send_response(404); self.end_headers(); return
        body = RANK_PAGES.get(path) or f"<html lang='en'><body><h1>{path}</h1></body></html>"
        self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def rank_site():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), RankH)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def crawled(url, n):
    ev = asyncio.run(collect(url, max_pages=n, delay_s=0.05))
    return [p["url"].replace(url, "") for p in ev.pages if p["why"].startswith("linked")]


def test_apply_links_are_crawled_first(rank_site):
    assert crawled(rank_site, 2) == ["/form"]                # homepage + the single best page


def test_a_page_keeps_the_priority_of_its_best_link(rank_site):
    # /zzz is first linked as 'Deposits' (priority 0), then as 'Savings accounts' (priority 4). It must rank above
    # the plain pages even though they sort earlier, and tie with 'Contact us' (also 4), which sorts before it.
    assert crawled(rank_site, 4) == ["/form", "/contact", "/zzz"]


# ------------------------------------------------------------------ a privacy link elsewhere on the page counts
def test_privacy_link_elsewhere_on_the_page_counts_and_is_disclosed():
    url = "https://x.example/c"
    ev = Evidence(url="https://x.example", final_url="https://x.example/", status=200, forms=[form(MAIN, url)],
                  pages=[{"url": url, "status": 200, "depth": 1, "title": "", "forms": 1, "why": "", "notice_link": True}])
    f = next(x for x in run_checks(ev) if x["id"] == "CHK-018")
    assert f["status"] == "pass" and f["confidence"] == "low"
    assert "rely only on a privacy link elsewhere" in f["detail"]


def test_a_page_without_any_privacy_link_still_fails():
    url = "https://x.example/c"
    ev = Evidence(url="https://x.example", final_url="https://x.example/", status=200, forms=[form(MAIN, url)],
                  pages=[{"url": url, "status": 200, "depth": 1, "title": "", "forms": 1, "why": "", "notice_link": False}])
    assert next(x for x in run_checks(ev) if x["id"] == "CHK-018")["status"] == "fail"


def test_notice_link_detection():
    from dpdp_mcp.collector import has_notice_link
    assert has_notice_link([{"text": "Privacy Policy", "href": "https://x.example/p"}])
    assert has_notice_link([{"text": "Legal", "href": "https://x.example/privacy-notice/"}])
    assert not has_notice_link([{"text": "Contact", "href": "https://x.example/contact"}])
