"""Settings read from the environment (and a local .env file)."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_LINKEDIN_CAP = 200
DEFAULT_X_CAP = 300


def load_env() -> None:
    """Load .env from the current folder, without overriding real environment variables."""
    load_dotenv(Path.cwd() / ".env", override=False)


def data_dir() -> Path:
    return Path(os.environ.get("RESONANCE_DATA_DIR", "data"))


def socialfetch_key() -> str | None:
    key = os.environ.get("SOCIALFETCH_API_KEY", "").strip()
    return key or None


# Extraction (YAS-7). Model choices are the owner's call: check before changing them.
EXTRACT_MODEL = "claude-sonnet-5-5"
EXTRACT_EFFORT = "high"
EXTRACT_MAX_TOKENS = 32_000  # per chunk, includes thinking; also the "at most" figure in the estimate
EXTRACT_TYPICAL_OUTPUT_TOKENS = 9_000  # per chunk, for the "about" figure (live run 2026-11-15: ~8.7k with one quote per citation)
EXTRACT_WORKERS = 4  # chunks extracted at the same time
DEFAULT_CHUNK_TOKENS = 20_000  # research notes section 6: start at 20k, tune against the benchmark


def anthropic_key_set() -> bool:
    """True if a key is set. Never read or print the value."""
    return bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())
