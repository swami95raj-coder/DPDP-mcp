"""The MCP tools, called directly and through a real stdio client."""
import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from dpdp_mcp import legal_store as ls
from dpdp_mcp import agents, server
from test_scan import FIXTURES, _serve

REAL = Path(ls.__file__).resolve().parents[2] / "legal_sources"
needs_store = pytest.mark.skipif(not (REAL / "files" / f"{ls.DEFAULT_RULES_ID}.pdf").exists(), reason="legal store absent")


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://x.example", "http://127.0.0.1:1", "http://10.1.1.1"])
def test_bad_targets_are_refused(url, monkeypatch):
    monkeypatch.delenv("DPDP_ALLOW_PRIVATE", raising=False)
    with pytest.raises(ValueError):
        server._validate_url(url)


def test_unresolvable_host_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("DPDP_ALLOW_PRIVATE", raising=False)
    with pytest.raises(ValueError, match="Cannot resolve"):
        server._validate_url("https://no-such-host.invalid")


def test_scheme_is_added():
    assert server._validate_url("1.1.1.1") == "https://1.1.1.1"


def test_invalid_use_llm_is_rejected():
    with pytest.raises(ValueError, match="use_llm"):
        asyncio.run(server.scan_website("https://x.example", use_llm="maybe"))


def test_catalog_tools_return_valid_json():
    req = json.loads(server.list_requirements())
    assert len(req["provisions"]) == 40 and len(req["checks"]) == 33 and "keywords" not in req["checks"][1]
    gaps = json.loads(server.get_coverage_gaps())
    assert gaps["counts_best_case"]["not_covered"] > 0
    status = json.loads(server.get_catalog_status())
    assert status["legal_review_status"].startswith("UNREVIEWED")


@needs_store
def test_legal_tools():
    assert "Contact information" in server.get_rule_text(9)
    assert json.loads(server.list_legal_sources())["stored"]
    assert json.loads(server.search_legal_text("forty-eight hours"))[0]["page"]
    assert "No matching page" in server.search_legal_text("zzzzqqq")


@pytest.fixture()
def good_site(monkeypatch):
    monkeypatch.setenv("DPDP_ALLOW_PRIVATE", "1")
    srv = _serve(FIXTURES / "good")
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_scan_formats_and_no_llm(good_site):
    md = asyncio.run(server.scan_website(good_site, max_pages=2, use_llm="no"))
    assert md.startswith("# DPDP Readiness Scan") and "keyword matching only" in md
    report = json.loads(asyncio.run(server.scan_website(good_site, format="json", max_pages=2, use_llm="no")))
    assert report["summary"]["checks_run"] == 33


def test_policy_text_and_evidence_tools(good_site):
    assert "Personal data we collect" in asyncio.run(server.get_policy_text(good_site))
    ev = json.loads(asyncio.run(server.collect_evidence(good_site)))
    assert ev["privacy_notice_url"].endswith("/privacy-policy") and ev["forms"]


def test_blocked_site_skips_the_llm(monkeypatch):
    import http.server
    import threading

    monkeypatch.setenv("DPDP_ALLOW_PRIVATE", "1")
    called = []
    monkeypatch.setattr(agents, "judge_notice", lambda *a: called.append(a))

    class Deny(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(403); self.end_headers()

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Deny)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        md = asyncio.run(server.scan_website(f"http://127.0.0.1:{srv.server_port}"))
    finally:
        srv.shutdown()
    assert "Scan inconclusive" in md and called == []


def test_real_mcp_client_lists_tools_and_receives_progress(good_site, tmp_path):
    env = {**os.environ, "DPDP_ALLOW_PRIVATE": "1", "DPDP_ENV_FILE": str(tmp_path / "none.env")}
    updates = []

    async def on_progress(progress, total, message):
        updates.append((progress, message))

    async def main():
        params = StdioServerParameters(command=sys.executable, args=["-m", "dpdp_mcp.server"], env=env)
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            tools = {t.name: t for t in (await s.list_tools()).tools}
            assert len(tools) == 14 and "ctx" not in tools["scan_website"].inputSchema["properties"]
            res = await s.call_tool("scan_website", {"url": good_site, "max_pages": 2, "use_llm": "no"},
                                    progress_callback=on_progress)
            assert not res.isError and "DPDP Readiness Scan" in res.content[0].text
    asyncio.run(main())
    assert updates and updates[0][1] == "start page read"
