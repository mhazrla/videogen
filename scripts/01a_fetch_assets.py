"""Stage 01a: Fetch public domain images and video clips into vault/media/."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.fetchers.archive import fetch_prelinger_videos
from src.fetchers.base import meta_path_for
from src.fetchers.pexels import fetch_pexels_assets
from src.fetchers.pixabay import fetch_pixabay_assets
from src.fetchers.wikimedia import fetch_wikimedia_images
from src.schemas import BriefConfig, OutlineData

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("01a_fetch_assets")

VAULT_MEDIA_DIR = PROJECT_ROOT / "vault" / "media"


def run(episode_dir: Path, force: bool = False) -> None:
    load_dotenv()
    brief_path = episode_dir / "brief.json"
    outline_path = episode_dir / "outline.json"
    manifest_path = episode_dir / "work" / "fetch_manifest.json"

    if not brief_path.exists():
        raise FileNotFoundError(f"brief.json not found at {brief_path}")
    if not outline_path.exists():
        raise FileNotFoundError(f"outline.json not found at {outline_path}")

    if manifest_path.exists() and not force:
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            existing_files = [
                f for f in manifest.get("assets", [])
                if (VAULT_MEDIA_DIR / f).exists()
                and meta_path_for(VAULT_MEDIA_DIR / f).exists()
            ]
            if len(existing_files) >= 15:
                logger.info(
                    "Idempotent skip: fetch_manifest.json already tracks %d valid assets.",
                    len(existing_files),
                )
                return
        except Exception:
            pass

    VAULT_MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)

    brief = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))
    outline = OutlineData.model_validate_json(outline_path.read_text(encoding="utf-8"))

    chapter_queries: list[str] = []
    for ch in outline.chapters:
        chapter_queries.extend(ch.visual_keywords)

    all_queries = list(dict.fromkeys([*brief.search_era_keywords, *chapter_queries]))
    era_queries = list(dict.fromkeys(brief.search_era_keywords))

    stats = {"wikimedia": 0, "archive": 0, "pexels": 0, "pixabay": 0}
    collected_names: list[str] = []

    enabled_sources = {s.lower() for s in brief.sources_enabled}
    logger.info(
        "Starting asset fetch for %s (%d total queries, %d era queries, sources=%s)...",
        brief.episode_id,
        len(all_queries),
        len(era_queries),
        sorted(enabled_sources),
    )

    if "wikimedia" in enabled_sources:
        for q in all_queries[:8]:
            paths = fetch_wikimedia_images(q, VAULT_MEDIA_DIR, limit=5, force=force)
            for p in paths:
                if p.name not in collected_names:
                    collected_names.append(p.name)
                    stats["wikimedia"] += 1

    if "prelinger" in enabled_sources or "archive" in enabled_sources:
        for q in era_queries:
            paths = fetch_prelinger_videos(q, VAULT_MEDIA_DIR, limit=2, force=force)
            for p in paths:
                if p.name not in collected_names:
                    collected_names.append(p.name)
                    stats["archive"] += 1

    if "pexels" in enabled_sources and os.getenv("PEXELS_API_KEY", "").strip():
        for q in era_queries[:3]:
            paths = fetch_pexels_assets(q, VAULT_MEDIA_DIR, photo_limit=2, video_limit=1, force=force)
            for p in paths:
                if p.name not in collected_names:
                    collected_names.append(p.name)
                    stats["pexels"] += 1
    else:
        logger.info("Pexels skipped (disabled or PEXELS_API_KEY not set).")

    if "pixabay" in enabled_sources and os.getenv("PIXABAY_API_KEY", "").strip():
        for q in era_queries[:3]:
            paths = fetch_pixabay_assets(q, VAULT_MEDIA_DIR, photo_limit=2, video_limit=1, force=force)
            for p in paths:
                if p.name not in collected_names:
                    collected_names.append(p.name)
                    stats["pixabay"] += 1
    else:
        logger.info("Pixabay skipped (disabled or PIXABAY_API_KEY not set).")

    manifest_data = {
        "episode_id": brief.episode_id,
        "stats": stats,
        "total": len(collected_names),
        "assets": collected_names,
    }
    manifest_path.write_text(json.dumps(manifest_data, indent=2), encoding="utf-8")
    logger.info(
        "Fetch complete: %d assets (Wikimedia=%d, Prelinger=%d, Pexels=%d, Pixabay=%d).",
        len(collected_names),
        stats["wikimedia"],
        stats["archive"],
        stats["pexels"],
        stats["pixabay"],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch public domain media assets into vault/media/.")
    parser.add_argument("--episode", required=True, type=Path, help="Path to episode directory")
    parser.add_argument("--force", action="store_true", help="Re-fetch assets even if cached")
    args = parser.parse_args()

    run(args.episode.resolve(), force=args.force)


if __name__ == "__main__":
    main()
