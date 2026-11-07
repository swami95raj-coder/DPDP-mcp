"""Change detection for the legal sources behind the catalog.

Detects *that* a source changed; it never rewrites the catalog. A person must re-read the
source and review the catalog (see README: "Keeping the law current").
"""
from __future__ import annotations

import hashlib
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from importlib import resources
from pathlib import Path

import yaml

from .net import ssl_context

# Identifies the tool honestly; we do not impersonate a browser to get past blocks.
USER_AGENT = "dpdp-mcp-source-check/0.2 (legal-source change detection; not a crawler)"
_TAGS = re.compile(r"<(script|style)\b.*?</\1>|<[^>]+>", re.S | re.I)


def _sources_path() -> Path:
    return Path(str(resources.files("dpdp_mcp").joinpath("sources.yaml")))


def load_sources() -> dict:
    return yaml.safe_load(_sources_path().read_text(encoding="utf-8"))


def normalise(raw: bytes, content_type: str = "") -> bytes:
    """Strip markup and whitespace so cosmetic page changes don't register as legal changes."""
    if "pdf" in content_type.lower() or raw[:4] == b"%PDF":
        return raw
    text = _TAGS.sub(" ", raw.decode("utf-8", "replace"))
    return " ".join(text.split()).lower().encode()


def fetch(url: str, timeout: int = 30) -> tuple[int, bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as r:
            return r.status, r.read(), r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        return e.code, b"", ""


def check_source(src: dict, fetcher: Callable = fetch) -> dict:
    out = {"id": src["id"], "kind": src["kind"], "url": src["url"], "covers": src["covers"]}
    try:
        status, body, ctype = fetcher(src["url"])
    except Exception as e:  # DNS, TLS, timeout...
        return {**out, "result": "error", "detail": f"{type(e).__name__}: {e}"}
    out["http"] = status
    if status in (401, 403, 429) or status >= 500:
        return {**out, "result": "blocked",
                "detail": f"HTTP {status}: the host refused automated access. Check this source manually."}
    if status >= 400:
        return {**out, "result": "error", "detail": f"HTTP {status}"}
    digest = hashlib.sha256(normalise(body, ctype)).hexdigest()
    out["sha256"] = digest
    base = src.get("sha256")
    if not base:
        return {**out, "result": "no_baseline", "detail": "No baseline recorded yet."}
    if digest == base:
        return {**out, "result": "unchanged", "detail": "Matches recorded baseline."}
    return {**out, "result": "changed",
            "detail": "Content differs from the baseline: re-read it and review the catalog."}


def check_all(fetcher: Callable = fetch) -> list[dict]:
    srcs = load_sources()["sources"]
    with ThreadPoolExecutor(max_workers=6) as ex:
        return list(ex.map(lambda s: check_source(s, fetcher), srcs))


def record_baselines(fetcher: Callable = fetch) -> list[dict]:
    """Store current hashes as the new baseline (do this only after a human has reviewed the sources)."""
    path = _sources_path()
    data = load_sources()
    results = check_all(fetcher)
    by_id = {r["id"]: r for r in results}
    for s in data["sources"]:
        r = by_id[s["id"]]
        if "sha256" in r:
            s["sha256"] = r["sha256"]
    header = "".join(l for l in path.read_text(encoding="utf-8").splitlines(keepends=True) if l.startswith("#") or not l.strip())
    path.write_text(header.rstrip() + "\n\n" + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=200),
                    encoding="utf-8")
    return results


def summarise(results: list[dict]) -> str:
    icon = {"unchanged": "✅", "changed": "🔔", "no_baseline": "🆕", "blocked": "⛔", "error": "⚠️"}
    lines = ["| Source | Kind | Result | Detail |", "|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['id']} ({r['covers']}) | {r['kind']} | {icon[r['result']]} {r['result']} | {r['detail']} |")
    counts = {k: sum(1 for r in results if r["result"] == k) for k in icon}
    action = []
    fetched = counts["unchanged"] + counts["changed"] + counts["no_baseline"]
    if counts["changed"]:
        action.append(f"{counts['changed']} source(s) CHANGED - review the catalog against them.")
    if counts["blocked"]:
        action.append(f"{counts['blocked']} source(s) refused automated access - check them manually.")
    if counts["error"]:
        action.append(f"{counts['error']} source(s) could not be fetched (errors) - their status is UNKNOWN.")
    if counts["no_baseline"]:
        action.append(f"{counts['no_baseline']} source(s) have no baseline yet.")
    if fetched == 0:
        action.append("NOTHING was successfully checked, so no conclusion about changes can be drawn.")
    elif not (counts["changed"] or counts["blocked"] or counts["error"] or counts["no_baseline"]):
        action.append("All sources fetched and unchanged since the baseline.")
    return "\n".join(lines) + "\n\n" + " ".join(action)


if __name__ == "__main__":
    res = record_baselines() if "--baseline" in sys.argv else check_all()
    print(summarise(res))
