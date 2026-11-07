import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from dpdp_mcp import legal_review as lr
from dpdp_mcp import legal_store as ls
from dpdp_mcp.report import load_catalog

REAL = Path(ls.__file__).resolve().parents[2] / "legal_sources"
needs_store = pytest.mark.skipif(not (REAL / "files" / f"{ls.ACT_ID}.pdf").exists(), reason="legal store absent")
QUOTE = "free, specific, informed, unconditional and unambiguous"


@pytest.fixture(autouse=True)
def _no_real_credentials(monkeypatch, tmp_path):
    monkeypatch.setenv("DPDP_ENV_FILE", str(tmp_path / "none.env"))
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path / "none"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


class Fake:
    def __init__(self, decide):
        self.calls, self.decide = [], decide
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        ids = re.findall(r'<item id="([^"]+)"', kw["messages"][0]["content"])
        return SimpleNamespace(stop_reason="end_turn", stop_details=None,
                               content=[SimpleNamespace(type="text", text=json.dumps({"items": self.decide(ids)}))],
                               usage=SimpleNamespace(input_tokens=10, output_tokens=5))


def row(i, cls="reasonable_inference", quote=QUOTE, **kw):
    return {"id": i, "classification": cls, "reasoning": "r", "quote": quote, "severity_appropriate": True,
            "suggested_change": "", "question_for_counsel": "", **kw}


def test_assumptions_are_well_formed_and_reference_real_checks():
    ids = {c["id"] for c in load_catalog()["checks"]}
    items = lr.load_assumptions()
    assert len({a["id"] for a in items}) == len(items) >= 10
    for a in items:
        assert set(a["affects"]) <= ids and all(re.fullmatch(r"(rule|act):\d+", r) for r in a["legal_basis"])


@needs_store
def test_every_check_and_assumption_is_reviewed_with_legal_text():
    items = lr.gather(load_catalog())
    assert len(items) == 33 + len(lr.load_assumptions())
    assert all(i["refs"] for i in items), [i["id"] for i in items if not i["refs"]]
    system_text, user_text, texts = lr._prompt(items[:3])
    assert "sceptical" in system_text and 'kind="official"' in system_text and texts
    assert "CHK-001" in user_text


@needs_store
def test_support_without_a_real_quote_is_never_accepted():
    def decide(ids):
        out = []
        for i in ids:
            if i == "A03":
                out.append(row(i, "stated", "consent must always be affirmative and written in blue ink"))
            elif i == "A02":
                out.append(row(i, "debatable", "", question_for_counsel="Does s.7 cover analytics?"))
            elif i == "CHK-030":
                out.append(row(i, "unsupported", "", suggested_change="Keep advisory", severity_appropriate=False))
            else:
                out.append(row(i, "stated", ""))           # no quote at all
        return out
    rep = lr.review(client=Fake(decide), write=False)
    by = {r["id"]: r for r in rep["results"]}
    assert by["A03"]["status"] == "unverified" and by["A03"]["quote"] == ""
    assert by["CHK-001"]["status"] == "unverified"
    assert by["A02"]["status"] == "debatable" and by["CHK-030"]["status"] == "unsupported"
    assert rep["counts"]["stated"] == 0


@needs_store
def test_a_genuine_quote_is_accepted():
    rep = lr.review(client=Fake(lambda ids: [row(i) for i in ids]), write=False)
    a03 = next(r for r in rep["results"] if r["id"] == "A03")
    assert a03["status"] == "reasonable_inference" and a03["quote_verified"]


@needs_store
def test_skipped_items_are_re_asked_then_reported():
    seen = set()

    def lazy(ids):
        first = [i for i in ids if i not in seen][:2]
        seen.update(ids)
        return [row(i) for i in (first or ids)]
    rep = lr.review(client=Fake(lazy), write=False)
    assert rep["counts"]["not_reviewed"] == 0
    never = lr.review(client=Fake(lambda ids: []), write=False)
    assert never["counts"]["not_reviewed"] == len(never["results"]) > 0


@needs_store
def test_memo_is_clearly_not_legal_advice_and_leads_with_problems():
    def decide(ids):
        return [row(i, "debatable", "", question_for_counsel="Q?") if i == "A02" else row(i) for i in ids]
    text = lr.memo(lr.review(client=Fake(decide), write=False))
    assert "Not legal advice and not a legal review" in text and "G.S.R. 892(E)" in text
    assert text.index("Debatable") < text.index("Supported by the text")
    assert "**Question for counsel:** Q?" in text


@needs_store
def test_review_never_touches_the_catalog_and_status_stays_unreviewed(monkeypatch, tmp_path):
    path = Path(ls.__file__).with_name("catalog.yaml")
    before = path.read_bytes()
    rep = lr.review(client=Fake(lambda ids: [row(i) for i in ids]), write=False)
    assert path.read_bytes() == before and rep["status"] == "ok"
    assert load_catalog()["meta"]["legal_review_status"].startswith("UNREVIEWED")


def test_missing_credentials_and_api_failure_are_reported_not_raised():
    assert lr.review(write=False)["status"] == "unavailable"

    class Boom:
        messages = SimpleNamespace(create=lambda **kw: (_ for _ in ()).throw(RuntimeError("503")))
    assert "503" in lr.review(client=Boom(), write=False)["detail"]


@needs_store
def test_files_keep_the_full_catalog_version(monkeypatch):
    """A version like 0.3.1 has dots, so Path.with_suffix would silently truncate the file name."""
    written = {}
    monkeypatch.setattr(Path, "write_text", lambda self, text, encoding=None: written.setdefault(self.name, text))
    monkeypatch.setattr(Path, "mkdir", lambda self, **kw: None)
    rep = lr.review(client=Fake(lambda ids: [row(i) for i in ids]), write=True)
    stem = f"legal-review-{rep['reviewed_on']}-v{load_catalog()['meta']['catalog_version']}"
    assert set(written) == {f"{stem}.json", f"{stem}.md"} and rep["written_to"].endswith(f"{stem}.md")
