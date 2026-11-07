"""Local store of official legal documents, so the catalog can be checked against primary text on demand.

Layout (default: <project>/legal_sources, override with DPDP_LEGAL_STORE):
    manifest.yaml        what is stored (source URL, date, sha256) and what is still pending
    files/<id>.pdf       the original document, byte-for-byte as obtained
    text/<id>.json       extracted text, one string per page (for search/retrieval)

Documents are added by a person (downloaded in a normal browser from the official site); the tool
never fetches them itself, because the official hosts refuse automated access.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

import yaml

DEFAULT_RULES_ID = "dpdp-rules-2025-gsr846e"


def store_dir() -> Path:
    env = os.environ.get("DPDP_LEGAL_STORE")
    return Path(env) if env else Path(__file__).resolve().parents[2] / "legal_sources"


def _manifest_path() -> Path:
    return store_dir() / "manifest.yaml"


def load_manifest() -> dict:
    p = _manifest_path()
    if not p.exists():
        return {"documents": [], "pending": []}
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    data.setdefault("documents", [])
    data.setdefault("pending", [])
    return data


def _save_manifest(data: dict) -> None:
    store_dir().mkdir(parents=True, exist_ok=True)
    _manifest_path().write_text(
        "# Legal source store manifest. Managed by dpdp_mcp.legal_store; safe to read, edit pending[] by hand.\n"
        + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=160),
        encoding="utf-8")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _clean(text: str) -> str:
    return re.sub(r"(?<=\w) -(?=\w)", "-", text)     # pdf extraction artefact: "forty -eight" -> "forty-eight"


def extract_pages(pdf: Path) -> list[str]:
    import pypdf
    reader = pypdf.PdfReader(str(pdf))
    return [_clean(p.extract_text() or "") for p in reader.pages]


def add_document(pdf_path: str | Path, doc_id: str, title: str, issuer: str, url: str,
                 doc_date: str = "", kind: str = "official", notes: str = "") -> dict:
    """Copy a PDF into the store, hash it, extract its text and record it in the manifest."""
    src = Path(pdf_path).expanduser()
    if not src.is_file() or src.suffix.lower() != ".pdf":
        raise ValueError(f"{src} is not a PDF file")
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,80}", doc_id):
        raise ValueError("doc_id must be lowercase letters, digits, '.', '_' or '-'")
    root = store_dir()
    (root / "files").mkdir(parents=True, exist_ok=True)
    (root / "text").mkdir(parents=True, exist_ok=True)
    dest = root / "files" / f"{doc_id}.pdf"
    shutil.copy2(src, dest)
    pages = extract_pages(dest)
    (root / "text" / f"{doc_id}.json").write_text(json.dumps(pages, ensure_ascii=False), encoding="utf-8")
    entry = {"id": doc_id, "title": title, "issuer": issuer, "kind": kind, "doc_date": doc_date, "url": url,
             "retrieved_on": dt.date.today().isoformat(), "sha256": sha256_file(dest), "pages": len(pages),
             "chars": sum(len(p) for p in pages), "notes": notes}
    data = load_manifest()
    data["documents"] = [d for d in data["documents"] if d["id"] != doc_id] + [entry]
    data["pending"] = [p for p in data["pending"] if p.get("id") != doc_id]    # no longer pending
    _save_manifest(data)
    return entry


def verify_store() -> list[dict]:
    """Integrity check: every manifest document must exist and still match its recorded hash."""
    out = []
    for d in load_manifest()["documents"]:
        f = store_dir() / "files" / f"{d['id']}.pdf"
        t = store_dir() / "text" / f"{d['id']}.json"
        if not f.exists():
            status, detail = "missing", "PDF file not found"
        elif sha256_file(f) != d["sha256"]:
            status, detail = "modified", "file no longer matches the recorded sha256 - do not rely on it"
        elif not t.exists():
            status, detail = "no_text", "text extraction missing; re-add the document"
        else:
            status, detail = "ok", "hash matches"
        out.append({"id": d["id"], "title": d["title"], "kind": d["kind"], "doc_date": d.get("doc_date", ""),
                    "retrieved_on": d.get("retrieved_on", ""), "status": status, "detail": detail,
                    "sha256": d["sha256"], "url": d.get("url", "")})
    return out


def _pages(doc_id: str) -> list[str]:
    d = next((d for d in verify_store() if d["id"] == doc_id), None)
    if d is None:
        raise KeyError(f"No stored document {doc_id!r}. Use list_legal_sources to see what is available.")
    if d["status"] != "ok":
        raise ValueError(f"Stored document {doc_id!r} failed its integrity check: {d['detail']}")
    return json.loads((store_dir() / "text" / f"{doc_id}.json").read_text(encoding="utf-8"))


def search(query: str, doc_id: str | None = None, max_results: int = 8, width: int = 320) -> list[dict]:
    """All words of `query` must appear on a page. Returns page-level snippets, best matches first."""
    words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 1]
    if not words:
        return []
    store = verify_store()
    kinds = {d["id"]: d["kind"] for d in store}
    ids = [doc_id] if doc_id else [d["id"] for d in store if d["status"] == "ok"]
    hits = []
    for did in ids:
        for n, page in enumerate(_pages(did), 1):
            flat = re.sub(r"\s+", " ", page)
            low = flat.lower()
            if all(w in low for w in words):
                i = low.find(words[0])
                score = sum(low.count(w) for w in words) + (1000 if kinds.get(did) == "official" else 0)
                hits.append({"doc_id": did, "kind": kinds.get(did, ""), "page": n, "score": score,
                             "snippet": flat[max(0, i - width // 3): i + width]})
    return sorted(hits, key=lambda h: -h["score"])[:max_results]


def get_page(doc_id: str, page: int) -> str:
    pages = _pages(doc_id)
    if not 1 <= page <= len(pages):
        raise ValueError(f"{doc_id} has pages 1-{len(pages)}")
    return pages[page - 1]


def rule_texts(pages: list[str], label: str = "document") -> dict[int, dict]:
    """Split a Rules document (list of page texts) into Rules 1-23: {n: {"pages": [a, b], "text": str}}.

    Rules are located in order, so numbered schedule items after Rule 23 can't be mistaken for rules.
    """
    flat, offsets = "", []
    for n, p in enumerate(pages, 1):
        offsets.append((len(flat), n))
        flat += " " + re.sub(r"\s+", " ", p)
    starts: list[int] = []
    pos = 0
    for r in range(1, 24):
        m = re.compile(rf"(?<![\w(\d]){r}\.\s*[A-Z][^—]{{3,300}}?\s*\.?\s*[—–]").search(flat, pos)
        if not m:
            raise LookupError(f"Could not locate Rule {r} in {label}")
        starts.append(m.start())
        pos = m.end()
    def page_of(offset: int) -> int:
        return max(n for o, n in offsets if o <= offset)

    out = {}
    for r in range(1, 24):
        begin = starts[r - 1]
        if r < 23:
            end = starts[r]
        else:
            m = re.compile(r"FIRST SCHEDULE").search(flat, begin)
            end = m.start() if m else min(len(flat), begin + 6000)
        out[r] = {"pages": [page_of(begin), page_of(end - 1)], "text": flat[begin:end].strip()}
    return out


ACT_ID = "dpdp-act-2023-dpdpa-com"


def act_sections(pages: list[str]) -> dict[int, str]:
    """Split the Act's text into sections 1-44 (located in order, so cross-references can't be mistaken for headings)."""
    flat = ""
    for p in pages:
        flat += " " + re.sub(r"\s+", " ", re.sub(r"=+PAGE \d+=+", " ", p))
    starts: list[int] = []
    pos = 0
    for n in range(1, 45):
        m = re.compile(rf"(?<![\w(\d.]){n}\.\s*(?:\(1\)|[A-Z])").search(flat, pos)
        if not m:
            break
        starts.append(m.start())
        pos = m.end()
    out = {}
    for i, s in enumerate(starts):
        out[i + 1] = flat[s: starts[i + 1] if i + 1 < len(starts) else s + 8000].strip()
    return out


def get_act_section(section: int, doc_id: str = ACT_ID) -> dict:
    secs = act_sections(_pages(doc_id))
    if section not in secs:
        raise LookupError(f"Section {section} not located in {doc_id}")
    return {"doc_id": doc_id, "section": section, "text": secs[section]}


def get_rule(rule: int, doc_id: str = DEFAULT_RULES_ID) -> dict:
    """Return the operative text of Rule N (1-23) from the stored Rules document, with its page range."""
    if not 1 <= rule <= 23:
        raise ValueError("rule must be between 1 and 23")
    r = rule_texts(_pages(doc_id), doc_id)[rule]
    return {"doc_id": doc_id, "rule": rule, "pages": r["pages"], "text": r["text"]}


def _cli(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m dpdp_mcp.legal_store")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="add an official PDF you downloaded")
    a.add_argument("pdf"); a.add_argument("--id", required=True); a.add_argument("--title", required=True)
    a.add_argument("--issuer", required=True); a.add_argument("--url", required=True)
    a.add_argument("--date", default=""); a.add_argument("--kind", default="official", choices=["official", "secondary"])
    a.add_argument("--notes", default="")
    sub.add_parser("verify", help="check stored files against their hashes")
    sub.add_parser("list", help="list stored and pending documents")
    s = sub.add_parser("search"); s.add_argument("query"); s.add_argument("--id")
    r = sub.add_parser("rule"); r.add_argument("number", type=int)
    args = ap.parse_args(argv)
    if args.cmd == "add":
        e = add_document(args.pdf, args.id, args.title, args.issuer, args.url, args.date, args.kind, args.notes)
        print(f"stored {e['id']}: {e['pages']} pages, sha256 {e['sha256']}")
    elif args.cmd in ("verify", "list"):
        for d in verify_store():
            print(f"[{d['status']:<8}] {d['id']}  ({d['kind']}, {d['doc_date']})  {d['title']}")
        for p in load_manifest()["pending"]:
            print(f"[pending ] {p['id']}  {p['title']}")
    elif args.cmd == "search":
        for h in search(args.query, args.id):
            print(f"{h['doc_id']} p.{h['page']}: ...{h['snippet']}...\n")
    elif args.cmd == "rule":
        r = get_rule(args.number)
        print(f"Rule {r['rule']} (pages {r['pages'][0]}-{r['pages'][1]}):\n{r['text']}")
    return 0


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
