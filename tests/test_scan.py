import asyncio
import functools
import http.server
import threading
from pathlib import Path

import pytest

from dpdp_mcp.collector import collect
from dpdp_mcp.report import build_report, load_catalog, to_markdown

FIXTURES = Path(__file__).parent / "fixtures"


class Handler(http.server.SimpleHTTPRequestHandler):
    def translate_path(self, path):
        p = Path(super().translate_path(path))
        if not p.exists() and p.with_suffix(".html").exists():
            return str(p.with_suffix(".html"))
        return str(p)

    def log_message(self, *a):
        pass


def _serve(directory: Path):
    h = functools.partial(Handler, directory=str(directory))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture(scope="module")
def sites():
    bad, good = _serve(FIXTURES / "bad"), _serve(FIXTURES / "good")
    yield f"http://127.0.0.1:{bad.server_port}", f"http://127.0.0.1:{good.server_port}"
    bad.shutdown(); good.shutdown()


def _status(report, cid):
    return next(f["status"] for f in report["findings"] if f["id"] == cid)


def test_blocked_site_is_inconclusive():
    class Deny(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(403); self.end_headers(); self.wfile.write(b"Access Denied")
        def log_message(self, *a): pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Deny)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        report = build_report(asyncio.run(collect(f"http://127.0.0.1:{srv.server_port}")))
    finally:
        srv.shutdown()
    assert "403" in report["blocked"]
    assert {f["status"] for f in report["findings"]} == {"not_evaluated"}   # no false pass/fail
    assert "Scan inconclusive" in to_markdown(report)


def test_ssrf_guard(monkeypatch):
    from dpdp_mcp.server import _validate_url
    monkeypatch.delenv("DPDP_ALLOW_PRIVATE", raising=False)
    for bad in ("http://127.0.0.1:8000", "http://localhost", "http://169.254.169.254/latest/meta-data",
                "http://10.0.0.5", "file:///etc/passwd", "ftp://example.com"):
        with pytest.raises(ValueError):
            _validate_url(bad)
    monkeypatch.setenv("DPDP_ALLOW_PRIVATE", "1")
    assert _validate_url("http://127.0.0.1:8000") == "http://127.0.0.1:8000"


def test_gap_kinds_split(sites):
    report = build_report(asyncio.run(collect(sites[0])))
    kinds = {p["id"]: p["gap_kind"] for p in report["coverage"]["provisions"] if p["level"] == "not_covered"}
    assert kinds["S8-6"] == "structural"       # breach response: never visible on a website
    assert kinds["S11"] == "this_scan"         # checkable, but no notice to read
    md = to_markdown(report)
    assert "Cannot be verified from a public website" in md and "not evaluated in this scan" in md


def test_catalog_consistent():
    cat = load_catalog()
    prov_ids = {p["id"] for p in cat["provisions"]}
    assert len(prov_ids) == len(cat["provisions"]), "duplicate provision ids"
    for c in cat["checks"]:
        assert set(c["provisions"]) <= prov_ids, f"{c['id']} references unknown provision"


def test_bad_site(sites):
    report = build_report(asyncio.run(collect(sites[0])))
    assert _status(report, "CHK-001") == "fail"        # no privacy notice
    assert _status(report, "CHK-014") == "fail"        # GA + cookies before consent
    assert _status(report, "CHK-015") == "fail"        # accept-only banner
    assert _status(report, "CHK-017") == "fail"        # pre-ticked marketing box
    assert _status(report, "CHK-018") == "fail"        # form without notice
    assert _status(report, "CHK-002") == "not_evaluated"
    assert report["summary"]["provision_coverage"]["not_covered"] > 10
    assert any(m["id"] == "CHK-001" for m in report["missing"])


def test_good_site(sites):
    report = build_report(asyncio.run(collect(sites[1])))
    for cid in ("CHK-001", "CHK-002", "CHK-003", "CHK-004", "CHK-005", "CHK-006",
                "CHK-007", "CHK-008", "CHK-009", "CHK-010", "CHK-011", "CHK-012",
                "CHK-013", "CHK-014", "CHK-015", "CHK-016", "CHK-017", "CHK-018", "CHK-022"):
        assert _status(report, cid) == "pass", cid
    md = to_markdown(report)
    assert "Rules NOT covered by this scan" in md
    assert "Act s.8(6)" in md                          # breach intimation can never be covered
