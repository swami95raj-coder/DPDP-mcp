"""Automated DPDP checks. Each check maps Evidence -> Finding.

Statuses:
  pass           requirement evidenced
  fail           requirement not evidenced / violated
  partial        some evidence, incomplete
  na             not applicable to what was observed
  not_evaluated  could not be assessed (e.g. no notice found to read)
  advisory       good practice, not a stated legal duty (set by `advisory: true` in the catalog; never listed as missing)
  skipped        an opt-in test not requested, or a check that needs the LLM (not listed as missing)

confidence:
  high   deterministic observation (network, DOM, headers)
  medium LLM review of the notice against the official text, with a quote verified verbatim in the notice
  low    keyword match on policy text - a pass means wording was found, not that it is
         adequate; a fail means the wording was not found, not that it is absent.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from collections.abc import Callable
from urllib.parse import urlparse

from .collector import (ACCEPT_RE, MANAGE_RE, REJECT_RE, SETTINGS_LINK_RE, Evidence)

# host-suffix -> (vendor, kind)
TRACKERS: dict[str, tuple[str, str]] = {
    "google-analytics.com": ("Google Analytics", "analytics"),
    "analytics.google.com": ("Google Analytics", "analytics"),
    "googletagmanager.com": ("Google Tag Manager", "analytics"),
    "doubleclick.net": ("Google DoubleClick", "advertising"),
    "googleadservices.com": ("Google Ads", "advertising"),
    "googlesyndication.com": ("Google AdSense", "advertising"),
    "facebook.net": ("Meta Pixel", "advertising"),
    "facebook.com/tr": ("Meta Pixel", "advertising"),
    "connect.facebook.net": ("Meta Pixel", "advertising"),
    "clarity.ms": ("Microsoft Clarity", "analytics"),
    "hotjar.com": ("Hotjar", "analytics"),
    "hotjar.io": ("Hotjar", "analytics"),
    "mixpanel.com": ("Mixpanel", "analytics"),
    "segment.com": ("Segment", "analytics"),
    "segment.io": ("Segment", "analytics"),
    "amplitude.com": ("Amplitude", "analytics"),
    "fullstory.com": ("FullStory", "analytics"),
    "clevertap.com": ("CleverTap", "analytics"),
    "moengage.com": ("MoEngage", "analytics"),
    "webengage.com": ("WebEngage", "analytics"),
    "px.ads.linkedin.com": ("LinkedIn Insight", "advertising"),
    "snap.licdn.com": ("LinkedIn Insight", "advertising"),
    "ads-twitter.com": ("X/Twitter Ads", "advertising"),
    "analytics.tiktok.com": ("TikTok Pixel", "advertising"),
    "criteo.com": ("Criteo", "advertising"),
    "taboola.com": ("Taboola", "advertising"),
    "outbrain.com": ("Outbrain", "advertising"),
    "adnxs.com": ("Xandr", "advertising"),
    "hubspot.com": ("HubSpot", "analytics"),
    "hs-analytics.net": ("HubSpot", "analytics"),
    "newrelic.com": ("New Relic", "analytics"),
    "demdex.net": ("Adobe Audience Manager", "advertising"),
    "omtrdc.net": ("Adobe Analytics", "analytics"),
    "adobedtm.com": ("Adobe Tags", "analytics"),
    "everesttech.net": ("Adobe Advertising", "advertising"),
    "appsflyer.com": ("AppsFlyer", "analytics"),
    "onelink.me": ("AppsFlyer", "analytics"),
    "cloudflareinsights.com": ("Cloudflare Web Analytics", "analytics"),
}
TRACKER_COOKIE_RE = re.compile(
    r"^(_ga|_gid|_gat|_gcl_|_fbp|_fbc|__utm|_hj|_clck|_clsk|ajs_|mp_|amplitude|_ttp|_pin_|_uet|IDE$|fr$|NID$|__hs|hubspot|_cl_)", re.I
)


IMPLIED_CONSENT_RE = re.compile(
    r"by\s+(continuing|using|browsing|proceeding|remaining)\b[^.]{0,100}\b(accept|agree|consent)", re.I)


@dataclass
class Finding:
    id: str
    status: str
    confidence: str
    detail: str
    evidence: list[str] = field(default_factory=list)
    source_url: str = ""             # the document the evidence came from, when it isn't the main notice
    shots: list[str] = field(default_factory=list)   # ids of screenshots showing this finding


def _trackers_in(source) -> dict[str, str]:
    """vendor -> kind for third-party trackers in an Evidence's requests (or a plain list of requests)."""
    found: dict[str, str] = {}
    reqs = source.requests if hasattr(source, "requests") else source
    for r in reqs:
        host, url = r["host"], r["url"]
        for key, (vendor, kind) in TRACKERS.items():
            if "/" in key:
                if key in url:
                    found[vendor] = kind
            elif host == key or host.endswith("." + key):
                found[vendor] = kind
    return found


COOKIE_PURPOSES = [
    (r"^__cf_bm$|^cf_clearance$|^__cflb$", "Cloudflare (security)"),
    (r"^PHPSESSID$|^JSESSIONID$|^ASP\.NET_SessionId$|^SESS|^connect\.sid$", "session / security"),
    (r"^_ga|^_gid$|^_gat", "Google Analytics"), (r"^_gcl_|^IDE$|^NID$|^test_cookie$", "Google Ads"),
    (r"^_fbp$|^_fbc$|^fr$", "Meta Pixel"), (r"^li_|^bcookie$|^lidc$|^UserMatchHistory$", "LinkedIn"),
    (r"^AMCV|^demdex$|^dpm$|^mbox|^at_check$|^s_[a-z]|^gpv_", "Adobe (analytics or targeting)"),
    (r"^_hj", "Hotjar"), (r"^_clck$|^_clsk$", "Microsoft Clarity"),
]


def cookie_purpose(name: str) -> str:
    return next((label for pattern, label in COOKIE_PURPOSES if re.search(pattern, name, re.I)), "unknown")


def tracker_rows(requests: list[dict]) -> list[dict]:
    """One row per tracker host contacted: vendor, category and domain."""
    rows: dict[str, dict] = {}
    for r in requests:
        for key, (vendor, kind) in TRACKERS.items():
            if "/" not in key and (r["host"] == key or r["host"].endswith("." + key)):
                rows.setdefault(r["host"], {"vendor": vendor, "kind": kind, "host": r["host"]})
    return sorted(rows.values(), key=lambda v: (v["kind"], v["vendor"], v["host"]))


def _tracker_cookies(ev: Evidence) -> list[str]:
    return sorted({c["name"] for c in ev.cookies_pre_consent if TRACKER_COOKIE_RE.search(c["name"])})


def _excerpt(text: str, m: re.Match, width: int = 110) -> str:
    s, e = max(0, m.start() - width // 2), min(len(text), m.end() + width // 2)
    return "…" + " ".join(text[s:e].split()) + "…"


# ---------------------------------------------------------------- policy text

def finding_from_verdict(check_id: str, v: dict) -> Finding:
    """Turn a verified LLM verdict (judge.py) into a Finding. A 'met' without a verbatim quote is never a pass."""
    why, quote, ok = v["reasoning"], v["quote"], v["quote_verified"]
    ev_list = [quote] if (quote and ok) else []
    if v["verdict"] == "cannot_assess":
        return Finding(check_id, "not_evaluated", "medium", f"Model could not assess this: {why}")
    if v.get("agreed") is False:
        return Finding(check_id, "partial", "low",
                       f"Two review runs disagreed ({' vs '.join(v['runs'])}), so this result is uncertain - verify "
                       f"manually. {why}", ev_list)
    if v["verdict"] == "not_found":
        return Finding(check_id, "fail", "medium", f"Model review found no matching wording. {why}")
    if not ok:
        return Finding(check_id, "partial", "low",
                       "Model judged this " + ("met" if v["verdict"] == "met" else "partly met") +
                       ", but its supporting quote could not be found verbatim in the notice, so it is not "
                       "accepted as evidence. Verify manually. " + why)
    source = v.get("source_url", "")
    if v["verdict"] == "met":
        return Finding(check_id, "pass", "medium", f"Model review: requirement met. {why}", ev_list, source)
    return Finding(check_id, "partial", "medium", f"Model review: partly met. {why}", ev_list, source)


def _policy_keyword_check(check: dict) -> Callable[[Evidence], Finding]:
    patterns = [re.compile(k, re.I) for k in check.get("keywords", [])]

    def run(ev: Evidence) -> Finding:
        if check["id"] in ev.llm_verdicts:
            return finding_from_verdict(check["id"], ev.llm_verdicts[check["id"]])
        if not ev.privacy_text:
            return Finding(check["id"], "not_evaluated", "high",
                           "No privacy notice could be read, so its content could not be assessed.")
        if not patterns:   # a judgement keywords can't make; a false 'fail' would be worse than no answer
            return Finding(check["id"], "skipped", "high", "Needs LLM review; keywords can't judge this.")
        hits = []
        body = ev.notice_bundle
        for p in patterns:
            m = p.search(body)
            if m:
                hits.append(_excerpt(body, m))
        if hits:
            return Finding(check["id"], "pass", "low",
                           f"Relevant wording found in the notice ({len(hits)} matching pattern(s)). Adequacy not judged.",
                           hits[:2])
        return Finding(check["id"], "fail", "low",
                       "No relevant wording found in the notice (keyword scan). May be worded differently - verify manually.")
    return run


def _dpo_contact(check: dict) -> Callable[[Evidence], Finding]:
    kw = re.compile("|".join(check["keywords"]), re.I)
    contact = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+|(\+?\d[\d\s().-]{8,}\d)")

    def run(ev: Evidence) -> Finding:
        if check["id"] in ev.llm_verdicts:
            return finding_from_verdict(check["id"], ev.llm_verdicts[check["id"]])
        text = ev.privacy_text or ""
        # Notice first, then every crawled page (grievance/contact pages often hold the details)
        sources = [("privacy notice", text)] + [
            (f"page {urlparse(u).path or '/'}", body) for u, body in ev.page_texts.items() if body is not text
        ]
        mentioned = False
        for source, body in sources:
            for m in kw.finditer(body):
                mentioned = True
                window = body[max(0, m.start() - 250): m.end() + 350]
                if contact.search(window):
                    return Finding(check["id"], "pass", "low",
                                   f"Officer/grievance wording with a contact channel found in the {source}.",
                                   [_excerpt(body, m, 160)])
        if not text and not ev.page_texts:
            return Finding(check["id"], "not_evaluated", "high", "No page text could be read.")
        if mentioned:
            return Finding(check["id"], "partial", "low",
                           "Officer/grievance is mentioned but no email/phone was found next to it.")
        if not text:
            return Finding(check["id"], "not_evaluated", "high",
                           "No privacy notice could be read; no DPO/grievance contact found on the crawled pages either.")
        return Finding(check["id"], "fail", "low",
                       f"No DPO / grievance officer contact found in the notice or the {len(ev.page_texts)} crawled page(s).")
    return run


# ------------------------------------------------------------------------ dom

def chk_001(ev: Evidence) -> Finding:
    if ev.privacy_url and ev.privacy_discovery == "footer-link":
        return Finding("CHK-001", "pass", "high", "Privacy notice linked from the page.", [ev.privacy_url])
    if ev.privacy_url:
        return Finding("CHK-001", "partial", "high",
                       "A notice exists at a conventional path but no link to it was found on the homepage.", [ev.privacy_url])
    return Finding("CHK-001", "fail", "high", "No privacy notice found via links or conventional paths.")


def chk_013(ev: Evidence) -> Finding:
    """s.5(3): the Data Principal must be able to access the NOTICE in English or an Eighth Schedule language.

    Evidence counts only as real language links / hreflang alternates (never words in running text), and
    evidence on the notice page itself is worth more than a switcher elsewhere on the site.
    """
    def short(u: str) -> str:
        return urlparse(u).path or "/"

    notice_opts = next((p.get("lang_options", []) for p in ev.pages if p["url"] == ev.privacy_url), [])
    if notice_opts:
        return Finding("CHK-013", "pass", "medium",
                       "The privacy notice page offers Eighth Schedule language options. Whether the notice text "
                       "itself is translated was not checked.", [", ".join(notice_opts)])
    elsewhere = {short(p["url"]): p["lang_options"] for p in ev.pages if p.get("lang_options")}
    if elsewhere:
        where = "; ".join(f"{u}: {', '.join(o)}" for u, o in list(elsewhere.items())[:4])
        return Finding("CHK-013", "partial", "medium",
                       "Language options exist on the site, but none were found on the privacy notice page"
                       + ("" if ev.privacy_url else " (no notice was found)")
                       + ". Confirm the notice itself can be read in those languages.", [where])
    if (ev.html_lang or "").lower().startswith("en"):
        return Finding("CHK-013", "partial", "medium",
                       "Site and notice are in English (s.5(3) allows English); no Eighth Schedule language option "
                       "was found. Add translations if your users are served in other languages.")
    return Finding("CHK-013", "fail", "low",
                   "Could not determine language support (no <html lang> and no language switcher found).")


def _banner_buttons(ev: Evidence) -> list[str]:
    return [b for banner in ev.banners for b in banner["buttons"]]


def chk_015(ev: Evidence) -> Finding:
    trackers = _trackers_in(ev)
    if not ev.banners:
        if trackers or _tracker_cookies(ev):
            return Finding("CHK-015", "fail", "high",
                           "Trackers are active but no consent banner was detected.",
                           [", ".join(sorted(trackers))])
        return Finding("CHK-015", "na", "high", "No banner and no non-essential tracking observed.")
    buttons = _banner_buttons(ev)
    has_accept = any(ACCEPT_RE.search(b) for b in buttons)
    has_reject = any(REJECT_RE.search(b) for b in buttons)
    has_manage = any(MANAGE_RE.search(b) for b in buttons)
    if has_reject:
        return Finding("CHK-015", "pass", "high", "Banner offers a reject option.", buttons[:6])
    if has_manage:
        return Finding("CHK-015", "partial", "high",
                       "Banner offers 'manage/preferences' but no one-click reject; prominence not verified.", buttons[:6])
    banner_text = " ".join(" ".join(b["text"].split()) for b in ev.banners)
    implied = IMPLIED_CONSENT_RE.search(banner_text)
    if implied:
        return Finding("CHK-015", "fail", "high",
                       "Banner relies on implied consent ('by continuing…') and offers no reject or manage choice; "
                       "consent must be an affirmative, unambiguous action (s.6).",
                       [_excerpt(banner_text, implied, 160)] + buttons[:3])
    if has_accept:
        return Finding("CHK-015", "fail", "high", "Banner offers Accept only - no reject/manage option.", buttons[:6])
    return Finding("CHK-015", "partial", "high", "Banner detected but its controls could not be classified.", buttons[:6])


def chk_016(ev: Evidence) -> Finding:
    """s.6(4): withdrawal must be possible later. Needs an actual control (link or button) with its own label.

    A sentence that merely mentions 'manage your cookie settings' is not a control, and neither is a link to the
    cookie policy; buttons inside the consent banner don't count either, because they disappear after a choice.
    """
    labels = [l["text"] for l in ev.links] + list(ev.controls)
    for text in labels:
        t = " ".join((text or "").split())
        if 0 < len(t) <= 60 and SETTINGS_LINK_RE.search(t):
            return Finding("CHK-016", "pass", "medium",
                           "A persistent consent-settings control is present. Whether it actually reopens the "
                           "choices was not tested.", [t])
    if not _trackers_in(ev) and not ev.banners:
        return Finding("CHK-016", "na", "high", "No non-essential tracking or banner observed.")
    mentions = bool(re.search(SETTINGS_LINK_RE, ev.page_text or ""))
    return Finding("CHK-016", "fail", "high",
                   "No persistent link or button to change or withdraw cookie consent was found"
                   + (" - the page only mentions managing cookie settings in text." if mentions else "."))


def _is_personal_form(f: dict) -> bool:
    keys = " ".join(
        [x["type"] + " " + x["name"] + " " + x["placeholder"] for x in f["fields"]]
    ).lower()
    return bool(re.search(r"email|e-mail|tel|phone|mobile|name|address|pincode|aadhaar|pan\b", keys))


def chk_017(ev: Evidence) -> Finding:
    consent_re = r"consent|agree|accept|terms|privacy|marketing|newsletter|promot|subscribe|updates"
    pre = [((c["label"] or c["name"]), f.get("shot")) for f in ev.forms for c in f["checkboxes"] if c["checked"]]
    consent_like = [(label, shot) for label, shot in pre if re.search(consent_re, label, re.I)]
    if consent_like:
        return Finding("CHK-017", "fail", "high", "Pre-ticked consent checkbox(es) found.", [x[0] for x in consent_like[:5]],
                       shots=sorted({x[1] for x in consent_like if x[1]}))
    if not any(f["checkboxes"] for f in ev.forms):
        return Finding("CHK-017", "na", "high", "No consent checkboxes observed on the page.")
    return Finding("CHK-017", "pass", "high", "No pre-ticked consent checkboxes.")


_OTP_RE = re.compile(r"otp|verif|one[- ]?time|passcode", re.I)
_IDENTITY_RE = re.compile(r"e-?mail|name|address|pin ?code|zip|dob|birth|\bpan\b|aadhaar|income|employer|city", re.I)


def _is_verification_step(f: dict) -> bool:
    """An OTP / verification mini-form (mobile number + code): it confirms a number the user already gave on the
    main form, so it isn't a separate collection point that needs its own notice."""
    names = [(x["name"] + " " + x["placeholder"]) for x in f["fields"] if x["type"] not in ("hidden", "submit", "button")]
    hidden = [x["name"] for x in f["fields"] if x["type"] == "hidden"]
    has_otp = any(_OTP_RE.search(n) for n in names + hidden)
    has_identity = any(_IDENTITY_RE.search(n) for n in names if not _OTP_RE.search(n))
    return has_otp and not has_identity


def distinct_forms(forms: list[dict]) -> list[dict]:
    """The same form seen on several pages (or fetched twice) counts once; `pages` lists where it appeared."""
    seen: dict[tuple, dict] = {}
    for f in forms:
        sig = (f.get("action", ""), tuple(sorted(x["name"] or x["type"] for x in f["fields"])))
        if sig in seen:
            seen[sig]["pages"].append(f.get("page", ""))
        else:
            seen[sig] = {**f, "pages": [f.get("page", "")]}
    return list(seen.values())


def chk_018(ev: Evidence) -> Finding:
    candidates = distinct_forms([f for f in ev.forms if _is_personal_form(f)])
    steps = [f for f in candidates if _is_verification_step(f)]
    forms = [f for f in candidates if not _is_verification_step(f)]
    note = f" ({len(steps)} OTP/verification step(s) not counted)" if steps else ""
    if not forms:
        return Finding("CHK-018", "na", "high",
                       "No personal-data collection forms on the scanned pages" + (
                           f"; only {len(steps)} OTP/verification step(s) found." if steps else "."))
    pages_with_notice = {p["url"] for p in ev.pages if p.get("notice_link")}
    bad, page_level, shots = [], 0, []
    for i, f in enumerate(forms, 1):
        links_notice = any(re.search(r"privacy|data protection|notice", l["text"] + l["href"], re.I) for l in f["links"])
        mentions = re.search(r"privacy|consent|agree|data protection", f["text"], re.I)
        has_consent_box = any(re.search(r"consent|agree|accept|privacy", c["label"], re.I) for c in f["checkboxes"])
        if not (links_notice or mentions or has_consent_box):
            if pages_with_notice & set(f["pages"]):
                page_level += 1       # the page links the notice, but nothing at the form itself
                continue
            path = urlparse(f.get("page", "")).path or "/"
            bad.append(f"Form on {path} ({', '.join(x['name'] or x['type'] for x in f['fields'][:5])})")
            if f.get("shot"):
                shots.append(f["shot"])
    if page_level:
        note += (f"; {page_level} form(s) rely only on a privacy link elsewhere on the page, which is weaker than a "
                 "notice at the point of collection")
    if bad:
        return Finding("CHK-018", "fail", "high",
                       f"{len(bad)} of {len(forms)} distinct personal-data form(s) show no notice link or consent control{note}.",
                       bad[:5], shots=shots)
    return Finding("CHK-018", "pass", "low",
                   f"All {len(forms)} distinct personal-data form(s) reference the notice or consent{note}.")


# -------------------------------------------------------------------- network

def chk_014(ev: Evidence) -> Finding:
    trackers, cookies = _trackers_in(ev), _tracker_cookies(ev)
    if trackers or cookies:
        parts = []
        if trackers:
            parts.append("contacted before interaction: " + ", ".join(sorted(trackers)))
        if cookies:
            parts.append("cookies set before interaction: " + ", ".join(cookies[:8]))
        return Finding("CHK-014", "fail", "high", "Non-essential tracking active before consent.", parts)
    return Finding("CHK-014", "pass", "high", "No known trackers or tracking cookies observed before interaction.")


def chk_023(ev: Evidence) -> Finding:
    """After the user REJECTS cookies, tracking must stop (s.6: consent refused = no processing)."""
    ct = ev.consent_test
    if not ct:
        return Finding("CHK-023", "skipped", "high",
                       "Consent-choice test not requested (scan with test_consent=true to run it).")
    st = ct.get("status")
    if st == "no_banner":
        return Finding("CHK-023", "na", "high", "No consent banner was shown, so there was nothing to reject.")
    if st == "no_reject_button":
        return Finding("CHK-023", "not_evaluated", "high",
                       "No reject control was found on the banner, so rejecting could not be tested (see CHK-015).")
    if st != "tested":
        return Finding("CHK-023", "not_evaluated", "high", f"Consent test did not complete: {ct.get('error', st)}.")
    after_click = _trackers_in(ct["post_requests"])
    after_reload = _trackers_in(ct["post_reload_requests"])
    cookies = sorted({c["name"] for c in ct["post_cookies"] if TRACKER_COOKIE_RE.search(c["name"])})
    problems = []
    if after_click:
        problems.append("trackers contacted after rejecting: " + ", ".join(sorted(after_click)))
    if after_reload:
        problems.append("trackers contacted after reload: " + ", ".join(sorted(after_reload)))
    if cookies:
        problems.append("tracking cookies present after rejecting: " + ", ".join(cookies[:8]))
    if problems:
        return Finding("CHK-023", "fail", "high",
                       f"Tracking continues after the user clicked '{ct['clicked']}'.", problems)
    return Finding("CHK-023", "pass", "high",
                   f"After clicking '{ct['clicked']}', no known trackers or tracking cookies were observed.")


def chk_024(ev: Evidence) -> Finding:
    """The user's reject choice must be remembered (banner should not nag on every page load)."""
    ct = ev.consent_test
    if not ct:
        return Finding("CHK-024", "skipped", "high",
                       "Consent-choice test not requested (scan with test_consent=true to run it).")
    if ct.get("status") != "tested":
        why = {"no_banner": "no consent banner", "no_reject_button": "no reject control to click"}.get(
            ct.get("status"), "the test did not complete")
        return Finding("CHK-024", "na" if ct.get("status") == "no_banner" else "not_evaluated", "high",
                       f"Could not test whether the choice is remembered: {why}.")
    if ct["banner_after_reload"]:
        return Finding("CHK-024", "fail", "high",
                       "The consent banner reappeared after rejecting and reloading: the choice was not remembered.")
    return Finding("CHK-024", "pass", "high", "The reject choice persisted across a reload (banner did not return).")


RIGHTS_LINK_RE = re.compile(
    r"grievance|redress|data[- ]protection[- ]officer|\bdpo\b|data[- ](subject|principal)|privacy[- ](contact|request)|your[- ]rights",
    re.I)


def chk_031(ev: Evidence) -> Finding:
    """Rules 9 and 14 say 'prominently publish'. A direct homepage link is the part code can observe."""
    hits = [l for l in ev.links if RIGHTS_LINK_RE.search(l["text"]) or RIGHTS_LINK_RE.search(urlparse(l["href"]).path)]
    if hits:
        return Finding("CHK-031", "pass", "low", "Direct link from the homepage. Visual prominence was not judged.",
                       [(hits[0]["text"] or hits[0]["href"])[:100]])
    if any(re.search(r"contact", l["text"], re.I) for l in ev.links):
        return Finding("CHK-031", "partial", "low",
                       "Only a general contact link on the homepage; no direct rights, grievance or DPO link.")
    return Finding("CHK-031", "fail", "low", "No rights, grievance, DPO or contact link found on the homepage.")


def chk_032(ev: Evidence) -> Finding:
    if not ev.is_https:
        return Finding("CHK-032", "na", "high", "Site is not on HTTPS; see CHK-019.")
    forms = sorted({f["action"][:80] for f in ev.forms if f.get("action", "").lower().startswith("http://")})
    hosts = sorted({r["host"] for r in ev.requests if r["url"].lower().startswith("http://")})
    if forms:
        return Finding("CHK-032", "fail", "high", "Form(s) submit over unencrypted HTTP.", forms[:5])
    if hosts:
        return Finding("CHK-032", "partial", "high", "Unencrypted requests made from HTTPS pages.", hosts[:5])
    return Finding("CHK-032", "pass", "high", f"No unencrypted requests or forms on the {len(ev.pages)} crawled page(s).")


def chk_021(ev: Evidence) -> Finding:
    ads = sorted(v for v, k in _trackers_in(ev).items() if k == "advertising")
    if ads:
        return Finding("CHK-021", "partial", "high",
                       "Advertising/behavioural trackers present. Prohibited for children's data (s.9(3)); "
                       "acceptable only if the service is not accessible to under-18s or gated by age checks.", ads)
    return Finding("CHK-021", "pass", "high", "No advertising/behavioural trackers observed.")


_MINOR_SERVICE = re.compile(
    r"\b(?:minors?|junior|kids?|child(?:ren)?)(?:['’]s?)?\s+(?:(?:savings?|bank|banking|demat)\s+)?accounts?\b"
    r"|\baccounts?\s+for\s+(?:a\s+|your\s+)?(?:minors?|kids|child(?:ren)?)\b"
    r"|\bon behalf of (?:a|the|your) minor\b|\bnatural guardian\b"
    r"|\bfor\s+kids\b|\bkids?\s+(?:zone|club|section|mode|profile)\b", re.I)
_NOT_FOR_MINORS = re.compile(r"\b(?:not|never|cannot|can['’]t|don['’]t|must be 18|at least 18|18 (?:years )?(?:or|and) (?:older|above))\b", re.I)


def _minor_signs(ev: Evidence) -> dict[str, str]:
    """url -> excerpt, for pages that suggest a service for under-18s. Notices are skipped: they discuss children in general."""
    skip = {ev.privacy_url} | {d["url"] for d in ev.policy_docs}
    signs = {}
    for url, text in ev.page_texts.items():
        if url in skip:
            continue
        for m in _MINOR_SERVICE.finditer(text):
            if not _NOT_FOR_MINORS.search(text[max(0, m.start() - 80):m.end() + 40]):
                signs[url] = _excerpt(text, m)
                break
    return dict(sorted(signs.items(), key=lambda kv: not re.search(r"minor|junior|kid|child", kv[0], re.I)))


def chk_033(ev: Evidence) -> Finding:
    """Never a pass: no sign on the pages read doesn't show that no such service exists."""
    signs = _minor_signs(ev)
    if not signs:
        return Finding("CHK-033", "not_evaluated", "low", f"No sign of services for under-18s on the {len(ev.page_texts)} page(s) read. "
                       "This does not show that none are offered: ask the client.")
    first = next(iter(signs))
    phrase = _MINOR_SERVICE.search(signs[first]).group(0)
    where = f"'{phrase}' on {urlparse(first).path or '/'}" + (f" and {len(signs) - 1} other page(s)" if len(signs) > 1 else "")
    evidence = [f"{text} ({url})" for url, text in list(signs.items())[:3]]
    ads = sorted(v for v, k in _trackers_in(ev).items() if k == "advertising")
    if not ads:
        return Finding("CHK-033", "advisory", "low", f"Public pages suggest services for under-18s ({where}). No advertising trackers were seen. "
                       "Confirm with the client how verifiable parental consent is obtained.", evidence, source_url=first)
    on_page = [u for u in signs if _trackers_in([r for r in ev.requests if r.get("page") == u])]
    also = f" Trackers also ran on {urlparse(on_page[0]).path or '/'} itself." if on_page else ""
    return Finding("CHK-033", "partial", "low", f"Public pages suggest services for under-18s ({where}), and advertising trackers ran "
                   f"in a visit with nothing clicked: {', '.join(ads)}.{also} This suggests, but does not show, that a child's data "
                   "was tracked. Confirm with the client.", evidence, source_url=first)


# -------------------------------------------------------------------- headers

def chk_019(ev: Evidence) -> Finding:
    if ev.is_https:
        return Finding("CHK-019", "pass", "high", "Served over HTTPS.", [ev.final_url])
    return Finding("CHK-019", "fail", "high", "Site is not served over HTTPS.", [ev.final_url or ev.url])


def chk_020(ev: Evidence) -> Finding:
    h = ev.response_headers
    missing = []
    if "strict-transport-security" not in h:
        missing.append("Strict-Transport-Security")
    if h.get("x-content-type-options", "").lower() != "nosniff":
        missing.append("X-Content-Type-Options")
    if "x-frame-options" not in h and "frame-ancestors" not in h.get("content-security-policy", ""):
        missing.append("X-Frame-Options / CSP frame-ancestors")
    if not missing:
        return Finding("CHK-020", "pass", "high", "Baseline security headers present.")
    status = "partial" if len(missing) < 3 else "fail"
    return Finding("CHK-020", status, "high", "Missing security headers: " + ", ".join(missing) + ".", missing)


STATIC = {
    "CHK-001": chk_001, "CHK-013": chk_013, "CHK-014": chk_014, "CHK-015": chk_015,
    "CHK-016": chk_016, "CHK-017": chk_017, "CHK-018": chk_018, "CHK-019": chk_019,
    "CHK-020": chk_020, "CHK-021": chk_021, "CHK-023": chk_023, "CHK-024": chk_024,
    "CHK-031": chk_031, "CHK-032": chk_032, "CHK-033": chk_033,
}


def build_registry(checks: list[dict]) -> dict[str, Callable[[Evidence], Finding]]:
    reg: dict[str, Callable[[Evidence], Finding]] = dict(STATIC)
    for c in checks:
        if c["method"] == "policy_text":
            reg[c["id"]] = _dpo_contact(c) if c["id"] == "CHK-007" else _policy_keyword_check(c)
    missing = [c["id"] for c in checks if c["id"] not in reg]
    if missing:
        raise RuntimeError(f"Catalog checks without an implementation: {missing}")
    return reg
