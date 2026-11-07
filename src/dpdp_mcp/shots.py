"""After the reviews, photograph the passages behind the findings.

The quotes only exist once the reviewers finish, so this is a short second visit. It goes only to pages the crawl already
assessed, passes the same address guard and clicks nothing. The highlight exists only in the scanner's own browser, and
the report says it was added. A failure here never affects a scan: the report just has fewer pictures.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import datetime as dt
from urllib.parse import urlparse

from .collector import Evidence, _settle
from .net import host_is_public
from .report import load_catalog, rule_clauses, run_checks

MAX_EVIDENCE_SHOTS = 10
TIME_BUDGET_S = 45
PAGE_TIMEOUT_MS = 20000
PAUSE_S = 0.7           # the crawl's delay between pages
VIEWPORT = {"width": 1366, "height": 900}
CROP_MARGIN = 130

# Finds the deepest visible element holding the text, centres it, and marks it only if it is really on screen.
# Wording inside a closed menu counts as visible to the browser, but a picture of it would show nothing.
_JS_MARK = """(needle) => {
  const clean = s => (s || '').replace(/\\s+/g, ' ').trim().toLowerCase();
  const want = clean(needle);
  const seen = el => { const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && el.checkVisibility({opacityProperty: true, visibilityProperty: true}); };
  // Only the smallest element holding the wording counts. Falling back to a visible parent would mark the heading of a
  // collapsed section, and the picture wouldn't show the wording at all.
  const find = el => {
    const holders = [...el.children].filter(child => clean(child.textContent).includes(want));
    if (!holders.length) return seen(el) ? el : null;
    for (const child of holders) { const hit = find(child); if (hit) return hit; }
    return null;
  };
  const hit = document.body && clean(document.body.textContent).includes(want) ? find(document.body) : null;
  if (!hit || hit === document.body) return null;
  hit.scrollIntoView({block: 'center', behavior: 'instant'});
  const r = hit.getBoundingClientRect();
  const x = r.left + Math.min(r.width / 2, 40), y = Math.max(0, Math.min(r.top + r.height / 2, innerHeight - 1));
  const top = document.elementFromPoint(x, y);
  if (!top || !(hit.contains(top) || top.contains(hit)) || top === document.body || top === document.documentElement) return null;
  document.querySelectorAll('[data-dpdp-mark]').forEach(el => { el.style.outline = ''; el.style.background = ''; el.removeAttribute('data-dpdp-mark'); });
  hit.setAttribute('data-dpdp-mark', '1');
  hit.style.outline = '3px solid #d4560e'; hit.style.background = '#fff3b0';
  return {key: clean(hit.textContent).slice(0, 120), top: r.top, height: r.height};
}"""


def _needles(text: str) -> list[str]:
    """Quotes can run across elements, so try the opening words first at length, then shorter."""
    text = " ".join(text.strip(" …").split())
    return [text[:n] for n in (80, 40) if len(text) >= n] or [text]


def evidence_items(ev: Evidence) -> list[dict]:
    """What to photograph, most useful first: {for: [ids], kind, url, text}."""
    findings = {f["id"]: f for f in run_checks(ev, load_catalog())}
    items: list[dict] = []

    def add(owner: str, kind: str, url: str, text: str) -> None:
        for item in items:
            if item["url"] == url and item["text"][:60] == text[:60]:
                item["for"].append(owner)
                return
        items.append({"for": [owner], "kind": kind, "url": url, "text": text})

    minors = findings.get("CHK-033")
    if minors and minors["status"] == "partial" and minors["evidence"] and minors["source_url"]:
        add("CHK-033", "sign", minors["source_url"], minors["evidence"][0].rsplit(" (", 1)[0])
    for row in rule_clauses(ev)["rows"]:
        if row["testable"] and row["outcome"] != "Met" and row["quote"] and row["source_url"]:
            add(row["id"], "quote", row["source_url"], row["quote"])
    if findings.get("CHK-016", {}).get("status") == "fail":
        add("CHK-016", "footer", ev.final_url or ev.url, "")
    for f in findings.values():
        if f["method"] == "policy_text" and f["status"] in ("fail", "partial") and f["evidence"]:
            add(f["id"], "quote", f["source_url"] or ev.privacy_url, f["evidence"][0])
    return items[:MAX_EVIDENCE_SHOTS]


def _known_pages(ev: Evidence) -> set[str]:
    return {*ev.page_texts, ev.final_url, ev.privacy_url, *(d["url"] for d in ev.policy_docs)}


def _clip(mark: dict) -> dict:
    """A close crop, so the passage is readable in the report."""
    top = max(0, mark["top"] - CROP_MARGIN)
    return {"x": 0, "y": top, "width": VIEWPORT["width"], "height": min(VIEWPORT["height"] - top, mark["height"] + 2 * CROP_MARGIN)}


async def _shoot(ev: Evidence, page, item: dict) -> None:
    options = {}
    key = "footer"
    if item["kind"] == "footer":
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await page.wait_for_timeout(300)
    else:
        for needle in _needles(item["text"]):
            mark = await page.evaluate(_JS_MARK, needle)
            if mark:
                break
        else:
            return      # wording not on screen, so no picture: never photograph something else in its place
        key, options = mark["key"], {"clip": _clip(mark)}
    for shot in ev.shots:       # several results can rest on one passage: one picture serves them all
        if shot.get("key") == (page.url, key):
            shot["for"] = [*shot["for"], *item["for"]]
            return
    raw = await page.screenshot(type="jpeg", quality=60, timeout=5000, **options)
    ev.shots.append({"id": f"S{len(ev.shots) + 1}", "kind": item["kind"], "url": page.url, "for": item["for"], "key": (page.url, key),
                     "taken_at": dt.datetime.now().strftime("%d/%m/%Y, %I:%M %p"), "data": base64.b64encode(raw).decode()})


async def _visit_all(ev: Evidence, items: list[dict]) -> None:
    from playwright.async_api import async_playwright
    by_url: dict[str, list[dict]] = {}
    for item in items:
        by_url.setdefault(item["url"], []).append(item)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            ctx = await browser.new_context(locale="en-IN", viewport=VIEWPORT, device_scale_factor=1.5)
            page = await ctx.new_page()
            for url, group in by_url.items():
                with contextlib.suppress(Exception):
                    await page.goto(url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
                    if await asyncio.to_thread(host_is_public, urlparse(page.url).hostname or ""):
                        await _settle(page, 1500)
                        for item in group:
                            with contextlib.suppress(Exception):
                                await _shoot(ev, page, item)
                await asyncio.sleep(PAUSE_S)
        finally:
            await browser.close()


async def evidence_shots(ev: Evidence) -> None:
    """Add passage screenshots to ev.shots. Never raises."""
    with contextlib.suppress(Exception):
        known = _known_pages(ev)
        items = [i for i in evidence_items(ev) if i["url"] in known]
        if items and all(await asyncio.gather(*(asyncio.to_thread(host_is_public, h) for h in {urlparse(i["url"]).hostname or "" for i in items}))):
            await asyncio.wait_for(_visit_all(ev, items), TIME_BUDGET_S)
