from pathlib import Path

import pytest

from dpdp_mcp import legal_store as ls
from dpdp_mcp import mirror

REAL = Path(ls.__file__).resolve().parents[2] / "legal_sources"
needs_real = pytest.mark.skipif(not (REAL / "files" / f"{ls.DEFAULT_RULES_ID}.pdf").exists(),
                                reason="official Gazette PDF not in the store")


@needs_real
def test_identical_pages_report_identical():
    pages = ls._pages(ls.DEFAULT_RULES_ID)
    assert all(r["result"] == "identical" for r in mirror.compare_rules(pages, pages))


@needs_real
def test_layout_only_differences_are_ignored():
    pages = ls._pages(ls.DEFAULT_RULES_ID)
    reflowed = [p.replace("\n", "  ").replace(" - ", "-").upper() for p in pages]
    assert all(r["result"] == "identical" for r in mirror.compare_rules(reflowed, pages))


@needs_real
def test_a_changed_figure_is_caught_in_exactly_that_rule():
    pages = ls._pages(ls.DEFAULT_RULES_ID)
    assert any("ninety days" in p for p in pages)
    tampered = [p.replace("ninety days", "thirty days") for p in pages]
    rows = {r["rule"]: r for r in mirror.compare_rules(tampered, pages)}
    assert rows[14]["result"] == "differs" and "ninety" in rows[14]["detail"]
    assert [n for n, r in rows.items() if r["result"] == "differs"] == [14]


@needs_real
def test_check_mirror_end_to_end_with_injected_fetcher():
    data = (REAL / "files" / f"{ls.DEFAULT_RULES_ID}.pdf").read_bytes()
    res = mirror.check_mirror(lambda url: (data, {"status": 200, "content_type": "application/pdf",
                                                  "last_modified": "", "final_url": url}))
    assert res["status"] == "identical" and len(res["rules"]) == 23
    assert "never replaces the official" in mirror.summarise(res)


@needs_real
def test_unreachable_mirror_is_reported_not_treated_as_a_match():
    def boom(url):
        raise OSError("network down")
    res = mirror.check_mirror(boom)
    assert res["status"] == "unreachable"
    assert "unreachable" in mirror.summarise(res)


def test_fetch_rejects_non_pdf_and_oversize(monkeypatch):
    import io
    class R(io.BytesIO):
        status = 200
        headers = {"Content-Type": "text/html"}
        def geturl(self): return "http://x"
        def __enter__(self): return self
        def __exit__(self, *a): pass
    monkeypatch.setattr(mirror.urllib.request, "urlopen", lambda *a, **k: R(b"<html>nope</html>"))
    with pytest.raises(ValueError, match="did not return a PDF"):
        mirror.fetch_pdf("http://x")
    monkeypatch.setattr(mirror.urllib.request, "urlopen", lambda *a, **k: R(b"%PDF-" + b"0" * (mirror.MAX_PDF_BYTES + 10)))
    with pytest.raises(ValueError, match="larger than"):
        mirror.fetch_pdf("http://x")


@needs_real
def test_secondary_act_is_labelled_secondary_and_ranked_below_official():
    if not (REAL / "files" / "dpdp-act-2023-dpdpa-com.pdf").exists():
        pytest.skip("Act copy not stored")
    kinds = {d["id"]: d["kind"] for d in ls.verify_store()}
    assert kinds["dpdp-act-2023-dpdpa-com"] == "secondary" and kinds[ls.DEFAULT_RULES_ID] == "official"
    hits = ls.search("data fiduciary")
    assert hits and all("kind" in h for h in hits)
    assert hits[0]["kind"] == "official"             # official sources outrank secondary ones
