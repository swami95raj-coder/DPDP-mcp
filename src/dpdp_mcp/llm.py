"""Thin wrapper around the Anthropic Messages API for structured (JSON-schema) answers.

Credentials are never handled here: the SDK resolves them from the environment
(ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN or an `ant auth login` profile).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path

DEFAULT_MODEL = "claude-opus-5-5"
_EFFORTS = {"low", "medium", "high", "xhigh", "max"}


class LLMRefused(Exception):
    """The model declined the request (stop_reason == 'refusal')."""


class LLMTruncated(Exception):
    """The answer hit max_tokens and is incomplete."""


_ENV_WHITELIST = {"ANTHROPIC_API_KEY", "DPDP_LLM_MODEL", "DPDP_LLM_EFFORT", "DPDP_LLM_RUNS", "DPDP_ALLOW_PRIVATE"}


def env_file_path() -> Path:
    return Path(os.environ.get("DPDP_ENV_FILE") or Path(__file__).resolve().parents[2] / ".env")


def load_env_file() -> list[str]:
    """Load settings from a local .env file, without overriding anything already in the environment.

    Only a short whitelist of names is read, so the file can't be used to change other process settings.
    Returns the names that were set (never their values). Lets the key reach an MCP server started by an app
    such as Claude Desktop, which doesn't inherit your shell's exports.
    """
    p = env_file_path()
    set_names: list[str] = []
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return set_names
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        name = name.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        if name in _ENV_WHITELIST and value and not os.environ.get(name):
            os.environ[name] = value
            set_names.append(name)
    return set_names


def model() -> str:
    load_env_file()
    return os.environ.get("DPDP_LLM_MODEL", DEFAULT_MODEL)


def effort() -> str:
    load_env_file()
    v = os.environ.get("DPDP_LLM_EFFORT", "high").lower()
    return v if v in _EFFORTS else "high"


def profile_present() -> bool:
    """True when `ant auth login` has stored a credentials file (the SDK picks it up with no env var)."""
    base = Path(os.environ.get("ANTHROPIC_CONFIG_DIR") or Path.home() / ".config" / "anthropic")
    return any((base / "credentials").glob("*.json"))


def runs() -> int:
    """How many independent reviews of the notice to run (default 2). Disagreements are flagged, not hidden."""
    load_env_file()
    try:
        return max(1, min(3, int(os.environ.get("DPDP_LLM_RUNS", "2"))))
    except ValueError:
        return 2


def credentials_present() -> bool:
    """True when an API key/token is available (environment or .env file), or an `ant auth login` profile exists."""
    load_env_file()
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") or profile_present())


def get_client():
    import anthropic
    load_env_file()
    return anthropic.Anthropic(max_retries=2, timeout=300.0)


def call_json(client, system_text: str, user_text: str, schema: dict, max_tokens: int = 16000) -> tuple[dict, dict]:
    """One Messages call that must answer with JSON matching `schema`. Returns (data, usage).

    The system text is marked cacheable: it holds the (stable) legal text, so repeat scans within the cache
    window read it at the discounted rate.
    """
    resp = client.messages.create(
        model=model(),
        max_tokens=max_tokens,
        cache_control={"type": "ephemeral"},   # auto-caches the last block, so repeat runs read the prompt from cache
        system=[{"type": "text", "text": system_text, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": user_text}],
        output_config={"effort": effort(), "format": {"type": "json_schema", "schema": schema}},
    )
    if resp.stop_reason == "refusal":
        raise LLMRefused(f"model declined: {getattr(resp, 'stop_details', None)}")
    if resp.stop_reason == "max_tokens":
        raise LLMTruncated("answer exceeded max_tokens")
    text = next((b.text for b in resp.content if b.type == "text"), None)
    if text is None:
        raise ValueError("model returned no text block")
    u = resp.usage
    usage = {"input_tokens": getattr(u, "input_tokens", 0), "output_tokens": getattr(u, "output_tokens", 0),
             "cache_read_input_tokens": getattr(u, "cache_read_input_tokens", 0) or 0,
             "cache_creation_input_tokens": getattr(u, "cache_creation_input_tokens", 0) or 0}
    return json.loads(text), usage


def call_runs(client, system_text: str, user_text: str, schema: dict, count: int) -> tuple[list[tuple[dict, dict]], str | None]:
    """Independent call_json runs at the same time. Returns the runs that worked, and the first error if any failed.

    Raises only if every run failed. Runs started together can't reuse each other's prompt cache, so this trades a
    little cost for speed.
    """
    with ThreadPoolExecutor(max_workers=count) as pool:
        futures = [pool.submit(call_json, client, system_text, user_text, schema) for _ in range(count)]
    done, errors = [], []
    for f in futures:
        try:
            done.append(f.result())
        except Exception as e:
            errors.append(e)
    if not done:
        raise errors[0]
    return done, f"{type(errors[0]).__name__}: {str(errors[0])[:200]}" if errors else None
