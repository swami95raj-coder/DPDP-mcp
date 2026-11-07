from pathlib import Path

import pytest

from dpdp_mcp import judge
from dpdp_mcp import legal_store as ls
from dpdp_mcp.checks import build_registry
from dpdp_mcp.collector import Evidence
from dpdp_mcp.report import build_report, load_catalog, run_checks

REAL = Path(ls.__file__).resolve().parents[2] / "legal_sources"
needs_store = pytest.mark.skipif(not (REAL / "files" / f"{ls.ACT_ID}.pdf").exists(), reason="legal store not present")
NEW_LLM = ["CHK-025", "CHK-026", "CHK-027", "CHK-028", "CHK-029", "CHK-030"]


def ev(**kw):
    base = dict(url="https://x.example", final_url="https://x.example/", status=200)
    return Evidence(**{**base, **kw})


def result(e, cid):
    return next(f for f in run_checks(e) if f["id"] == cid)


def link(text, href="https://x.example/p"):
    return {"text": text, "href": href, "hreflang": ""}


def test_every_check_is_implemented_and_mapped():
    cat = load_catalog()
    build_registry(cat["checks"])                         # raises if a check has no implementation
    ids = {p["id"] for p in cat["provisions"]}
    assert len(cat["checks"]) == 33 and len({c["id"] for c in cat["checks"]}) == 33
    assert all(set(c["provisions"]) <= ids for c in cat["checks"])


@needs_store
def test_new_checks_reach_the_llm_with_their_legal_text():
    system_text, _, _ = judge.build_prompt(ev(privacy_text="Privacy notice text. " * 30), load_catalog())
    assert all(f'id="{c}"' in system_text for c in NEW_LLM)
    assert "understandable independently" in system_text  # Rule 3(a)
    assert "lawful guardian" in system_text               # Rule 11
    assert "readily available means of grievance redressal" in system_text   # s.13(1)


def test_judgement_checks_are_skipped_not_failed_without_the_llm():
    e = ev(privacy_text="We collect your name. " * 30)
    for cid in ("CHK-025", "CHK-026", "CHK-027"):
        assert result(e, cid)["status"] == "skipped"
    missing = [m["id"] for m in build_report(e)["missing"]]
    assert not {"CHK-025", "CHK-026", "CHK-027"} & set(missing)


def test_keyword_fallback_works_for_the_others():
    e = ev(privacy_text="Raise a grievance with our officer. Provide your customer ID. A lawful guardian may consent.")
    for cid in ("CHK-028", "CHK-029", "CHK-030"):
        assert result(e, cid)["status"] == "pass"


def test_no_notice_is_not_evaluated():
    assert result(ev(), "CHK-025")["status"] == "not_evaluated"


@pytest.mark.parametrize("links,status", [
    ([link("Grievance Redressal")], "pass"),
    ([link("Help", "https://x.example/data-subject-rights/")], "pass"),
    ([link("Contact our DPO")], "pass"),
    ([link("Contact us")], "partial"),
    ([link("Products")], "fail"),
])
def test_rights_link_on_homepage(links, status):
    assert result(ev(links=links), "CHK-031")["status"] == status


def test_unencrypted_traffic_and_forms():
    ok = {"url": "https://cdn.x.example/a.js", "host": "cdn.x.example", "type": "script", "page": ""}
    bad = {"url": "http://old.x.example/a.png", "host": "old.x.example", "type": "image", "page": ""}
    form = {"action": "http://x.example/submit", "fields": [], "checkboxes": [], "text": "", "links": [], "page": ""}
    assert result(ev(requests=[ok]), "CHK-032")["status"] == "pass"
    assert result(ev(requests=[ok, bad]), "CHK-032")["status"] == "partial"
    assert result(ev(requests=[ok], forms=[form]), "CHK-032")["status"] == "fail"
    assert result(ev(final_url="http://x.example/", url="http://x.example"), "CHK-032")["status"] == "na"


def test_rules_6_and_11_now_count_as_partly_covered():
    rows = {p["id"]: p for p in build_report(ev(privacy_text="A lawful guardian may consent. " * 20))["coverage"]["provisions"]}
    assert rows["R6"]["level"] == "partial" and rows["R11"]["level"] == "partial"


def test_advisory_check_is_never_a_fail_or_a_gap():
    from dpdp_mcp.report import to_markdown
    v = {"verdict": "not_found", "quote": "", "source": "", "reasoning": "Not mentioned.", "quote_verified": False}
    e = ev(privacy_text="We collect your name. " * 30, llm_verdicts={"CHK-030": v})
    r = build_report(e)
    f = next(x for x in r["findings"] if x["id"] == "CHK-030")
    assert f["status"] == "advisory" and "not a stated requirement" in f["detail"]
    assert "CHK-030" not in [m["id"] for m in r["missing"]]
    assert r["summary"]["status_counts"]["advisory"] == 1
    assert "## Good-practice suggestions" in to_markdown(r)


def test_advisory_keyword_path_and_a_real_pass_stay_correct():
    assert result(ev(privacy_text="We collect your name. " * 30), "CHK-030")["status"] == "advisory"
    assert result(ev(privacy_text="A lawful guardian may consent. " * 20), "CHK-030")["status"] == "pass"


def test_only_chk_030_is_advisory():
    assert [c["id"] for c in load_catalog()["checks"] if c.get("advisory")] == ["CHK-030"]
