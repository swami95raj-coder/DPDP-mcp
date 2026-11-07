import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from dpdp_mcp import legal_store as ls
from dpdp_mcp import rule_map as rm
from dpdp_mcp.report import load_catalog

REAL = Path(ls.__file__).resolve().parents[2] / "legal_sources"
needs_store = pytest.mark.skipif(not (REAL / "files" / f"{ls.DEFAULT_RULES_ID}.pdf").exists(), reason="legal store absent")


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
        ids = re.findall(r'<section id="([^"]+)">', kw["messages"][0]["content"])
        return SimpleNamespace(stop_reason="end_turn", stop_details=None,
                               content=[SimpleNamespace(type="text", text=json.dumps({"sections": self.decide(ids)}))],
                               usage=SimpleNamespace(input_tokens=1, output_tokens=1))


def ob(quote, observable="website", checks=(), proposed=""):
    return {"obligation": "o", "quote": quote, "applies_to": "Data Fiduciary", "observable": observable,
            "check_ids": list(checks), "proposed_check": proposed}


@needs_store
def test_the_whole_document_is_covered():
    sections = rm.document_sections()
    assert len(sections) == 30 and "Rule 23" in sections and "Seventh Schedule" in sections
    assert "two crore" in sections["Third Schedule"] and "net worth" in sections["First Schedule"]
    total = sum(len(v) for v in sections.values())
    assert total > 55000                                     # the full English text, not a selection


@needs_store
def test_each_obligation_is_classified_and_quotes_are_verified():
    def decide(ids):
        out = []
        for i in ids:
            if i == "Rule 14":
                obs = [ob("not exceeding ninety days", checks=["CHK-022"]), ob("prominently publish", proposed="New check"),
                       ob("an invented duty that is nowhere in this rule", checks=["CHK-022"]),
                       ob("for the exercise of such rights", checks=["CHK-999"], proposed="Another")]
            elif i == "Rule 7":
                obs = [ob("seventy-two hours", observable="not_website")]
            else:
                obs = []
            out.append({"id": i, "obligations": obs})
        return out
    rep = rm.build_map(client=Fake(decide), write=False)
    assert rep["sections_mapped"] == 30 and rep["sections_missed"] == []
    assert rep["counts"] == {"covered": 1, "gap": 2, "not_website": 1, "unverified": 1}
    assert "CHK-999" not in str([o["check_ids"] for o in rep["obligations"]])      # invented check ids are dropped
    assert "CHK-001" in rep["checks_with_no_rule"]


@needs_store
def test_skipped_sections_are_re_asked_then_reported():
    seen = set()

    def lazy(ids):
        fresh = [i for i in ids if i not in seen][:1]
        seen.update(ids)
        return [{"id": i, "obligations": []} for i in (fresh or ids)]
    assert rm.build_map(client=Fake(lazy), write=False)["sections_mapped"] == 30
    never = rm.build_map(client=Fake(lambda ids: []), write=False)
    assert never["sections_mapped"] == 0 and len(never["sections_missed"]) == 30


@needs_store
def test_map_never_edits_the_catalog_and_says_what_it_is():
    path = Path(ls.__file__).with_name("catalog.yaml")
    before = path.read_bytes()
    rep = rm.build_map(client=Fake(lambda ids: [{"id": i, "obligations": []} for i in ids]), write=False)
    assert path.read_bytes() == before
    text = rm.to_markdown(rep)
    assert "Not legal advice" in text and "G.S.R. 892(E)" in text and rep["source_sha256"].startswith("eabc7d05")


def test_credentials_and_failures_are_reported():
    assert rm.build_map(write=False)["status"] == "unavailable"

    class Boom:
        messages = SimpleNamespace(create=lambda **kw: (_ for _ in ()).throw(RuntimeError("503")))
    assert "503" in rm.build_map(client=Boom(), write=False)["detail"]


@needs_store
def test_reports_name_the_stored_legal_files():
    from dpdp_mcp import report_html as rh
    from dpdp_mcp.collector import Evidence
    from dpdp_mcp.report import build_report
    r = build_report(Evidence(url="https://x.example", final_url="https://x.example/", status=200))
    assert ls.DEFAULT_RULES_ID in rh.render_html(r) and load_catalog()
