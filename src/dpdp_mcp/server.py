"""MCP server: DPDP (India) website readiness scanner."""
from __future__ import annotations

import asyncio
import json
from urllib.parse import urlparse

from mcp.server.fastmcp import Context, FastMCP

from .audit import audit_catalog as run_audit
from .audit import summarise as summarise_audit
from .collector import DEFAULT_MAX_DEPTH, DEFAULT_MAX_PAGES, collect
from .agents import run_scan
from .legal_review import review as run_legal_review
from .legal_review import summarise as summarise_legal_review
from .legal_store import get_rule, load_manifest, search, verify_store
from .mirror import check_mirror as run_mirror_check
from .mirror import summarise as summarise_mirror
from .net import non_public_address
from .rule_map import build_map
from .rule_map import summarise as summarise_rule_map
from .report import coverage, load_catalog
from .sources import check_all, summarise

mcp = FastMCP(
    "dpdp-compliance",
    instructions=(
        "Scans a public website against India's DPDP Act 2023 / Rules 2025 and reports (a) what is "
        "missing and (b) which obligations a website scan cannot cover. Results are a readiness "
        "assessment, not legal advice or a certification. Always relay the 'not covered' section."
    ),
)


def _validate_url(url: str) -> str:
    """Refuse non-http(s) and private/loopback targets (SSRF guard) unless explicitly allowed."""
    if "://" not in url:
        url = "https://" + url
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("Only http(s) URLs are supported.")
    try:
        address = non_public_address(p.hostname)
    except OSError as e:
        raise ValueError(f"Cannot resolve host {p.hostname!r}: {e}") from e
    if address:
        raise ValueError(f"{p.hostname} resolves to a non-public address ({address}); refusing to scan. "
                         "Set DPDP_ALLOW_PRIVATE=1 for local testing.")
    return url


@mcp.tool()
async def scan_website(url: str, format: str = "markdown", max_pages: int = DEFAULT_MAX_PAGES,
                       max_depth: int = DEFAULT_MAX_DEPTH, respect_robots: bool = True, test_consent: bool = False,
                       use_llm: str = "auto", follow_external: bool = True, organisation: str = "",
                       ctx: Context | None = None) -> str:
    """Scan a website for DPDP readiness, crawling a bounded set of same-site pages.

    Returns findings, a prioritised 'What is missing' list, and a coverage section listing the
    DPDP provisions this scan could NOT cover (with the evidence the client should supply).
    The crawl favours pages likely to hold notices, consent controls and data-collection forms
    (contact, sign-up, grievance, privacy). Nothing is clicked or submitted.

    Args:
        url: Site to scan, e.g. https://example.com
        format: 'markdown' (human report), 'json' (structured) or 'pdf' (styled client report, saved to the
            reports folder along with an HTML copy; returns the file paths).
        max_pages: Pages to assess including the homepage (1-30, default 25). A full scan can take a few minutes.
        max_depth: Link depth from the homepage (default 3).
        respect_robots: Honour robots.txt (default true). Only disable for sites you own or are authorised to test.
        test_consent: Opt-in. Click the cookie banner's REJECT button in a fresh browser session, then check
            whether trackers/cookies stop and whether the choice is remembered after a reload. Never clicks
            'accept'. Use only on sites you are authorised to test, since it changes consent state on the site.
        use_llm: 'auto' (default) judges the privacy notice with Claude against the official rule text when an
            API credential is set in the environment, else falls back to keyword matching; 'yes' always tries
            (reporting why if it fails); 'no' never calls an LLM. The notice text is sent to the Anthropic API.
        follow_external: Also assess pages on other domains when the site's own 'Apply now', 'Sign up' or 'Register'
            style links lead there (up to 5 pages, no onward crawling). The report names each domain, so you can
            confirm it belongs to the same organisation. Set false to stay strictly on the site.
        organisation: Name shown on the PDF report. Defaults to the website's domain.
    """
    if use_llm not in ("auto", "yes", "no"):
        raise ValueError("use_llm must be 'auto', 'yes' or 'no'")
    url = _validate_url(url)

    async def progress(done: int, total: int, message: str) -> None:
        if ctx:      # also tells clients the call is alive during a long scan
            await ctx.report_progress(done, total, message)

    return await run_scan(url, format, organisation, use_llm, on_progress=progress, max_pages=max_pages, max_depth=max_depth,
                          respect_robots=respect_robots, test_consent=test_consent, follow_external=follow_external)


@mcp.tool()
def list_requirements() -> str:
    """List every DPDP provision tracked and every automated check, with how each is assessed."""
    cat = load_catalog()
    return json.dumps({"meta": cat["meta"], "provisions": cat["provisions"],
                       "checks": [{k: v for k, v in c.items() if k != "keywords"} for c in cat["checks"]]},
                      indent=2, ensure_ascii=False)


@mcp.tool()
def get_coverage_gaps() -> str:
    """List the provisions a website scan can never fully verify, and the evidence to request from a client.

    Use this before an engagement to scope the manual part of the review.
    """
    cat = load_catalog()
    cov = coverage([{**c, "status": "pass"} for c in cat["checks"]], cat)  # best case: every check runs
    gaps = [p for p in cov["provisions"] if p["level"] in ("not_covered", "partial")]
    return json.dumps({"counts_best_case": cov["counts"], "gaps": gaps}, indent=2, ensure_ascii=False)


@mcp.tool()
async def get_policy_text(url: str) -> str:
    """Fetch the site's privacy notice text so you can judge its adequacy yourself.

    Keyword checks only detect that relevant wording exists; use this to review quality.
    """
    ev = await collect(_validate_url(url), max_pages=7, max_depth=0)   # depth 0: find the notice, crawl nothing else
    if not ev.privacy_text:
        return f"No privacy notice found for {url}." + (f" Error: {ev.error}" if ev.error else "")
    return f"Source: {ev.privacy_url}\n\n{ev.privacy_text[:60000]}"


@mcp.tool()
async def collect_evidence(url: str) -> str:
    """Return the raw evidence gathered (trackers, cookies, banner, forms) without scoring it."""
    ev = await collect(_validate_url(url), max_pages=10, max_depth=2)   # a quick look, not the full crawl
    hosts = sorted({r["host"] for r in ev.requests if r["host"]})
    return json.dumps({
        "final_url": ev.final_url, "status": ev.status, "error": ev.error,
        "cookies_before_interaction": ev.cookies_pre_consent,
        "third_party_hosts_contacted": hosts,
        "consent_banners": ev.banners,
        "forms": [{"fields": f["fields"], "checkboxes": f["checkboxes"]} for f in ev.forms],
        "privacy_notice_url": ev.privacy_url, "pages_visited": ev.pages_visited,
    }, indent=2, ensure_ascii=False)


@mcp.tool()
def get_catalog_status() -> str:
    """Report which version of the law the catalog reflects, when it was verified, how, and what is unverified."""
    meta = load_catalog()["meta"]
    snap = meta["law_snapshot"]
    return json.dumps({
        "catalog_version": meta["catalog_version"], "legal_review_status": meta["legal_review_status"],
        "act": meta["act"], "rules": meta["rules"], "rules_notification": snap["rules_notification"],
        "commencement": snap["commencement"], "act_commencement": snap["act_commencement"],
        "verified_on": snap["verified_on"], "verified_against": snap["verified_against"],
        "verification_gaps": snap["verification_gaps"],
    }, indent=2, ensure_ascii=False)


@mcp.tool()
async def check_for_updates() -> str:
    """Re-fetch the legal sources behind the catalog and report which changed.

    A 'changed' source means a person must re-read it and review the catalog; nothing is auto-updated.
    Official hosts that refuse automated access are reported as 'blocked' (check them manually).
    """
    return summarise(await asyncio.to_thread(check_all))


@mcp.tool()
async def audit_catalog() -> str:
    """Have Claude audit the requirements catalog against the official legal text in the store.

    Reports wrong figures, omitted obligations and overstated claims, each backed by a verbatim quote that is
    checked in code. Proposes corrections only - a person approves them. Run this after the legal store
    is updated (e.g. after adding a corrigendum). Needs an API credential in the environment.
    """
    return summarise_audit(await asyncio.to_thread(run_audit))


@mcp.tool()
async def review_legal_assumptions() -> str:
    """Have an AI reviewer challenge every check and built-in legal assumption against the stored legal text.

    Classifies each as stated, reasonable inference, debatable or unsupported, and writes a memo of questions for
    a human lawyer. It is not legal advice, edits nothing, and cannot mark the catalog as reviewed.
    Needs an API credential; makes several Claude calls.
    """
    return summarise_legal_review(await asyncio.to_thread(run_legal_review))


@mcp.tool()
async def map_rules_to_checks() -> str:
    """Trace the whole stored DPDP Rules document to the checks: every obligation, with a verified quote, is
    marked covered, a gap, or not visible on a website. Proposes only; it never edits the catalog. Makes several Claude calls.
    """
    return summarise_rule_map(await asyncio.to_thread(build_map))


@mcp.tool()
async def check_mirror() -> str:
    """Fetch dpdpa.com's Rules PDF (a private mirror) and compare it rule-by-rule with the stored Gazette copy.

    Flags any rule whose text differs. The mirror is only a convenience and never replaces the official text.
    """
    return summarise_mirror(await asyncio.to_thread(run_mirror_check))


@mcp.tool()
def list_legal_sources() -> str:
    """List the official legal documents held in the local store (with integrity status) and those still pending."""
    return json.dumps({"stored": verify_store(), "pending": load_manifest()["pending"]},
                      indent=2, ensure_ascii=False)


@mcp.tool()
def search_legal_text(query: str, source_id: str = "", max_results: int = 8) -> str:
    """Search the stored official documents. All words in `query` must appear on the same page.

    Returns page numbers and snippets. Use get_rule_text to read a whole rule.
    """
    hits = search(query, source_id or None, max(1, min(max_results, 20)))
    return json.dumps(hits, indent=2, ensure_ascii=False) if hits else "No matching page found in the stored documents."


@mcp.tool()
def get_rule_text(rule: int, source_id: str = "dpdp-rules-2025-gsr846e") -> str:
    """Return the official text of one DPDP Rule (1-23) from the stored Gazette copy, with its page range.

    Refuses if the stored file has been modified since it was added (hash mismatch).
    """
    r = get_rule(rule, source_id)
    return f"{r['doc_id']} - Rule {r['rule']} (pages {r['pages'][0]}-{r['pages'][1]})\n\n{r['text']}"


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
