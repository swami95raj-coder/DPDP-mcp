import asyncio

import pytest

from dpdp_mcp.collector import collect
from dpdp_mcp.report import build_report
from test_scan import FIXTURES, _serve


def scan(url, **kw):
    return build_report(asyncio.run(collect(url, max_pages=1, delay_s=0.05, **kw)))


def status(report, cid):
    return next(f for f in report["findings"] if f["id"] == cid)


@pytest.fixture(scope="module")
def sites():
    names = ["consent_bad", "consent_good", "bad", "crawl"]
    srvs = {n: _serve(FIXTURES / n) for n in names}
    yield {n: f"http://127.0.0.1:{s.server_port}" for n, s in srvs.items()}
    for s in srvs.values():
        s.shutdown()


def test_consent_test_is_opt_in_and_skipped_by_default(sites):
    r = scan(sites["consent_bad"])
    assert status(r, "CHK-023")["status"] == "skipped"
    assert status(r, "CHK-024")["status"] == "skipped"
    assert all(m["id"] not in ("CHK-023", "CHK-024") for m in r["missing"])   # a skipped test is not a site gap
    assert r["summary"]["status_counts"]["skipped"] == 2


def test_tracking_after_reject_is_detected(sites):
    r = scan(sites["consent_bad"], test_consent=True)
    f23, f24 = status(r, "CHK-023"), status(r, "CHK-024")
    assert f23["status"] == "fail" and any("Google Analytics" in e for e in f23["evidence"])
    assert any("_ga" in e for e in f23["evidence"])                            # tracking cookie survives rejection
    assert f24["status"] == "fail"                                             # banner nags again after reload


def test_honoured_reject_passes_and_only_reject_is_clicked(sites):
    ev = asyncio.run(collect(sites["consent_good"], max_pages=1, delay_s=0.05, test_consent=True))
    assert ev.consent_test["clicked"] == "Reject all"                          # never 'Accept'
    r = build_report(ev)
    assert status(r, "CHK-023")["status"] == "pass"
    assert status(r, "CHK-024")["status"] == "pass"


def test_banner_without_reject_cannot_be_tested(sites):
    r = scan(sites["bad"], test_consent=True)                                  # accept-only banner
    assert status(r, "CHK-023")["status"] == "not_evaluated"
    assert "reject" in status(r, "CHK-023")["detail"].lower()


def test_no_banner_is_not_applicable(sites):
    r = scan(sites["crawl"], test_consent=True)
    assert status(r, "CHK-023")["status"] == "na"


def test_implied_consent_banner_is_a_fail_not_unclassified():
    srv = _serve(FIXTURES / "consent_implied")
    try:
        r = scan(f"http://127.0.0.1:{srv.server_port}", test_consent=True)
    finally:
        srv.shutdown()
    f = status(r, "CHK-015")
    assert f["status"] == "fail" and "implied consent" in f["detail"]
    assert status(r, "CHK-023")["status"] == "not_evaluated"      # nothing to click, so rejecting can't be tested
