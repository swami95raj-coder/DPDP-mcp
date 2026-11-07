"""A scan is four agents, each with one job.

    Crawler  ->  Notice reviewer + Clause reviewer (at the same time)  ->  Report writer

The reviewers need everything the Crawler found, and the Report writer needs both reviews, so only the reviewers can
overlap. They only read the evidence, and each writes its own fields. One reviewer failing never stops the other:
checks fall back to keywords, and the report says what happened.
"""
from __future__ import annotations

import asyncio
import json
import time

from .collector import Evidence, collect
from .judge import judge_notice, judge_rules
from .report import blocked_reason, build_report, load_catalog, to_markdown
from .report_html import write_pdf
from .shots import evidence_shots


def _record(ev: Evidence, agent: str, started: float) -> None:
    ev.agent_seconds[agent] = round(time.monotonic() - started, 1)


async def crawler(url: str, **options) -> Evidence:
    started = time.monotonic()
    ev = await collect(url, **options)
    _record(ev, "crawler", started)
    return ev


async def notice_reviewer(ev: Evidence, mode: str) -> None:
    started = time.monotonic()
    try:
        await asyncio.to_thread(judge_notice, ev, load_catalog(), None, mode)
    except Exception as e:
        ev.llm_verdicts = {}
        ev.llm_info = {"used": False, "error": f"{type(e).__name__}: {str(e)[:300]}", "reason": "LLM judging failed; keyword matching used"}
    _record(ev, "notice_reviewer", started)


async def clause_reviewer(ev: Evidence, mode: str) -> None:
    started = time.monotonic()
    try:
        await asyncio.to_thread(judge_rules, ev, None, mode)
    except Exception as e:
        ev.rule_results = {}
        ev.rule_info = {"used": False, "error": f"{type(e).__name__}: {str(e)[:300]}", "reason": "clause review failed"}
    _record(ev, "clause_reviewer", started)


def timing_line(ev: Evidence) -> str:
    return "Agent time: " + " · ".join(f"{k.replace('_', ' ')} {v}s" for k, v in ev.agent_seconds.items())


async def report_writer(ev: Evidence, format: str, organisation: str) -> str:
    started = time.monotonic()
    if format == "pdf" and not blocked_reason(ev):      # only the PDF shows pictures
        await evidence_shots(ev)        # the quotes exist only now, so the passages are photographed here
        _record(ev, "screenshots", started)
        started = time.monotonic()
    report = build_report(ev)
    if format == "pdf":
        paths = await write_pdf(report, organisation)
        text = f"PDF report: {paths['pdf']}\nHTML copy: {paths['html']}"
    elif format == "markdown":
        text = to_markdown(report)
    else:
        text = ""
    _record(ev, "report_writer", started)
    if format == "json":
        slim = {**report, "logo": {k: v for k, v in report["logo"].items() if k != "data"}, "screenshots": [{k: v for k, v in s.items() if k != "data"} for s in report["screenshots"]],
                "agent_seconds": ev.agent_seconds}
        return json.dumps(slim, indent=2, ensure_ascii=False)
    return f"{text}\n\n{timing_line(ev)}"


async def run_scan(url: str, format: str, organisation: str, use_llm: str, on_progress=None, **crawl_options) -> str:
    ev = await crawler(url, on_progress=on_progress, **crawl_options)
    if not blocked_reason(ev):
        if on_progress:
            await on_progress(len(ev.pages), len(ev.pages), "reviewing the notice and the Rules clauses")
        await asyncio.gather(notice_reviewer(ev, use_llm), clause_reviewer(ev, use_llm))
    return await report_writer(ev, format, organisation)
