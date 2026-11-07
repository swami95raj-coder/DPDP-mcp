import datetime as dt

from dpdp_mcp.report import applies_from, load_catalog
from dpdp_mcp.sources import check_source, load_sources, summarise


def test_commencement_matches_rule_1():
    """Rule 1: 1,2,17-21 on publication; 4 after 1 year; 3,5-16,22,23 after 18 months."""
    cat = load_catalog()
    eff = {p["id"]: p.get("effective_from") for p in cat["provisions"] if p["id"].startswith("R")}
    assert eff["R17-21"] == "2025-11-13"
    assert eff["R4"] == "2026-11-13"
    for rid in ("R3", "R5", "R6", "R7", "R8", "R9", "R10", "R11", "R12", "R13", "R14", "R15", "R16", "R22", "R23"):
        assert eff[rid] == "2027-05-13", rid


def test_every_rule_3_to_16_is_tracked():
    ids = {p["id"] for p in load_catalog()["provisions"]}
    assert {f"R{n}" for n in range(3, 17)} <= ids


def test_applies_from_labels():
    by_id = {p["id"]: p for p in load_catalog()["provisions"]}
    before, after = dt.date(2026, 11, 5), dt.date(2027, 6, 1)
    assert applies_from(["R3", "S5"], by_id, before) == "Rules from 2027-05-13"
    assert applies_from(["R3", "S5"], by_id, after) == "in force"
    assert applies_from(["S5"], by_id, before) == "Act (date unverified)"


def test_sources_have_unique_ids_and_known_kinds():
    srcs = load_sources()["sources"]
    assert len({s["id"] for s in srcs}) == len(srcs)
    assert {s["kind"] for s in srcs} <= {"official", "secondary"}


def test_source_change_detection():
    src = {"id": "x", "kind": "secondary", "url": "http://x", "covers": "t", "sha256": None}
    page = lambda body: (lambda url: (200, f"<html><script>var a=1</script><p>{body}</p></html>".encode(), "text/html"))
    r = check_source(src, page("Rule 3 text"))
    assert r["result"] == "no_baseline"
    src["sha256"] = r["sha256"]
    assert check_source(src, page("Rule 3 text"))["result"] == "unchanged"
    # cosmetic whitespace/markup change is NOT a legal change
    assert check_source(src, lambda u: (200, b"<div>  RULE 3   text </div><style>x{}</style>", "text/html"))["result"] == "unchanged"
    assert check_source(src, page("Rule 3 text, amended"))["result"] == "changed"


def test_all_errors_never_reported_as_no_change():
    def boom(url): raise OSError("network down")
    src = {"id": "x", "kind": "secondary", "url": "http://x", "covers": "t", "sha256": "abc"}
    text = summarise([check_source(src, boom)])
    assert "NOTHING was successfully checked" in text and "No changes" not in text


def test_blocked_source_is_reported_not_evaded():
    src = {"id": "x", "kind": "official", "url": "http://x", "covers": "t", "sha256": None}
    calls = []
    def blocked(url):
        calls.append(url); return 403, b"", ""
    r = check_source(src, blocked)
    assert r["result"] == "blocked" and len(calls) == 1      # one polite attempt, no retries/evasion
    assert "manually" in summarise([r])
