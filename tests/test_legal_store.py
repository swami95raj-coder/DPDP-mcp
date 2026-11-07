from pathlib import Path

import pytest

from dpdp_mcp import legal_store as ls

REAL = Path(ls.__file__).resolve().parents[2] / "legal_sources"
needs_real = pytest.mark.skipif(not (REAL / "files" / f"{ls.DEFAULT_RULES_ID}.pdf").exists(),
                                reason="official Gazette PDF not in the store")


@needs_real
def test_official_pdf_is_intact_and_listed():
    d = next(x for x in ls.verify_store() if x["id"] == ls.DEFAULT_RULES_ID)
    assert d["status"] == "ok"
    assert d["sha256"] == "eabc7d05e013144615d78ddc0e8b9c9aac1920e814f4fad38ce6560951f5aa08"


@needs_real
@pytest.mark.parametrize("n,heading", [
    (1, "Short title"), (3, "Notice given by Data Fiduciary"), (4, "Consent Manager"),
    (6, "Reasonable security safeguards"), (7, "Intimation of personal data breach"),
    (8, "Time period for specified purpose"), (9, "Contact information"), (10, "Verifiable consent"),
    (13, "Significant Data Fiduciary"), (14, "Rights of Data Principals"), (15, "outside the territory"),
    (22, "Appeal to Appellate Tribunal"), (23, "Calling for information"),
])
def test_rule_retrieval_returns_the_right_rule(n, heading):
    r = ls.get_rule(n)
    assert r["text"].startswith(f"{n}.") and heading in r["text"][:200]


@needs_real
def test_every_rule_is_retrievable_and_distinct():
    texts = [ls.get_rule(n)["text"] for n in range(1, 24)]
    assert len(set(texts)) == 23 and all(len(t) > 150 for t in texts)


@needs_real
def test_catalog_figures_are_in_the_official_text():
    """The numbers the catalog relies on must be present in the stored Gazette text."""
    assert "seventy-two hours" in ls.get_rule(7)["text"]
    assert "forty-eight hours" in ls.get_rule(8)["text"]
    assert "ninety days" in ls.get_rule(14)["text"]
    assert "Seventh Schedule" in ls.get_rule(8)["text"]
    assert "one year after the date of publication" in ls.get_rule(1)["text"]
    assert "eighteen months" in ls.get_rule(1)["text"]


@needs_real
def test_search_finds_page_and_respects_unknown_terms():
    assert any("forty-eight" in h["snippet"] for h in ls.search("forty-eight hours erasure"))
    assert ls.search("zzzzqqqq nonexistent") == []


@needs_real
def test_tampered_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("DPDP_LEGAL_STORE", str(tmp_path))
    ls.add_document(REAL / "files" / f"{ls.DEFAULT_RULES_ID}.pdf", "copy-of-rules", "t", "i", "http://x", kind="official")
    assert ls.verify_store()[0]["status"] == "ok"
    with open(tmp_path / "files" / "copy-of-rules.pdf", "ab") as f:
        f.write(b"\n%tampered")
    assert ls.verify_store()[0]["status"] == "modified"
    with pytest.raises(ValueError, match="integrity"):
        ls.search("rules", "copy-of-rules")


def test_add_rejects_bad_input(tmp_path, monkeypatch):
    monkeypatch.setenv("DPDP_LEGAL_STORE", str(tmp_path))
    notpdf = tmp_path / "a.txt"; notpdf.write_text("x")
    with pytest.raises(ValueError):
        ls.add_document(notpdf, "ok-id", "t", "i", "u")
    with pytest.raises(ValueError):
        ls.add_document(notpdf.with_suffix(".pdf"), "Bad ID!", "t", "i", "u")


def test_manifest_lists_pending_official_documents():
    m = ls.load_manifest() if (REAL / "manifest.yaml").exists() else {"pending": []}
    ids = {p["id"] for p in m["pending"]}
    if (REAL / "manifest.yaml").exists():
        assert {"dpdp-act-2023", "dpdp-rules-corrigendum-gsr892e", "dpdp-act-commencement-gsr843e"} <= ids
