"""Compare a third-party mirror's Rules PDF against the official Gazette copy held in the legal store.

The mirror (dpdpa.com, a privately run site) is a convenience, never a source of truth: it is fetched
into memory, compared rule by rule with the stored Gazette text, and discarded. Any difference is
reported for a person to investigate - it can mean the mirror has an error, or that the mirror applies a
later corrigendum/amendment that the stored Gazette copy lacks.
"""
from __future__ import annotations

import difflib
import hashlib
import io
import re
import sys
import urllib.request
from collections.abc import Callable

from . import legal_store as ls
from .net import ssl_context
from .sources import USER_AGENT

MIRROR_RULES_URL = "https://www.dpdpa.com/DPDP_Rules_2025_English_only.pdf"
MIRROR_ACT_URL = "https://www.dpdpa.com/DPDPA_2023_official.pdf"
MAX_PDF_BYTES = 5_000_000          # refuse anything unexpectedly large


def fetch_pdf(url: str, timeout: int = 40) -> tuple[bytes, dict]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as r:
        body = r.read(MAX_PDF_BYTES + 1)
        meta = {"status": r.status, "content_type": r.headers.get("Content-Type", ""),
                "last_modified": r.headers.get("Last-Modified", ""), "final_url": r.geturl()}
    if len(body) > MAX_PDF_BYTES:
        raise ValueError(f"{url} is larger than {MAX_PDF_BYTES} bytes; refusing")
    if not body.startswith(b"%PDF-"):
        raise ValueError(f"{url} did not return a PDF (content-type {meta['content_type']!r})")
    return body, meta


def _norm(text: str) -> str:
    """Compare on letters and digits only, so layout, hyphenation and spacing differences don't count."""
    return re.sub(r"[^0-9a-z]+", "", text.lower())


def _pages_from_bytes(data: bytes) -> list[str]:
    import pypdf
    return [ls._clean(p.extract_text() or "") for p in pypdf.PdfReader(io.BytesIO(data)).pages]


def compare_rules(mirror_pages: list[str], official_pages: list[str]) -> list[dict]:
    mir, off = ls.rule_texts(mirror_pages, "mirror"), ls.rule_texts(official_pages, "official")
    rows = []
    for n in range(1, 24):
        a, b = _norm(off[n]["text"]), _norm(mir[n]["text"])
        if a == b:
            rows.append({"rule": n, "result": "identical", "similarity": 1.0, "detail": ""})
            continue
        sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
        ops = [o for o in sm.get_opcodes() if o[0] != "equal"]
        tag, i1, i2, j1, j2 = ops[0]
        detail = (f"{len(ops)} difference(s); first: official has {a[max(0, i1-20):i2+20]!r} "
                  f"where mirror has {b[max(0, j1-20):j2+20]!r}")
        rows.append({"rule": n, "result": "differs", "similarity": round(sm.ratio(), 4), "detail": detail})
    return rows


def check_mirror(fetcher: Callable = fetch_pdf, official_id: str = ls.DEFAULT_RULES_ID) -> dict:
    """Fetch the mirror Rules PDF and compare it, rule by rule, with the stored official Gazette copy."""
    official_pages = ls._pages(official_id)            # raises if the official copy is missing/modified
    out = {"mirror_url": MIRROR_RULES_URL, "official_id": official_id}
    try:
        data, meta = fetcher(MIRROR_RULES_URL)
    except Exception as e:
        return {**out, "status": "unreachable", "detail": f"{type(e).__name__}: {e}"}
    out.update(meta)
    out["sha256"] = hashlib.sha256(data).hexdigest()
    rows = compare_rules(_pages_from_bytes(data), official_pages)
    out["rules"] = rows
    diff = [r for r in rows if r["result"] == "differs"]
    out["status"] = "identical" if not diff else "differs"
    out["detail"] = ("All 23 rules match the Gazette copy (ignoring layout)." if not diff else
                     f"{len(diff)} of 23 rules differ from the Gazette copy: {[r['rule'] for r in diff]}. "
                     "Investigate: the mirror may be wrong, or may include a corrigendum/amendment we lack.")
    return out


def summarise(res: dict) -> str:
    L = [f"Mirror check: {res['mirror_url']}", f"Compared with official: {res['official_id']}"]
    if res["status"] == "unreachable":
        return "\n".join(L + [f"RESULT: mirror unreachable - {res['detail']}"])
    L += [f"File sha256 {res['sha256'][:16]}…  last-modified: {res.get('last_modified') or 'n/a'}",
          f"RESULT: {res['status'].upper()} - {res['detail']}"]
    for r in res["rules"]:
        if r["result"] == "differs":
            L.append(f"  Rule {r['rule']}: similarity {r['similarity']}  {r['detail'][:300]}")
    L.append("Note: the mirror is a private site; it never replaces the official Gazette text.")
    return "\n".join(L)


if __name__ == "__main__":
    print(summarise(check_mirror()))
    sys.exit(0)
