"""Shared utilities for public domain media fetchers."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

from src.schemas import AssetMetadata

DEFAULT_USER_AGENT = (
    "DocuPipeline/1.0 (Automated Documentary Pipeline; contact@example.com)"
)


def get_user_agent() -> str:
    load_dotenv()
    return os.getenv("HTTP_USER_AGENT", DEFAULT_USER_AGENT).strip() or DEFAULT_USER_AGENT


def create_session(extra_headers: dict[str, str] | None = None) -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": get_user_agent()})
    if extra_headers:
        session.headers.update(extra_headers)
    return session


def polite_sleep(seconds: float = 1.0) -> None:
    time.sleep(seconds)


def safe_id(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", str(raw)).strip("_")
    return cleaned[:64] or "item"


def strip_html(text: str) -> str:
    no_tags = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", no_tags).strip()


def meta_path_for(media_path: Path) -> Path:
    """Return sidecar metadata path: <sumber>_<id>.meta.json."""
    return media_path.with_suffix(".meta.json")


def save_metadata(media_path: Path, meta: AssetMetadata) -> Path:
    mpath = meta_path_for(media_path)
    mpath.write_text(meta.model_dump_json(indent=2), encoding="utf-8")
    return mpath
