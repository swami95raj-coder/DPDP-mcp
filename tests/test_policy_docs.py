import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest

from dpdp_mcp import judge
from dpdp_mcp import legal_store as ls
from dpdp_mcp import report_html as rh
from dpdp_mcp.collector import LANGUAGE_COPY_RE, Evidence, collect
from dpdp_mcp.report import build_report, load_catalog, run_checks, to_markdown
from test_scan import FIXTURES, _serve

REAL = Path(ls.__file__).resolve().parents[2] / "legal_sources"
needs_store = pytest.mark.skipif(not (REAL / "files" / f"{ls.ACT_ID}.pdf").exists(), reason="legal store absent")


@pytest.fixture(scope="module")
def ev():
    srv = _serve(FIXTURES / "policies")
    yield asyncio.run(collect(f"http://127.0.0.1:{srv.server_port}", delay_s=0.02, max_pages=12))
    srv.shutdown()


def titles(e):
    return {d["title"] for d in e.policy_docs}


def test_other_policy_documents_are_read_including_ones_linked_from_the_notice(ev):
    assert titles(ev) == {"Cookie Policy", "Digital Lending Notice"}
    assert all(p["why"] == "policy document" for p in ev.pages if urlparse(p["url"]).path == "/cookie-policy")


def test_translations_public_notices_short_pages_and_duplicates_are_not_counted(ev):
    assert not any("hi" in urlparse(d["url"]).path.split("-")[-1] for d in ev.policy_docs)
    assert "/public-notice" not in {urlparse(p["url"]).path for p in ev.pages if p["why"] == "policy document"}
    assert "Copy" not in titles(ev) and "Short" not in titles(ev)


@pytest.mark.parametrize("path,copy", [("/cookie-policy/cookie-policy-asm/", True), ("/cookie-policy-hi", True), ("/x/ta.html", True),
                                       ("/cookie-policy", False), ("/privacy-policy/lending-notice", False), ("/data-sharing", False)])
def test_language_copies(path, copy):
    assert bool(LANGUAGE_COPY_RE.search(path)) is copy


def test_keyword_fallback_sees_the_other_documents(ev):
    f = next(x for x in run_checks(ev) if x["id"] == "CHK-009")
    assert f["status"] == "pass" and "retain" in " ".join(f["evidence"]).lower()


def test_a_notice_is_needed_before_looking_for_others():
    srv = _serve(FIXTURES / "siblings")
    try:
        e = asyncio.run(collect(f"http://127.0.0.1:{srv.server_port}", delay_s=0.02, max_pages=5))
    finally:
        srv.shutdown()
    assert e.policy_docs == []


@needs_store
def test_documents_reach_the_reviewer_with_scope_rules(ev):
    system_text, user_text, meta = judge.build_prompt(ev, load_catalog())
    assert '<document id="policy1"' in user_text and '<document id="policy2"' in user_text
    assert "ten years" in user_text and "13 months" in user_text
    assert "at most partly_met" in system_text and "GDPR" in system_text
    assert len(meta["doc_urls"]) >= 3


@needs_store
def test_evidence_cites_the_document_it_came_from(ev):
    quote = "We retain cookie data for 13 months"

    class Client:
        def __init__(self):
            self.messages = SimpleNamespace(create=self.create)

        def create(self, **kw):
            body = {"verdicts": [{"id": "CHK-009", "verdict": "partly_met", "quote": quote, "source": "policy1", "reasoning": "cookies only"}]}
            return SimpleNamespace(stop_reason="end_turn", stop_details=None, content=[SimpleNamespace(type="text", text=json.dumps(body))],
                                   usage=SimpleNamespace(input_tokens=1, output_tokens=1))
    judge.judge_notice(ev, load_catalog(), client=Client())
    report = build_report(ev)
    f = next(x for x in report["findings"] if x["id"] == "CHK-009")
    assert f["status"] == "partial" and f["source_url"].endswith("/cookie-policy")
    assert f["source_url"] in rh.render_html(report)
    assert ev.llm_info["documents_read"] >= 3
    ev.llm_verdicts, ev.llm_info = {}, {}


def test_reports_list_the_documents_read(ev):
    report = build_report(ev)
    assert "Other policy documents read" in to_markdown(report)
    doc = rh.render_html(report)
    assert "Policy documents read" in doc and "Digital Lending Notice" in doc


def test_no_other_documents_needs_no_section():
    report = build_report(Evidence(url="https://x.example", final_url="https://x.example/", status=200))
    assert report["scope"]["policy_documents"] == [] and "Other policy documents" not in to_markdown(report)


def test_pages_sharing_a_long_site_header_are_not_mistaken_for_copies():
    """Real sites repeat a big menu on every page, so the opening text of two different documents is identical."""
    from test_hardening import serve
    menu = "<nav>" + " ".join(f"<a href='/x{i}'>Menu item number {i}</a>" for i in range(150)) + "</nav>"
    body = "We describe how personal information is handled here in detail for our customers. " * 6

    def page(title, text):
        return f'<html lang="en"><head><title>{title}</title></head><body>{menu}<h1>{title}</h1><p>{text}{body}</p></body></html>'
    srv, url = serve({"/": f'<html lang="en"><body>{menu}<a href="/privacy-policy">Privacy Policy</a> '
                           '<a href="/lending-notice">Lending notice</a></body></html>',
                      "/privacy-policy": page("Privacy", "Main notice."), "/lending-notice": page("Lending", "Lending terms.")})
    try:
        e = asyncio.run(collect(url, delay_s=0.02, max_pages=4))
    finally:
        srv.shutdown()
    assert titles(e) == {"Lending"}


def test_cookie_policy_is_found_beside_the_notice_even_when_unlinked():
    from test_hardening import serve
    text = "This explains how cookies and personal information are handled for our customers. " * 6
    srv, url = serve({"/": '<html lang="en"><body><a href="/en/privacy-policy">Privacy Policy</a></body></html>',
                      "/en/privacy-policy": f"<html lang='en'><head><title>P</title></head><body>Notice. {text}</body></html>",
                      "/en/cookie-policy": f"<html lang='en'><head><title>Cookies</title></head><body>Cookies. {text}</body></html>"})
    try:
        e = asyncio.run(collect(url, delay_s=0.02, max_pages=5))
    finally:
        srv.shutdown()
    assert titles(e) == {"Cookies"}
