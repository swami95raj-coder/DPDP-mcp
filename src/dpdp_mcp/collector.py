"""Collects observable evidence from a website using a headless browser (Playwright).

Crawls a bounded number of same-site pages, prioritising those likely to hold consent
mechanisms, forms or notices. It only *looks*: nothing is clicked, no form is submitted,
nothing behind a login is visited. It honours robots.txt by default and waits between pages.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import datetime as dt
import re
import time
import urllib.request
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urldefrag, urlencode, urljoin, urlparse, urlunparse
from urllib.robotparser import RobotFileParser

from playwright.async_api import async_playwright

from .net import host_is_public, ssl_context

USER_AGENT = "dpdp-mcp-crawler/0.3 (DPDP readiness scan; honours robots.txt)"
MAX_PAGES_HARD_CAP = 30
DEFAULT_MAX_PAGES = 25
DEFAULT_MAX_DEPTH = 3
DEFAULT_MAX_SECONDS = 420    # whole-crawl budget; evidence gathered so far is kept when it runs out
PAGE_BUDGET_SECONDS = 60     # one page, so a stuck page can't hang the scan
MAX_FORM_SHOTS = 8           # distinct forms photographed per scan
MAX_POLICY_DOCS = 5          # other policy documents read alongside the main notice
MAX_POLICY_ATTEMPTS = 8
MAX_EXTERNAL_PAGES = 5      # off-site form pages per scan; they share the max_pages budget

# Policy documents besides the main notice: cookie policies, product or regional notices, and so on
POLICY_DOC_RE = re.compile(r"privacy|cookie|data[- ]protection|personal[- ]data|dpdp|gdpr|data[- ]policy|lending[- ]notice|-notice", re.I)
NOT_A_POLICY_RE = re.compile(r"public[- ]notice|notice[- ]board|auction|tender|agm|shareholder|dividend|settings|preferences", re.I)
# A translated copy of a document the reviewer already has, e.g. cookie-policy-hi or /cookie-policy/cookie-policy-asm/
LANGUAGE_COPY_RE = re.compile(r"[-_/](asm?|bn|brx|doi|gu|hi|kn|ks|kok|mai|ml|mni|mr|ne|or|pa|sa|sat|sd|ta|te|ur)(\.html?)?/?$", re.I)

# A link that invites the visitor to hand over personal data. Followed even when it leaves the site, because
# many organisations host application and sign-up forms on another domain. Works for any website.
FORM_LINK_RE = re.compile(
    r"apply[- ]now|apply[- ]online|open an? account|create an? account|sign[- ]?up|register|enquire now|"
    r"request a callback|book a demo|get a quote", re.I)
# General-purpose platforms: a link to these isn't the organisation's own form
NOT_OWN_FORM = ("facebook.com", "instagram.com", "twitter.com", "x.com", "linkedin.com", "youtube.com", "whatsapp.com",
                "google.com", "apple.com", "microsoft.com", "t.me", "telegram.org", "pinterest.com", "tiktok.com")

PRIVACY_LINK_RE = re.compile(
    r"privacy|data[- ]protection|personal[- ]data|dpdp|data[- ]policy", re.I
)
PRIVACY_FALLBACK_PATHS = [
    "/privacy-policy", "/privacy", "/privacy-notice", "/legal/privacy",
    "/privacy-policy.html", "/privacy.html", "/policies/privacy-policy",
]
CONSENT_CONTAINER_RE = (
    "cookie|consent|gdpr|cmp|onetrust|cookiebot|osano|trustarc|didomi|usercentrics|privacy-banner"
)
ACCEPT_RE = re.compile(r"\b(accept|agree|allow( all)?|got it|ok(ay)?|i understand)\b", re.I)
REJECT_RE = re.compile(r"\b(reject|decline|deny|refuse|necessary only|essential only|only necessary|no thanks)\b", re.I)
MANAGE_RE = re.compile(r"\b(manage|preferences|settings|customi[sz]e|options|choices)\b", re.I)
SETTINGS_LINK_RE = re.compile(
    r"cookie (settings|preferences)|manage (cookies|consent|preferences)|privacy choices|consent (settings|preferences)|do not sell|your privacy choices", re.I
)

# Names of the Eighth Schedule languages, in English and native script (non-exhaustive
# on purpose: a language switcher usually shows the native name).
INDIAN_LANGS = [
    "hindi", "हिन्दी", "हिंदी", "tamil", "தமிழ்", "telugu", "తెలుగు", "kannada", "ಕನ್ನಡ",
    "malayalam", "മലയാളം", "bengali", "bangla", "বাংলা", "marathi", "मराठी", "gujarati",
    "ગુજરાતી", "punjabi", "ਪੰਜਾਬੀ", "odia", "oriya", "ଓଡ଼ିଆ", "urdu", "اردو", "assamese", "অসমীয়া",
    "konkani", "nepali", "नेपाली", "sanskrit", "संस्कृत", "maithili", "sindhi", "kashmiri",
    "dogri", "bodo", "santali", "manipuri",
]

# Eighth Schedule language codes, as used in hreflang attributes
LANG_CODES = {"as", "bn", "brx", "doi", "gu", "hi", "kn", "ks", "kok", "mai", "ml", "mni", "mr", "ne", "or",
              "pa", "sa", "sat", "sd", "ta", "te", "ur"}
_LANG_NAMES = {n.lower() for n in INDIAN_LANGS}
_LANG_SPLIT = re.compile(r"[/|·•,\-–—]")


def lang_options(links: list[dict]) -> list[str]:
    """Languages a page really offers: a link whose WHOLE text is a language name (optionally 'हिन्दी / Hindi'),
    or an hreflang alternate in an Eighth Schedule language. Words inside running text (e.g. 'Bangladesh',
    'Tamil Nadu', 'Hindi news') are deliberately not matched."""
    found: set[str] = set()
    for l in links:
        code = (l.get("hreflang") or "").split("-")[0].lower()
        if code in LANG_CODES:
            found.add(code)
        text = (l.get("text") or "").strip().lower()
        if not text or len(text) > 40:
            continue
        for part in _LANG_SPLIT.split(text):
            if part.strip(" .:()[]\n\t") in _LANG_NAMES:
                found.add(part.strip(" .:()[]\n\t"))
    return sorted(found)


# --- crawl link selection -------------------------------------------------------------
SKIP_EXT = re.compile(
    r"\.(pdf|jpe?g|png|gif|svg|webp|ico|zip|rar|gz|mp[34]|avi|mov|css|js|xml|json|txt|csv|md|rss|ics|woff2?|ttf|docx?|xlsx?|pptx?|apk|exe|dmg)(\?|$)", re.I
)
PRIORITY = [  # (pattern, weight): pages likely to hold notices, consent controls or data-collection forms
    (re.compile(r"\bminors?\b|junior|kids", re.I), 7),    # settles whether under-18s are served, and there are few such pages
    (re.compile(r"apply[- ]now|apply[- ]online|open an? account|enquire now|request a callback", re.I), 6),
    (re.compile(r"privacy|data[- ]protection|dpdp|grievance|cookie", re.I), 5),
    (re.compile(r"contact|support|help|enquir|inquiry|feedback|callback", re.I), 4),
    (re.compile(r"sign[- ]?up|register|subscribe|newsletter|apply|login|sign[- ]?in|account|join|get[- ]started|book|demo|quote|open[- ]account", re.I), 4),
    (re.compile(r"terms|legal|disclaimer|policy|consent|minor|junior|kids|child", re.I), 3),
    (re.compile(r"career|jobs|checkout|cart|pay|loan|card", re.I), 2),
]

_JS_LINKS = """() => [...document.querySelectorAll('a[href]')].map(a => ({
  text: (a.innerText || a.getAttribute('aria-label') || '').trim().slice(0, 120),
  href: a.href,
  hreflang: a.getAttribute('hreflang') || ''
})).concat([...document.querySelectorAll('link[rel~=alternate][hreflang]')].map(l => ({
  text: '', href: l.href, hreflang: l.getAttribute('hreflang') || ''
})))"""

# The site's own logo: a visible, logo-sized image at the top of the page, best guess marked for a screenshot
_JS_LOGO = """() => {
  const hint = /logo|brand/i;
  const text = el => [el.id, el.getAttribute('class'), el.getAttribute('alt'), el.getAttribute('aria-label'), el.getAttribute('src'), el.getAttribute('title')].join(' ');
  const score = el => {
    const r = el.getBoundingClientRect();
    if (r.width < 24 || r.height < 12 || r.width > 420 || r.height > 140 || r.top < 0 || r.top > 220 || r.width / r.height > 12) return -1;
    if (!el.checkVisibility({opacityProperty: true, visibilityProperty: true})) return -1;
    const link = el.closest('a[href]');
    const home = link && (link.pathname === '/' || /^\\/?([a-z]{2}\\/)?(home|index)?(\\.html?)?$/i.test(link.pathname.replace(/^\\//, ''))) && link.host === location.host;
    let parentHint = false;
    for (let p = el.parentElement, i = 0; p && i < 3; p = p.parentElement, i++) { if (hint.test(text(p))) parentHint = true; }
    const value = (hint.test(text(el)) ? 4 : 0) + (parentHint ? 3 : 0) + (home ? 4 : 0) + (el.closest('header, nav, [role=banner]') ? 1 : 0);
    return value >= 3 ? value - r.left / 2000 : -1;
  };
  let best = null, top = -1;
  for (const el of document.querySelectorAll('img, svg')) { const s = score(el); if (s > top) { top = s; best = el; } }
  if (best) best.setAttribute('data-dpdp-logo', '1');
  return !!best;
}"""
_JS_ICON = """() => { const pick = q => { const l = document.querySelector(q); return l ? l.href : ''; };
  return pick('link[rel="apple-touch-icon"]') || pick('link[rel="icon"][type="image/png"]') || pick('link[rel~="icon"]'); }"""
LOGO_TYPES = {"image/png", "image/jpeg", "image/webp", "image/svg+xml", "image/x-icon", "image/vnd.microsoft.icon"}
MAX_LOGO_BYTES = 200_000

# Visible buttons (not links): lets us find a persistent "Cookie settings" button, not just anchors
_JS_CONTROLS = """() => {
  const visible = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  return [...new Set([...document.querySelectorAll('button, [role=button], summary, input[type=button], input[type=submit]')]
    .filter(visible)
    .map(b => (b.innerText || b.value || b.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ').slice(0, 80))
    .filter(Boolean))];
}"""

_JS_FORMS = """() => [...document.querySelectorAll('form')].map(f => {
  const inputs = [...f.querySelectorAll('input, textarea, select')];
  const labelFor = el => {
    const id = el.id && document.querySelector('label[for="' + el.id + '"]');
    const wrap = el.closest('label');
    return ((id && id.innerText) || (wrap && wrap.innerText) || el.getAttribute('aria-label') || '').trim().slice(0, 200);
  };
  return {
    action: f.getAttribute('action') || '',
    fields: inputs.map(i => ({type: (i.type || i.tagName).toLowerCase(), name: i.name || i.id || '', placeholder: i.placeholder || ''})),
    checkboxes: inputs.filter(i => i.type === 'checkbox').map(i => ({name: i.name || i.id || '', checked: i.checked, label: labelFor(i)})),
    text: (f.innerText || '').slice(0, 4000),
    links: [...f.querySelectorAll('a[href]')].map(a => ({text: (a.innerText||'').trim().slice(0,80), href: a.href}))
  };
})"""

_JS_BANNERS = """(containerRe) => {
  const re = new RegExp(containerRe, 'i');
  const visible = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const cands = [...document.querySelectorAll('[role=dialog], [aria-modal=true], div, section, aside, form')]
    .filter(el => visible(el) && (re.test(el.id || '') || re.test(typeof el.className === 'string' ? el.className : '') || el.matches('[role=dialog],[aria-modal=true]')))
    .filter(el => /cookie|consent|privacy|tracking/i.test(el.innerText || ''))
    .filter(el => (el.innerText || '').length < 3000);
  // Prefer innermost matches
  const inner = cands.filter(c => !cands.some(o => o !== c && c.contains(o)));
  return inner.slice(0, 3).map(el => ({
    text: (el.innerText || '').trim().slice(0, 500),
    buttons: [...el.querySelectorAll('button, a, [role=button], input[type=button], input[type=submit]')]
      .filter(visible).map(b => ((b.innerText || b.value || b.getAttribute('aria-label') || '').trim()).slice(0, 60)).filter(Boolean)
  }));
}"""


@dataclass
class Evidence:
    url: str
    final_url: str = ""
    status: int | None = None
    error: str | None = None
    html_lang: str = ""
    response_headers: dict[str, str] = field(default_factory=dict)
    requests: list[dict] = field(default_factory=list)       # {url, host, type, page}
    cookies_pre_consent: list[dict] = field(default_factory=list)
    links: list[dict] = field(default_factory=list)          # homepage links
    forms: list[dict] = field(default_factory=list)          # forms from ALL crawled pages (each has "page")
    banners: list[dict] = field(default_factory=list)        # homepage banner(s)
    page_text: str = ""
    privacy_url: str | None = None
    privacy_text: str = ""
    privacy_discovery: str = ""      # "footer-link" | "fallback-path" | ""
    policy_docs: list[dict] = field(default_factory=list)    # other policy documents: {url, title, text}
    indian_languages_seen: list[str] = field(default_factory=list)   # homepage language options (names / codes)
    controls: list[str] = field(default_factory=list)                # homepage button labels outside the banner
    pages_visited: list[str] = field(default_factory=list)
    page_texts: dict[str, str] = field(default_factory=dict)  # url -> visible text (capped), all crawled pages
    pages: list[dict] = field(default_factory=list)          # {url, status, depth, title, forms, why}
    crawl_skipped: list[dict] = field(default_factory=list)  # {url, reason}
    crawl_settings: dict = field(default_factory=dict)
    consent_test: dict = field(default_factory=dict)         # filled only when test_consent=True
    shots: list[dict] = field(default_factory=list)          # screenshots: {id, kind, url, taken_at, data (base64 JPEG)}
    logo: dict = field(default_factory=dict)                 # the site's logo for the report cover: {type, data (base64), source}
    llm_verdicts: dict = field(default_factory=dict)         # check id -> verified LLM verdict (see judge.py)
    llm_info: dict = field(default_factory=dict)             # model, tokens, or why the LLM was not used
    rule_results: dict = field(default_factory=dict)         # clause id -> verified verdict (judge_rules)
    rule_info: dict = field(default_factory=dict)            # how the clause review went
    agent_seconds: dict = field(default_factory=dict)        # how long each scan agent took

    @property
    def notice_bundle(self) -> str:
        """The main notice plus every other policy document read."""
        return "\n\n".join([self.privacy_text] + [d["text"] for d in self.policy_docs])

    @property
    def is_https(self) -> bool:
        return urlparse(self.final_url or self.url).scheme == "https"


_BLOCK_PAGE_RE = re.compile(
    r"access denied|just a moment|verify (that )?you are (a )?human|are you a robot|attention required|"
    r"checking your browser|request (was )?blocked|enable javascript and cookies to continue|complete the captcha", re.I)


def looks_blocked(text: str) -> bool:
    """A short bot-check or access-denied page served with HTTP 200, which must not be scored as the real site."""
    return 0 < len(text.strip()) < 2000 and bool(_BLOCK_PAGE_RE.search(text))


def _normalise(url: str) -> str:
    return url if re.match(r"^https?://", url, re.I) else "https://" + url


def _site_key(host: str) -> str:
    h = (host or "").lower()
    return h[4:] if h.startswith("www.") else h


def _same_site(url: str, base_key: str) -> bool:
    k = _site_key(urlparse(url).hostname or "")
    return bool(k) and (k == base_key or k.endswith("." + base_key))


def has_notice_link(links: list[dict]) -> bool:
    """True if the page links a privacy notice anywhere (footer included)."""
    return any(PRIVACY_LINK_RE.search(l["text"]) or PRIVACY_LINK_RE.search(urlparse(l["href"]).path) for l in links)


def is_form_link(url: str, text: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    if any(host == d or host.endswith("." + d) for d in NOT_OWN_FORM):
        return False
    return bool(FORM_LINK_RE.search(text or ""))


def _key(url: str) -> str:
    """Identity of a page for de-duplication: ignores a trailing slash and host case ('/page' == '/page/')."""
    pu = urlparse(url)
    return urlunparse(pu._replace(netloc=pu.netloc.lower(), path=pu.path.rstrip("/") or "/"))


_TRACKING_PARAM = re.compile(r"^(utm_.*|pid|cid|gclid|fbclid|msclkid|icid|mc_cid|mc_eid|campaign|cmpid|cmp)$", re.I)


def _clean(href: str) -> str | None:
    if not href or not re.match(r"^https?://", href, re.I):
        return None
    pu = urlparse(urldefrag(href)[0])
    # Drop marketing/tracking parameters and a dangling '?', so '/deposits/?pid=hp_x' and '/deposits/' are one page
    keep = [(k, v) for k, v in parse_qsl(pu.query, keep_blank_values=True) if not _TRACKING_PARAM.match(k)]
    pu = pu._replace(query=urlencode(keep))
    u = urlunparse(pu)
    if SKIP_EXT.search(pu.path + ("?" + pu.query if pu.query else "")):
        return None
    if len(pu.query) > 80:        # session-heavy URLs: not worth crawling
        return None
    return u.rstrip("/") if pu.path in ("", "/") and not pu.query else u


SIBLING_PENALTY = 3


def _segment(url: str) -> str:
    parts = [p for p in urlparse(url).path.split("/") if p]
    return parts[0].lower() if parts else ""


def _score(url: str, text: str) -> int:
    hay = urlparse(url).path + " " + text
    return max([w for rx, w in PRIORITY if rx.search(hay)], default=0)


def _load_robots_sync(origin: str) -> tuple[RobotFileParser | None, str]:
    """Return (parser, note). parser=None means 'no usable robots.txt' (crawl allowed)."""
    url = origin + "/robots.txt"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=10, context=ssl_context()) as r:
            body = r.read(500_000).decode("utf-8", "replace")
        rp = RobotFileParser()
        rp.parse(body.splitlines())
        return rp, "robots.txt honoured"
    except Exception as e:
        return None, f"robots.txt unavailable ({type(e).__name__}); crawl allowed by default"


async def _settle(page, ms: int) -> None:
    """Wait for the network to go quiet, but carry on if the site never does (many keep polling)."""
    with contextlib.suppress(Exception):
        await page.wait_for_load_state("networkidle", timeout=ms)


async def _consent_test(browser, url: str, timeout_ms: int, wait_ms: int) -> dict:
    """Opt-in. In a FRESH browser context, click the banner's *reject* control and observe what follows.

    Only 'reject' is clicked (never 'accept') so the client's analytics aren't inflated. Records
    the requests and cookies after the click, then reloads to see whether the choice was remembered.
    """
    out: dict = {"ran": True, "status": "", "clicked": "", "post_requests": [], "post_cookies": [],
                 "banner_after_reload": None, "post_reload_requests": []}
    ctx = await browser.new_context(locale="en-IN", viewport={"width": 1366, "height": 900})
    try:
        page = await ctx.new_page()
        reqs: list[dict] = []
        page.on("request", lambda r: reqs.append(
            {"url": r.url[:300], "host": urlparse(r.url).hostname or "", "type": r.resource_type}))
        await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        await _settle(page, wait_ms)
        await page.wait_for_timeout(1500)
        if not await page.evaluate(_JS_BANNERS, CONSENT_CONTAINER_RE):
            out["status"] = "no_banner"
            return out
        candidates = page.locator("button, a, [role=button]").filter(has_text=REJECT_RE)
        target = None
        for i in range(min(await candidates.count(), 6)):
            if await candidates.nth(i).is_visible():
                target = candidates.nth(i)
                break
        if target is None:
            out["status"] = "no_reject_button"
            return out
        out["clicked"] = ((await target.inner_text()) or "").strip()[:60]
        mark = len(reqs)
        await target.click(timeout=5000)
        await page.wait_for_timeout(3500)
        out["post_requests"] = reqs[mark:]
        out["post_cookies"] = [{"name": c["name"], "domain": c["domain"]} for c in await ctx.cookies()]
        mark2 = len(reqs)
        await page.reload(wait_until="domcontentloaded", timeout=timeout_ms)
        await _settle(page, 2500)
        await page.wait_for_timeout(1500)
        out["post_reload_requests"] = reqs[mark2:]
        out["banner_after_reload"] = bool(await page.evaluate(_JS_BANNERS, CONSENT_CONTAINER_RE))
        out["status"] = "tested"
    except Exception as e:
        out["status"], out["error"] = "error", f"{type(e).__name__}: {e}"
    finally:
        await ctx.close()
    return out


async def _snapshot(page) -> dict:
    return {
        "links": await page.evaluate(_JS_LINKS),
        "forms": await page.evaluate(_JS_FORMS),
        "title": (await page.title())[:120],
    }


class _Crawl:
    """One scan: load the start page, read the notice, then crawl the best remaining pages.

    Only a failure on the start page is fatal. After that, evidence already gathered is always kept: an error or
    the time limit stops the crawl and is reported, instead of discarding the pages already assessed.
    """

    def __init__(self, ev: Evidence, browser, *, wait_ms: int, timeout_ms: int, max_pages: int, max_depth: int,
                 respect_robots: bool, delay_s: float, test_consent: bool, follow_external: bool, max_seconds: float,
                 on_progress: Callable[[int, int, str], Awaitable[None]] | None) -> None:
        self.ev, self.browser = ev, browser
        self.wait_ms, self.timeout_ms = wait_ms, timeout_ms
        self.max_pages, self.max_depth = max_pages, max_depth
        self.respect_robots, self.delay = respect_robots, delay_s
        self.test_consent, self.follow_external = test_consent, follow_external
        self.on_progress = on_progress
        self.deadline = time.monotonic() + max_seconds
        self.current = ev.url                  # page that requests are attributed to
        self.start_host = urlparse(ev.url).hostname or ""
        self.public_hosts: dict[str, bool] = {self.start_host: True}   # the start URL was validated by the caller
        self.robots: dict[str, RobotFileParser | None] = {}
        self.seen: set[str] = set()            # identities of pages visited or decided on
        self.assessed: set[str] = set()        # FINAL page identities, catching redirects and client-side routing
        self.frontier: dict[str, tuple[int, int, str]] = {}   # url -> (depth, score, anchor text)
        self.frontier_keys: dict[str, str] = {}               # page identity -> the url queued for it
        self.external_keys: set[str] = set()
        self.external_done = 0
        self.seg_count: Counter = Counter()
        self.shot_forms: set[tuple] = set()    # form signatures already photographed

    # ------------------------------------------------------------------ flow
    async def run(self) -> None:
        self.ctx = await self.browser.new_context(locale="en-IN", viewport={"width": 1366, "height": 900})
        self.page = await self.ctx.new_page()
        self.page.on("request", self._on_request)
        try:
            await self._open_start_page()
        except Exception as e:  # network error, DNS, timeout
            self.ev.error = f"{type(e).__name__}: {e}"
            return
        if (self.ev.status and self.ev.status >= 400) or looks_blocked(self.ev.page_text):
            return                             # blocked: don't hammer the site; reported as inconclusive
        try:
            await self._load_main_robots()
            notice_links = await self._read_notice()
            if self.ev.privacy_text:
                await self._read_policy_docs(self.ev.links + notice_links)
            self._enqueue(self.ev.links, 1)
            self._enqueue(notice_links, 2)
            await self._crawl_links()
            if self.test_consent:
                self.ev.consent_test = await _consent_test(self.browser, self.home_url, self.timeout_ms, self.wait_ms)
        except Exception as e:
            self.ev.crawl_settings["stopped_early"] = f"{type(e).__name__}: {str(e)[:200]}"

    def _on_request(self, req) -> None:
        self.ev.requests.append({"url": req.url[:300], "host": urlparse(req.url).hostname or "",
                                 "type": req.resource_type, "page": self.current})

    async def _progress(self, message: str) -> None:
        if self.on_progress:
            with contextlib.suppress(Exception):
                await self.on_progress(len(self.ev.pages), self.max_pages, message)

    def _skip(self, url: str, reason: str) -> None:
        self.ev.crawl_skipped.append({"url": url, "reason": reason})

    def _out_of_time(self) -> bool:
        return time.monotonic() >= self.deadline

    async def _is_public(self, host: str) -> bool:
        if host not in self.public_hosts:
            self.public_hosts[host] = await asyncio.to_thread(host_is_public, host)
        return self.public_hosts[host]

    # ------------------------------------------------------------------ start page (before any interaction)
    async def _open_start_page(self) -> None:
        ev, page = self.ev, self.page
        resp = await page.goto(ev.url, wait_until="domcontentloaded", timeout=self.timeout_ms)
        ev.final_url = self.current = page.url
        if not await self._is_public(urlparse(page.url).hostname or ""):
            raise ValueError("the start URL redirected to a non-public address")
        if resp:
            ev.status = resp.status
            ev.response_headers = {k.lower(): v for k, v in (await resp.all_headers()).items()}
        await _settle(page, self.wait_ms)
        await page.wait_for_timeout(1500)      # let late tags and banners fire

        ev.cookies_pre_consent = [{"name": c["name"], "domain": c["domain"]} for c in await self.ctx.cookies()]
        ev.html_lang = await page.evaluate("document.documentElement.lang || ''")
        snap = await _snapshot(page)
        ev.links = snap["links"]
        ev.banners = await page.evaluate(_JS_BANNERS, CONSENT_CONTAINER_RE)
        ev.page_text = (await page.evaluate("document.body ? document.body.innerText : ''"))[:200000]
        ev.page_texts[page.url] = ev.page_text[:100000]
        # Language options = real switcher links / hreflang alternates, never words found in running text
        ev.indian_languages_seen = lang_options(ev.links)
        banner_labels = {b for bn in ev.banners for b in bn["buttons"]}
        ev.controls = [c for c in await page.evaluate(_JS_CONTROLS) if c not in banner_labels]
        await self._capture("start", page)     # what a visitor sees first, before any click
        await self._capture_logo()
        await self._capture_forms(snap)

        self.home_url = page.url
        self.base_key = _site_key(urlparse(page.url).hostname or "")
        self.origin = f"{urlparse(page.url).scheme}://{urlparse(page.url).netloc}"
        self.seen.add(_key(_clean(page.url) or page.url))
        self.assessed |= self.seen
        self._record(page.url, ev.status, 0, "start page", snap)
        await self._progress("start page read")

    async def _capture(self, kind: str, target) -> str | None:
        """Take a screenshot of the page or an element. A failed screenshot never affects the scan."""
        with contextlib.suppress(Exception):
            raw = await target.screenshot(type="jpeg", quality=60, timeout=5000)
            sid = f"S{len(self.ev.shots) + 1}"
            self.ev.shots.append({"id": sid, "kind": kind, "url": self.page.url,
                                  "taken_at": dt.datetime.now().strftime("%d/%m/%Y, %I:%M %p"),
                                  "data": base64.b64encode(raw).decode()})
            return sid
        return None

    async def _sharp_shot(self, target) -> bytes:
        """A 3x picture, so the logo prints cleanly, without reloading the page."""
        cdp = await self.ctx.new_cdp_session(self.page)
        size = {"width": 1366, "height": 900, "mobile": False}
        await cdp.send("Emulation.setDeviceMetricsOverride", {**size, "deviceScaleFactor": 3})
        try:
            return await target.screenshot(type="png", timeout=5000)
        finally:
            await cdp.send("Emulation.setDeviceMetricsOverride", {**size, "deviceScaleFactor": 1})
            await cdp.detach()

    async def _capture_logo(self) -> None:
        """Find the site's logo for the report cover. With no usable logo the cover simply goes without. Never affects a scan."""
        with contextlib.suppress(Exception):
            if await self.page.evaluate(_JS_LOGO):
                raw = await self._sharp_shot(self.page.locator("[data-dpdp-logo]").first)
                self.ev.logo = {"type": "image/png", "data": base64.b64encode(raw).decode(), "source": "page header"}
                return
            icon = await self.page.evaluate(_JS_ICON)
            if icon and urlparse(icon).scheme in ("http", "https") and await self._is_public(urlparse(icon).hostname or ""):
                resp = await self.ctx.request.get(icon, timeout=8000, max_redirects=0)
                kind = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                body = await resp.body()
                if resp.ok and kind in LOGO_TYPES and len(body) <= MAX_LOGO_BYTES:
                    self.ev.logo = {"type": kind, "data": base64.b64encode(body).decode(), "source": "site icon"}

    async def _capture_forms(self, snap: dict) -> None:
        """Photograph each distinct visible form that takes typed input. The report keeps only the flagged ones."""
        for i, form in enumerate(snap["forms"]):
            if sum(1 for s in self.ev.shots if s["kind"] == "form") >= MAX_FORM_SHOTS:
                return
            names = tuple(sorted(f["name"] or f["type"] for f in form["fields"]))
            if (form["action"], names) in self.shot_forms or not any(
                    f["type"] in ("text", "email", "tel", "textarea", "number") for f in form["fields"]):
                continue
            self.shot_forms.add((form["action"], names))
            element = self.page.locator("form").nth(i)
            visible = False
            with contextlib.suppress(Exception):
                visible = await element.is_visible()
            # Some form builders render fields outside a zero-size <form>, so fall back to the page itself
            form["shot"] = (await self._capture("form", element) if visible else None) or await self._capture("form", self.page)

    def _record(self, url: str, status, depth: int, why: str, snap: dict) -> None:
        ev = self.ev
        ev.pages_visited.append(url)
        ev.pages.append({"url": url, "status": status, "depth": depth, "title": snap["title"],
                         "forms": len(snap["forms"]), "why": why, "lang_options": lang_options(snap["links"]),
                         "notice_link": has_notice_link(snap["links"])})
        ev.forms.extend({**f, "page": url} for f in snap["forms"])
        self.seg_count[_segment(url)] += 1

    # ------------------------------------------------------------------ robots.txt, one file per host
    async def _load_main_robots(self) -> None:
        rp, note = None, "robots.txt not consulted (disabled)"
        if self.respect_robots:
            rp, note = await asyncio.to_thread(_load_robots_sync, self.origin)
        self.ev.crawl_settings["robots"] = note
        self.robots[self.origin] = rp
        self.delay = max(self.delay, min(10.0, float((rp.crawl_delay(USER_AGENT) or 0) if rp else 0)))

    async def _allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        pu = urlparse(url)
        origin = f"{pu.scheme}://{pu.netloc}"
        if origin not in self.robots:
            self.robots[origin] = (await asyncio.to_thread(_load_robots_sync, origin))[0]
        rp = self.robots[origin]
        return rp is None or rp.can_fetch(USER_AGENT, url) or rp.can_fetch("*", url)

    # ------------------------------------------------------------------ visiting one page
    async def _visit(self, url: str, depth: int, why: str) -> dict | None:
        """Assess one page. Returns its snapshot, or None if it was skipped (always with a recorded reason)."""
        if not await self._is_public(urlparse(url).hostname or ""):
            self._skip(url, "link to a non-public address")
            return None
        if not await self._allowed(url):
            self._skip(url, "disallowed by robots.txt")
            return None
        if len(self.ev.pages) > 1:
            await asyncio.sleep(self.delay)
        self.current = url
        try:
            return await asyncio.wait_for(self._load(url, depth, why), PAGE_BUDGET_SECONDS)
        except Exception as e:
            self._skip(url, type(e).__name__)
            return None

    async def _load(self, url: str, depth: int, why: str) -> dict | None:
        page = self.page
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
        status = resp.status if resp else None
        if status is None or status >= 400:
            self._skip(url, f"HTTP {status}")
            return None
        await _settle(page, 2500)              # settle first: client-side routing can change the URL
        if not await self._is_public(urlparse(page.url).hostname or ""):
            self._skip(url, "redirected to a non-public address")
            return None
        final = _key(_clean(page.url) or page.url)
        if final in self.assessed:
            self._skip(url, "same page as one already assessed (redirect or duplicate URL)")
            return None
        self.assessed.add(final)
        self.seen.add(final)
        snap = await _snapshot(page)
        snap["url"], snap["status"] = page.url, status
        snap["text"] = await page.evaluate("document.body ? document.body.innerText : ''")
        self.current = page.url
        self.ev.page_texts[page.url] = snap["text"][:100000]
        await self._capture_forms(snap)
        self._record(page.url, status, depth, why, snap)
        await self._progress(f"assessed {urlparse(page.url).path or '/'}")
        return snap

    # ------------------------------------------------------------------ privacy notice
    async def _read_notice(self) -> list[dict]:
        ev = self.ev
        links = [link["href"] for link in ev.links
                 if PRIVACY_LINK_RE.search(link["text"]) or PRIVACY_LINK_RE.search(urlparse(link["href"]).path)]
        candidates = [c for c in dict.fromkeys(links) if c.startswith("http")]
        discovery = "footer-link" if candidates else "fallback-path"
        if not candidates:
            candidates = [urljoin(self.origin, p) for p in PRIVACY_FALLBACK_PATHS]
        for candidate in candidates[:6]:
            if len(ev.pages) >= self.max_pages or self._out_of_time():
                break
            snap = await self._visit(candidate, 1, "privacy notice")
            if snap and len(snap["text"].strip()) > 300:     # a real page, not an empty shell
                ev.privacy_url, ev.privacy_text = snap["url"], snap["text"][:400000]
                ev.privacy_discovery = discovery
                await self._capture("notice", self.page)
                return snap["links"]
        return []

    def _policy_candidates(self, links: list[dict]) -> list[str]:
        out: dict[str, str] = {}
        for link in links:
            url = _clean(link["href"])
            if not url or _key(url) in self.seen or not _same_site(url, self.base_key):
                continue
            hay = f"{urlparse(url).path} {link['text']}"
            if POLICY_DOC_RE.search(hay) and not NOT_A_POLICY_RE.search(hay) and not LANGUAGE_COPY_RE.search(urlparse(url).path):
                out.setdefault(_key(url), url)
        return list(out.values())

    def _guessed_cookie_policies(self) -> list[str]:
        """Cookie policies are often unlinked from the homepage, so try the usual place beside the notice."""
        notice = self.ev.privacy_url or ""
        guesses = [re.sub(r"privacy[-_]?(policy|notice)", "cookie-policy", notice, flags=re.I), urljoin(self.origin, "/cookie-policy")]
        return [u for u in dict.fromkeys(guesses) if u != notice and _key(u) not in self.seen]

    async def _read_policy_docs(self, links: list[dict]) -> None:
        """Read the site's other policy documents, so a gap isn't reported for something covered elsewhere."""
        ev = self.ev
        # Compare whole pages: real sites share a long header, so the opening text says nothing about the document
        fingerprints = {" ".join(ev.privacy_text.split())}
        candidates = self._policy_candidates(links)
        candidates += [u for u in self._guessed_cookie_policies() if _key(u) not in {_key(c) for c in candidates}]
        for url in candidates[:MAX_POLICY_ATTEMPTS]:
            if len(ev.policy_docs) >= MAX_POLICY_DOCS or len(ev.pages) >= self.max_pages or self._out_of_time():
                break
            self.seen.add(_key(url))
            snap = await self._visit(url, 1, "policy document")
            if not snap:
                continue
            fingerprint = " ".join(snap["text"].split())
            if len(snap["text"].strip()) > 300 and fingerprint not in fingerprints:
                fingerprints.add(fingerprint)
                ev.policy_docs.append({"url": snap["url"], "title": snap["title"], "text": snap["text"][:200000]})

    # ------------------------------------------------------------------ the rest of the site
    def _enqueue(self, links: list[dict], depth: int) -> None:
        if depth > self.max_depth:
            return
        for link in links:
            url = _clean(link["href"])
            if not url or _key(url) in self.seen:
                continue
            key = _key(url)
            if not _same_site(url, self.base_key):
                if not (self.follow_external and is_form_link(url, link["text"])):
                    continue
                self.external_keys.add(key)
            score = _score(url, link["text"])
            known = self.frontier_keys.get(key)
            if known is None:
                self.frontier_keys[key] = url
                self.frontier[url] = (depth, score, link["text"])
            elif score > self.frontier[known][1]:   # several links to one page: keep the most informative
                self.frontier[known] = (min(depth, self.frontier[known][0]), score, link["text"])

    def _rank(self, url: str) -> tuple:
        """Best first. Pages already taken from a section lower its priority, so 40 language variants of one policy
        can't crowd out everything else."""
        depth, score, _ = self.frontier[url]
        return (-(score - SIBLING_PENALTY * self.seg_count[_segment(url)]), depth, url)

    async def _crawl_links(self) -> None:
        ev = self.ev
        while self.frontier and len(ev.pages) < self.max_pages:
            if self._out_of_time():
                ev.crawl_settings["stopped_early"] = "time limit reached"
                break
            url = min(self.frontier, key=self._rank)
            depth, score, text = self.frontier.pop(url)
            key = _key(url)
            self.frontier_keys.pop(key, None)
            if key in self.seen:
                continue
            self.seen.add(key)
            external = key in self.external_keys
            if external and self.external_done >= MAX_EXTERNAL_PAGES:
                self._skip(url, "outside-domain page limit reached")
                continue
            why = f"outside form link: {text[:40]}" if external else f"linked from site (priority {score})"
            snap = await self._visit(url, depth, why)
            if not snap:
                continue
            if external:      # assess the form page, but never crawl onward from another domain
                self.external_done += 1
                host = urlparse(snap["url"]).hostname or ""
                if host not in ev.crawl_settings["external_hosts"]:
                    ev.crawl_settings["external_hosts"].append(host)
            else:
                self._enqueue(snap["links"], depth + 1)
        for url in list(self.frontier)[:50]:
            self._skip(url, "not crawled (page limit reached)")


async def collect(
    url: str,
    wait_ms: int = 4000,
    timeout_ms: int = 30000,
    max_pages: int = DEFAULT_MAX_PAGES,
    max_depth: int = DEFAULT_MAX_DEPTH,
    respect_robots: bool = True,
    delay_s: float = 0.7,
    test_consent: bool = False,
    follow_external: bool = True,
    max_seconds: float = DEFAULT_MAX_SECONDS,
    on_progress: Callable[[int, int, str], Awaitable[None]] | None = None,
) -> Evidence:
    url = _normalise(url)
    max_pages = max(1, min(max_pages, MAX_PAGES_HARD_CAP))
    ev = Evidence(url=url, crawl_settings={"max_pages": max_pages, "max_depth": max_depth,
                                          "respect_robots": respect_robots, "delay_s": delay_s,
                                          "test_consent": test_consent, "follow_external": follow_external,
                                          "external_hosts": []})
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            await _Crawl(ev, browser, wait_ms=wait_ms, timeout_ms=timeout_ms, max_pages=max_pages, max_depth=max_depth,
                         respect_robots=respect_robots, delay_s=delay_s, test_consent=test_consent,
                         follow_external=follow_external, max_seconds=max_seconds, on_progress=on_progress).run()
        finally:
            await browser.close()
    return ev
