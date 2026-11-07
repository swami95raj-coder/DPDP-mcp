"""The four scan agents: order, overlap, and one failing without stopping the rest."""
import asyncio
import threading

import pytest

from dpdp_mcp import agents
from test_report_html import ev


@pytest.fixture
def steps(monkeypatch):
    """Replace each agent's work with a log entry. The reviewers meet at a barrier, which only opens if they overlap."""
    log, meet = [], threading.Barrier(2, timeout=5)

    async def fake_collect(url, **options):
        log.append("crawler")
        return ev()

    def review(name):
        def work(*args):
            meet.wait()
            log.append(name)
        return work

    monkeypatch.setattr(agents, "collect", fake_collect)
    monkeypatch.setattr(agents, "judge_notice", review("notice"))
    monkeypatch.setattr(agents, "judge_rules", review("clauses"))
    monkeypatch.setattr(agents, "blocked_reason", lambda e: None)

    async def no_shots(e):
        log.append("shots")
    monkeypatch.setattr(agents, "evidence_shots", no_shots)
    return log


def scan(format="markdown"):
    return asyncio.run(agents.run_scan("https://example.com", format, "", "auto"))


def test_reviewers_overlap_between_crawler_and_report(steps):
    text = scan()
    assert steps[0] == "crawler" and sorted(steps[1:]) == ["clauses", "notice"]     # a broken barrier would have failed them
    assert "Agent time: crawler" in text and "report writer" in text


def test_passage_screenshots_come_after_the_reviews_and_only_for_the_pdf(steps, monkeypatch):
    async def fake_pdf(report, organisation):
        return {"pdf": "a.pdf", "html": "a.html"}
    monkeypatch.setattr(agents, "write_pdf", fake_pdf)
    assert "screenshots" in scan("pdf")
    assert steps[-1] == "shots"


def test_a_failed_reviewer_leaves_the_other_and_the_report_intact(steps, monkeypatch):
    def boom(*args):
        raise RuntimeError("no")
    done = []
    monkeypatch.setattr(agents, "judge_rules", boom)
    monkeypatch.setattr(agents, "judge_notice", lambda *a: done.append("notice"))
    assert "Agent time" in scan()
    assert done == ["notice"]


def test_a_failed_review_is_recorded_for_the_report():
    def boom(*args):
        raise RuntimeError("no")
    e = ev()
    original = agents.judge_rules
    agents.judge_rules = boom
    try:
        asyncio.run(agents.clause_reviewer(e, "auto"))
    finally:
        agents.judge_rules = original
    assert e.rule_info["used"] is False and "RuntimeError" in e.rule_info["error"]
    assert "clause_reviewer" in e.agent_seconds


def test_a_blocked_site_skips_both_reviewers(steps, monkeypatch):
    monkeypatch.setattr(agents, "blocked_reason", lambda e: "blocked")
    scan()
    assert steps == ["crawler"]


def test_json_output_includes_agent_time(steps):
    assert '"agent_seconds"' in scan("json")
