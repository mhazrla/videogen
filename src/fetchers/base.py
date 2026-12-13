"""Shared utilities for public domain media fetchers."""

from __future__ import annotations

import json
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
    """Save .meta.json while preserving persistent vision_flags, vision_has_human, and source_episodes."""
    mpath = meta_path_for(media_path)
    if mpath.exists():
        try:
            old_data = json.loads(mpath.read_text(encoding="utf-8"))
            old_flags = list(old_data.get("vision_flags") or [])
            merged_flags = list(dict.fromkeys([*old_flags, *(meta.vision_flags or [])]))
            old_has_human = bool(old_data.get("vision_has_human", False))
            old_eps = list(old_data.get("source_episodes") or [])
            merged_eps = list(dict.fromkeys([*old_eps, *(meta.source_episodes or [])]))
            meta = meta.model_copy(
                update={
                    "vision_flags": merged_flags,
                    "vision_has_human": old_has_human or meta.vision_has_human,
                    "source_episodes": merged_eps,
                }
            )
        except Exception:
            pass
    mpath.write_text(meta.model_dump_json(indent=2), encoding="utf-8")
    return mpath
