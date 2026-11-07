"""Derive requirements directly from the stored DPDP Rules PDF.

Parsing is plain code, with no LLM: every clause's text is the Gazette's own wording, with its lead-in joined on, so
'Rule 3(b)(i)' reads as the rule says it. The file hash is recorded, so a different PDF can't be used by mistake.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import legal_store as ls

# Running page headers that the PDF text extraction leaves inside the rule text
_PAGE_HEADERS = [
    r"\[भाग[^\]]*\]\s*भारत का [^\d]{0,40}\d+",
    r"\d+\s+THE GAZETTE OF INDIA\s*:\s*EXTRAORDINARY\s*\[PART II—SEC\.\s*3\(i\)\]",
    r"\[PART II—SEC\.\s*3\(i\)\]\s*THE GAZETTE OF INDIA\s*:\s*EXTRAORDINARY\s*\d+",
]
_TOKEN = re.compile(r"\((\d{1,2}|[a-z]|[ivx]{1,4})\)")
_ROMAN = ("i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x")
# A marker opens a clause only at the start of one. '(1)' in 'sub-rule (1)' is a cross-reference.
_OPENS_CLAUSE = re.compile(r"(^|[;:.,—–-]|\band|\bor)\s*$")


@dataclass
class Clause:
    id: str            # e.g. Rule 3(b)(i)
    rule: int
    text: str          # the Gazette's wording, lead-ins included
    own_text: str      # this clause's own words


def clean_rule_text(text: str) -> str:
    for pattern in _PAGE_HEADERS:
        text = re.sub(pattern, " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _level(marker: str, last: dict) -> int | None:
    """0 = (1), 1 = (a), 2 = (i). Returns None if the marker doesn't continue the sequence."""
    if marker.isdigit():
        return 0 if int(marker) == last.get(0, 0) + 1 else None
    expected_roman = _ROMAN[last.get(2, 0)] if last.get(2, 0) < len(_ROMAN) else None
    if marker == expected_roman and (marker != "i" or last.get(1, 0) != 8):     # (i) after (h) is the letter i
        return 2
    if len(marker) == 1 and ord(marker) - 96 == last.get(1, 0) + 1:
        return 1
    return None


def parse_rule(number: int, text: str) -> list[Clause]:
    """Split one rule into its clauses. A rule with no sub-clauses is one clause."""
    text = clean_rule_text(text)
    heading = re.match(rf"{number}\.\s*[^—–]*[—–]\s*", text)
    body = text[heading.end():] if heading else text
    marks, last = [], {}
    for m in _TOKEN.finditer(body):
        if not _OPENS_CLAUSE.search(body[max(0, m.start() - 12):m.start()]) and m.start() > 0:
            continue
        level = _level(m.group(1), last)
        if level is None:
            continue
        if level == 0:
            last = {0: int(m.group(1))}
        elif level == 1:
            last = {**{k: v for k, v in last.items() if k < 1}, 1: ord(m.group(1)) - 96}
        else:
            last[2] = _ROMAN.index(m.group(1)) + 1
        marks.append((m.start(), m.end(), level, m.group(1)))
    if not marks:
        return [Clause(f"Rule {number}", number, body, body)]
    clauses: list[Clause] = []
    stack: list[tuple[int, str, str]] = []      # (level, marker, its own words)
    lead = body[:marks[0][0]].strip()
    for i, (_, end, level, marker) in enumerate(marks):
        stop = marks[i + 1][0] if i + 1 < len(marks) else len(body)
        own = body[end:stop].strip()
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, marker, own))
        is_leaf = i + 1 == len(marks) or marks[i + 1][2] <= level
        if is_leaf:
            path = "".join(f"({s[1]})" for s in stack)
            joined = " ".join(([lead] if lead else []) + [s[2] for s in stack])
            clauses.append(Clause(f"Rule {number}{path}", number, joined, own))
    return clauses


def all_clauses(doc_id: str = ls.DEFAULT_RULES_ID) -> list[Clause]:
    rules = ls.rule_texts(ls._pages(doc_id), doc_id)
    return [c for n in sorted(rules) for c in parse_rule(n, rules[n]["text"])]


# ---------------------------------------------------------------------- which clauses a website can show
CLASSIFY_SCHEMA = {
    "type": "object",
    "properties": {"clauses": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "string"}, "applies_to": {"type": "string"}, "testable": {"type": "boolean"},
                       "reason": {"type": "string"}},
        "required": ["id", "applies_to", "testable", "reason"],
        "additionalProperties": False,
    }}},
    "required": ["clauses"],
    "additionalProperties": False,
}

CLASSIFY_PROMPT = """You sort clauses of India's Digital Personal Data Protection Rules, 2025 for a scanner that reads an organisation's public website.

For each <clause> give:
- applies_to: who must comply, in a few words: Data Fiduciary, Significant Data Fiduciary, Consent Manager, the State, the Board, the Central Government, or none.
- testable: true only if the clause places a duty on an ordinary Data Fiduciary AND reading its public pages could show whether the duty is met. Example: what a notice must contain, or what must be published on a website. False for internal processes, duties of others, definitions, commencement and procedure.
- reason: one short sentence.
Return exactly one result per clause id."""


def derived_path():
    return ls.store_dir() / "derived" / "rules-2025-clauses.yaml"


def classify(client=None, doc_id: str = ls.DEFAULT_RULES_ID) -> dict:
    """Classify every clause once and store it, pinned to the PDF's hash. Needs an API credential."""
    import yaml

    from . import llm
    client = client or llm.get_client()
    clauses = all_clauses(doc_id)
    answers: dict[str, dict] = {}
    for start in range(0, len(clauses), 30):
        pending = clauses[start:start + 30]
        for _ in range(3):      # the model sometimes stops early on a list: re-ask for what it skipped
            if not pending:
                break
            body = "\n".join(f'<clause id="{c.id}">{c.text}</clause>' for c in pending)
            data, _usage = llm.call_json(client, CLASSIFY_PROMPT, body + "\n\nClassify every clause.", CLASSIFY_SCHEMA)
            answers.update({a["id"]: a for a in data.get("clauses", [])})
            pending = [c for c in pending if c.id not in answers]
    sha = next(d["sha256"] for d in ls.verify_store() if d["id"] == doc_id)
    rows = [{"id": c.id, "rule": c.rule, "text": c.text, "applies_to": answers.get(c.id, {}).get("applies_to", "unknown"),
             "testable": bool(answers.get(c.id, {}).get("testable", False)), "reason": answers.get(c.id, {}).get("reason", "not classified")}
            for c in clauses]
    out = {"source": doc_id, "source_sha256": sha, "status": "Text is verbatim from the PDF. 'testable' is an AI classification, not reviewed by a lawyer.",
           "clauses": rows}
    path = derived_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(out, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8")
    return out


def load_derived() -> dict | None:
    """The stored clauses, or None if they're missing or no longer match the PDF in the store."""
    import yaml
    path = derived_path()
    if not path.exists():
        return None
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    current = next((d for d in ls.verify_store() if d["id"] == data["source"]), None)
    return data if current and current["status"] == "ok" and current["sha256"] == data["source_sha256"] else None


if __name__ == "__main__":
    result = classify()
    tested = [c for c in result["clauses"] if c["testable"]]
    print(f"{len(result['clauses'])} clauses stored; {len(tested)} testable from a website")
    print("\n".join(c["id"] for c in tested))
