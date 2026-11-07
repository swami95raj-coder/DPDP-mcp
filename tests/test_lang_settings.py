import asyncio

import pytest

from dpdp_mcp.collector import Evidence, collect, lang_options
from dpdp_mcp.report import build_report, run_checks
from test_scan import FIXTURES, _serve


def L(text, hreflang=""):
    return {"text": text, "href": "https://x.example/p", "hreflang": hreflang}


def ev(**kw):
    base = dict(url="https://x.example", final_url="https://x.example/", status=200, html_lang="en")
    return Evidence(**{**base, **kw})


def res(e, cid):
    return next(f for f in run_checks(e) if f["id"] == cid)


def page(url, opts=()):
    return {"url": url, "status": 200, "depth": 0, "title": "", "forms": 0, "why": "", "lang_options": list(opts)}


# ------------------------------------------------------------------ language options (CHK-013)
@pytest.mark.parametrize("links", [
    [L("Bangladesh")], [L("Tamil Nadu")], [L("Hindi news")], [L("Learn Hindi in 10 days")],
    [L("Contact us"), L("Products")], [L("", "fr")], [L("", "en")], [L("x" * 60 + " Hindi")],
])
def test_words_that_merely_contain_a_language_name_are_not_options(links):
    assert lang_options(links) == []


@pytest.mark.parametrize("links,expected", [
    ([L("Hindi")], {"hindi"}), ([L("हिन्दी / Hindi")], {"hindi", "हिन्दी"}), ([L("বাংলা")], {"বাংলা"}),
    ([L("Bangla")], {"bangla"}), ([L("", "ta")], {"ta"}), ([L("", "hi-IN")], {"hi"}), ([L("English | தமிழ்")], {"தமிழ்"}),
])
def test_real_language_options_are_found(links, expected):
    assert set(lang_options(links)) == expected


def test_chk013_notice_page_options_pass():
    e = ev(privacy_url="https://x.example/privacy", pages=[page("https://x.example/"), page("https://x.example/privacy", ["hindi"])])
    assert res(e, "CHK-013")["status"] == "pass"


def test_chk013_options_only_elsewhere_is_partial_and_says_so():
    e = ev(privacy_url="https://x.example/privacy",
           pages=[page("https://x.example/", ["hindi"]), page("https://x.example/privacy")])
    f = res(e, "CHK-013")
    assert f["status"] == "partial" and "none were found on the privacy notice page" in f["detail"]


def test_chk013_english_only_and_unknown():
    e = ev(privacy_url="https://x.example/privacy", pages=[page("https://x.example/"), page("https://x.example/privacy")])
    assert res(e, "CHK-013")["status"] == "partial"
    assert res(ev(html_lang="", pages=[page("https://x.example/")]), "CHK-013")["status"] == "fail"


# ------------------------------------------------------------------ cookie-settings control (CHK-016)
BANNER = [{"text": "We use cookies. manage your cookie settings", "buttons": ["Accept"]}]
TRACKER = [{"url": "https://www.google-analytics.com/g", "host": "www.google-analytics.com", "type": "xhr", "page": ""}]


@pytest.mark.parametrize("kw", [
    dict(links=[L("Cookie settings")]), dict(links=[L("Manage preferences")]), dict(links=[L("Your privacy choices")]),
    dict(controls=["Privacy choices"]), dict(controls=["Manage cookies"]),
])
def test_chk016_real_controls_pass(kw):
    assert res(ev(banners=BANNER, **kw), "CHK-016")["status"] == "pass"


@pytest.mark.parametrize("kw", [
    dict(links=[L("Cookie Policy")]),                                      # describes the policy, doesn't change choices
    dict(links=[L("Accept all")], controls=["Accept all", "Reject all"]),
    dict(links=[L("To manage your cookie settings, please read about how we use cookies and similar technologies in detail.")]),
])
def test_chk016_non_controls_do_not_pass(kw):
    f = res(ev(banners=BANNER, page_text="how to manage your cookie settings", **kw), "CHK-016")
    assert f["status"] == "fail" and "only mentions" in f["detail"]


def test_chk016_text_mention_alone_is_a_fail_and_no_banner_no_tracking_is_na():
    assert res(ev(banners=BANNER, page_text="you can manage your cookie settings anytime"), "CHK-016")["status"] == "fail"
    assert res(ev(requests=TRACKER, page_text="manage your cookie settings"), "CHK-016")["status"] == "fail"
    assert res(ev(), "CHK-016")["status"] == "na"


# ------------------------------------------------------------------ end to end in a real browser
@pytest.fixture(scope="module")
def sites():
    names = ["lang_bad", "settings_button", "good"]
    srvs = {n: _serve(FIXTURES / n) for n in names}
    yield {n: f"http://127.0.0.1:{s.server_port}" for n, s in srvs.items()}
    for s in srvs.values():
        s.shutdown()


def scan(url):
    return build_report(asyncio.run(collect(url, max_pages=3, delay_s=0.05)))


def status(r, cid):
    return next(f for f in r["findings"] if f["id"] == cid)


def test_site_with_only_look_alike_text_no_longer_passes(sites):
    r = scan(sites["lang_bad"])
    assert status(r, "CHK-013")["status"] == "partial"               # English-only; "Bangladesh"/"Tamil Nadu" ignored
    assert "no Eighth Schedule" in status(r, "CHK-013")["detail"]
    f16 = status(r, "CHK-016")
    assert f16["status"] == "fail" and "only mentions" in f16["detail"]


def test_real_footer_button_is_detected_in_a_browser(sites):
    r = scan(sites["settings_button"])
    f = status(r, "CHK-016")
    assert f["status"] == "pass" and "Privacy choices" in f["evidence"][0]


def test_genuine_switcher_on_the_notice_page_passes(sites):
    r = scan(sites["good"])
    assert status(r, "CHK-013")["status"] == "pass" and status(r, "CHK-016")["status"] == "pass"
