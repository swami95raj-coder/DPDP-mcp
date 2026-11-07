# dpdp-mcp

An MCP server that screens a public website against India's **Digital Personal Data Protection Act 2023** and **DPDP Rules 2025**. Give it a URL and it reports:

1. **What is missing**, by severity, with the provision, a fix, and when the rule applies.
2. **Rules not covered**: what a website can never show (breach response, processor contracts and so on), with the evidence to request from the client.
3. **Rules partly covered**, where website evidence is only part of the answer.
4. **Scope**: every page assessed or skipped, outside domains followed, and what was not tested.

> This is a readiness screening of one automated visit. It is not a certification or legal advice. The requirements catalog has not been reviewed by a lawyer, and it needs that review before results go to clients.

## Setup

Requires Python 3.10 or later (developed on 3.12).

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/playwright install chromium
cp .env.example .env && chmod 600 .env     # then add your key
.venv/bin/pytest -q
```

Create an API key in the [Claude Console](https://platform.claude.com) and put it in `.env`, which is git-ignored. Without a key, scans still run and fall back to keyword matching for notice wording, and the report says so.

Register with an MCP client, for example:

```bash
claude mcp add dpdp -- /ABS/PATH/dpdp_mcp/.venv/bin/dpdp-mcp
```

```json
{ "mcpServers": { "dpdp": { "command": "/ABS/PATH/dpdp_mcp/.venv/bin/dpdp-mcp" } } }
```

## Tools

| Tool | Purpose |
|---|---|
| `scan_website` | Crawl a site and return the full report (markdown or JSON) |
| `collect_evidence` | Raw trackers, cookies, banner and forms, unscored |
| `get_policy_text` | The site's privacy notice text |
| `list_requirements` | All tracked provisions and checks |
| `get_coverage_gaps` | What a scan can never fully verify, for scoping manual review |
| `get_catalog_status` | Which law version the catalog reflects, and what is unverified |
| `list_legal_sources` | Stored legal documents, integrity status, and pending ones |
| `get_rule_text` | Text of a DPDP Rule from the stored Gazette copy |
| `search_legal_text` | Search stored legal documents |
| `audit_catalog` | Claude compares the catalog with the legal text and proposes fixes |
| `review_legal_assumptions` | AI reviewer challenges every check and assumption, and writes a memo for a human lawyer |
| `map_rules_to_checks` | Trace every obligation in the stored Rules PDF to a check, a gap, or not visible on a website |
| `check_for_updates` | Detect changes to saved legal sources |
| `check_mirror` | Compare dpdpa.com's Rules PDF with the stored Gazette copy |

### `scan_website` options

| Option | Default | Meaning |
|---|---|---|
| `max_pages` | 25 | Pages assessed, up to 30 |
| `max_depth` | 3 | Link hops from the start page |
| `respect_robots` | true | Honour `robots.txt`, read per host |
| `follow_external` | true | Follow "Apply now"-style links to other domains (up to 5 pages, no onward crawl) |
| `test_consent` | false | Click **Reject** in a fresh session and check tracking stops. Changes consent state, so use only where authorised |
| `use_llm` | auto | `auto`, `yes` or `no` for the Claude notice review |
| `format` | markdown | `markdown`, `json`, or `pdf` for the client report (saved to `reports/`, with an HTML copy) |
| `organisation` | domain | Name shown on the PDF report |

Besides the main notice, a scan reads up to 5 other policy documents, such as a cookie policy or a product notice. A notice covering one product or region counts only as partly meeting a general requirement.

The PDF opens with a cover, contents and a one-page At a glance view, then the Board summary, findings by duty and an action plan, with reference material in appendices. The cover shows the site's own logo, taken from its start page or site icon. The PDF also includes screenshots tied to findings: the start page before any click, the notice, flagged forms, and the exact passages behind unmet clauses, highlighted by the scanner. Each is taken with nothing clicked.

A scan stops after 7 minutes, and any single page after 60 seconds. It keeps the evidence gathered and says it stopped early. Progress updates are sent to MCP clients that request them.

## Settings

Set in `.env` or the environment. Real environment variables win over `.env`.

| Name | Purpose |
|---|---|
| `ANTHROPIC_API_KEY` | API key |
| `DPDP_LLM_MODEL` | Model, default `claude-opus-5-5` |
| `DPDP_LLM_EFFORT` | `low` to `max`, default `high` |
| `DPDP_LLM_RUNS` | Independent notice reviews, 1 to 3, default 2 |
| `DPDP_ALLOW_PRIVATE` | `1` allows private addresses, for local testing only |
| `DPDP_LEGAL_STORE` | Location of the legal store, default `<project>/legal_sources` |
| `DPDP_REPORTS_DIR` | Where PDF reports are saved, default `<project>/reports` |

## How it works

```
scan_website
  guard    refuse non-http URLs and private addresses
  Crawler           Playwright: cookies, requests, banner, forms, notice (nothing clicked or submitted)
  Notice reviewer   Claude reviews the notice against stored legal text, twice    } at the
  Clause reviewer   Claude tests the Rules clauses in the Gazette's words, twice  } same time
  Report writer     33 checks, coverage from the catalog, then the report
```

The agents are stages in `agents.py`, not free-running AI agents: the Crawler and Report writer are plain code, so results stay repeatable. Each report ends with the time each agent took.

| File | Role |
|---|---|
| `catalog.yaml` | 40 provisions and 33 checks: the core of the product |
| `collector.py` | Crawler and evidence |
| `checks.py` | Evidence to findings |
| `agents.py` | The four scan agents and their order |
| `judge.py`, `llm.py` | Claude review, with verbatim quotes checked in code |
| `report.py` | Coverage and markdown rendering |
| `shots.py` | Second visit to photograph the passages behind findings |
| `report_html.py` | Client report: risk score, duties, fix list, evidence register, PDF |
| `legal_store.py` | Legal PDFs with hashes, searchable text, rule lookup |
| `audit.py` | LLM audit of the catalog (proposals only) |
| `sources.py`, `mirror.py` | Change detection and mirror comparison |
| `net.py` | Address guard and TLS |
| `server.py` | MCP tools |

Each result has a status (pass, fail, partial, n/a, not evaluated, skipped, advisory) and a confidence: **high** for observed facts, **medium** for LLM verdicts with a verified quote, **low** for keywords, heuristics or disagreeing runs.

## Rules clause by clause

Requirements are also derived directly from the stored Gazette PDF. Code splits all 23 rules into 106 clauses, word for word. The clauses a website can show (10 today) are tested in the Gazette's own wording, and the report lists each result. These results drive the risk score and fix list for the duties the Rules set: notice, withdrawal, rights, and contact and grievance. If a clause can't be assessed, the older notice checks still count for that duty. Consent, security and other Act-based or technical checks count as before. After changing the PDF, re-run `.venv/bin/python -m dpdp_mcp.clauses`.

## Keeping the law current

Nothing updates automatically, by design:

1. Download official documents in a browser (official hosts refuse automated access).
2. Add them: `.venv/bin/python -m dpdp_mcp.legal_store add <pdf> --id <id> --title "..." --issuer "..." --url "..." --date YYYY-MM-DD`
3. Run `.venv/bin/python -m dpdp_mcp.audit` and repeat until a pass finds nothing. Proposals land in `legal_sources/proposals/`.
4. A person approves changes, edits `catalog.yaml`, and logs them in `meta.reviews`.

Still pending in the store: the corrigendum G.S.R. 892(E), the official MeitY copy of the Act, the commencement notification G.S.R. 843(E), and any 2026 amendments.

## Legal review

`.venv/bin/python -m dpdp_mcp.legal_review` has an AI reviewer classify all 33 checks and the assumptions in `assumptions.yaml` as stated, reasonable inference, debatable or unsupported, with quotes verified in code. It writes a memo to `legal_sources/proposals/` (about 5 minutes and under $1).

In Claude Code, the `dpdp-legal-reviewer` subagent in `.claude/agents/` answers one-off questions the same way.

Both are AI reviews, not legal advice. They edit nothing and cannot mark the catalog as reviewed. Use the memo to brief a qualified lawyer.

## Development

```bash
.venv/bin/pytest -q --cov=dpdp_mcp      # tests use a stand-in LLM client: no API cost
.venv/bin/ruff check src tests
```

Contributor and AI-agent guidance, including the legal summary and design rules, is in `CLAUDE.md`.

## Safety

- Refuses private and internal addresses, including through redirects and site-supplied links.
- Never submits forms or logs in. Clicks only with `test_consent`, and only Reject.
- Blocked sites are reported as inconclusive; it does not try to get around bot protection.
- The notice text is sent to the Anthropic API when LLM review is on.
- Only scan sites you are authorised to assess. Following outside links extends a scan to those hosts.
