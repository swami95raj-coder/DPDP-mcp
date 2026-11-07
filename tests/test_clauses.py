import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from dpdp_mcp import clauses as cl
from dpdp_mcp import judge
from dpdp_mcp import legal_store as ls
from dpdp_mcp import report_html as rh
from dpdp_mcp.collector import Evidence
from dpdp_mcp.report import build_report, rule_outcome, to_markdown

REAL = Path(ls.__file__).resolve().parents[2] / "legal_sources"
needs_store = pytest.mark.skipif(not (REAL / "files" / f"{ls.DEFAULT_RULES_ID}.pdf").exists(), reason="legal store absent")
needs_derived = pytest.mark.skipif(not (REAL / "derived" / "rules-2025-clauses.yaml").exists(), reason="clauses not derived")
NOTICE = "Privacy Notice. We collect your name, email address and phone number when you register. " * 6


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch, tmp_path):
    monkeypatch.setenv("DPDP_ENV_FILE", str(tmp_path / "none.env"))
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path / "none"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def make_ev(**kw):
    return Evidence(**{**dict(url="https://x.example", final_url="https://x.example/", status=200, privacy_text=NOTICE,
                              privacy_url="https://x.example/privacy"), **kw})


class Fake:
    def __init__(self, decide):
        self.calls, self.decide = [], decide
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        ids = re.findall(r'<clause id="([^"]+)">', kw["system"][0]["text"])
        return SimpleNamespace(stop_reason="end_turn", stop_details=None,
                               content=[SimpleNamespace(type="text", text=json.dumps({"verdicts": self.decide(ids)}))],
                               usage=SimpleNamespace(input_tokens=1, output_tokens=1))


def v(i, verdict="not_found", quote=""):
    return {"id": i, "verdict": verdict, "quote": quote, "source": "notice" if quote else "", "reasoning": "r"}


# ------------------------------------------------------------------ extraction is exact
@needs_store
def test_every_rule_is_parsed_and_every_clause_is_verbatim():
    clauses = cl.all_clauses()
    assert {c.rule for c in clauses} == set(range(1, 24)) and len({c.id for c in clauses}) == len(clauses)
    rules = ls.rule_texts(ls._pages(ls.DEFAULT_RULES_ID))
    for c in clauses:
        assert c.own_text in cl.clean_rule_text(rules[c.rule]["text"]), c.id
        assert "GAZETTE" not in c.text and "भाग" not in c.text, c.id


@needs_store
@pytest.mark.parametrize("cid,words", [
    ("Rule 3(b)(i)", "an itemised description of such personal data"),
    ("Rule 3(c)(iii)", "make a complaint to the Board"),
    ("Rule 7(2)(b)(vi)", "seventy-two hours"),
    ("Rule 14(3)", "not exceeding ninety days"),
    ("Rule 9", "prominently publish"),
])
def test_known_clauses_carry_the_gazette_wording_and_lead_in(cid, words):
    assert words in next(c.text for c in cl.all_clauses() if c.id == cid)


def test_cross_references_and_page_headers_are_not_clause_markers():
    text = ("5. Heading. — (1) A person shall do this under sub-rule (2) of rule 3; and "
            "30 THE GAZETTE OF INDIA : EXTRAORDINARY [PART II—SEC. 3(i)] continue. (2) Another duty.")
    parsed = cl.parse_rule(5, text)
    assert [c.id for c in parsed] == ["Rule 5(1)", "Rule 5(2)"]
    assert "sub-rule (2) of rule 3" in parsed[0].text and "GAZETTE" not in parsed[0].text


def test_a_rule_with_no_sub_clauses_is_one_clause():
    assert [c.id for c in cl.parse_rule(9, "9. Contact. — Every Data Fiduciary shall publish.")] == ["Rule 9"]


# ------------------------------------------------------------------ stored classification
@needs_derived
def test_stored_clauses_match_the_pdf_exactly():
    data = cl.load_derived()
    assert data["source_sha256"].startswith("eabc7d05")
    fresh = {c.id: c.text for c in cl.all_clauses()}
    assert {c["id"]: c["text"] for c in data["clauses"]} == fresh
    assert "not reviewed by a lawyer" in data["status"]


@needs_derived
def test_a_different_pdf_invalidates_the_clauses(monkeypatch):
    monkeypatch.setattr(cl.ls, "verify_store", lambda: [{"id": ls.DEFAULT_RULES_ID, "status": "ok", "sha256": "different"}])
    assert cl.load_derived() is None
    ev = make_ev()
    judge.judge_rules(ev, client=Fake(lambda ids: []))
    assert ev.rule_info["used"] is False and "don't match" in ev.rule_info["reason"]


# ------------------------------------------------------------------ testing clauses in a scan
@needs_derived
def test_the_reviewer_gets_the_exact_gazette_text():
    fake = Fake(lambda ids: [v(i) for i in ids])
    judge.judge_rules(make_ev(), client=fake)
    system = fake.calls[0]["system"][0]["text"]
    for c in cl.load_derived()["clauses"]:
        assert (f'<clause id="{c["id"]}">{c["text"]}</clause>' in system) is c["testable"]
    assert "exact text of the Gazette" in system


@needs_derived
def test_results_cover_all_clauses_and_a_made_up_quote_is_not_met():
    good = "We collect your name, email address and phone number"

    def decide(ids):
        return [v("Rule 3(b)(i)", "partly_met", good), v("Rule 9", "met", "An invented sentence about our DPO office hours")] + \
               [v(i) for i in ids if i not in ("Rule 3(b)(i)", "Rule 9")]
    ev = make_ev()
    judge.judge_rules(ev, client=Fake(decide))
    rc = build_report(ev)["rule_clauses"]
    rows = {r["id"]: r for r in rc["rows"]}
    assert len(rows) == 106 and rows["Rule 3(b)(i)"]["outcome"] == "Partly met" and rows["Rule 3(b)(i)"]["quote"] == good
    assert rows["Rule 9"]["outcome"] == "Unverified" and rows["Rule 9"]["quote"] == ""
    assert rows["Rule 7(2)(a)"]["outcome"] == "Not testable from a website"
    assert rc["counts"]["Not found"] == 8


@needs_derived
def test_runs_that_disagree_are_uncertain():
    calls = []

    def flip(ids):
        calls.append(1)
        return [v(i, "not_found" if len(calls) == 1 else "cannot_assess") for i in ids]
    ev = make_ev()
    judge.judge_rules(ev, client=Fake(flip))
    assert rule_outcome(ev.rule_results["Rule 9"]) == "Uncertain"


@needs_derived
def test_reports_show_clauses_and_what_was_not_testable():
    ev = make_ev()
    judge.judge_rules(ev, client=Fake(lambda ids: [v(i) for i in ids]))
    report = build_report(ev)
    doc = rh.render_html(report)
    assert "DPDP Rules 2025, clause by clause" in doc and "Not testable from a website (96 clauses)" in doc
    assert "an itemised description of such personal data" in doc
    assert "clause by clause" in to_markdown(report)


@needs_derived
def test_without_the_llm_the_report_says_clauses_were_not_assessed():
    ev = make_ev()
    judge.judge_rules(ev, mode="no")
    assert "Not assessed in this scan" in rh.render_html(build_report(ev))


@needs_derived
def test_llm_failure_is_recorded_not_raised():
    class Boom:
        messages = SimpleNamespace(create=lambda **kw: (_ for _ in ()).throw(RuntimeError("503")))
    ev = make_ev()
    judge.judge_rules(ev, client=Boom())
    assert ev.rule_info["used"] is False and "503" in ev.rule_info["error"]
