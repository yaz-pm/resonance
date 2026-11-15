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
