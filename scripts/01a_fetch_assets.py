"""Stage 01a: Fetch public domain images and video clips into vault/media/."""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
import time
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
from src.pd_fetchers import (
    WikimediaRateLimitError,
    fetch_dvids_assets,
    fetch_nasa_assets,
    fetch_wikimedia_videos,
)
from src.schemas import BriefConfig, OutlineData

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("01a_fetch_assets")

VAULT_MEDIA_DIR = PROJECT_ROOT / "vault" / "media"


def compute_fetch_limits(target_duration_min: float) -> dict[str, int]:
    """Compute per-source query and asset limits scaled by episode target duration."""
    if target_duration_min <= 3.0:
        return {
            "wikimedia_queries": 8,
            "wikimedia_limit": 5,
            "prelinger_queries": 6,
            "prelinger_limit": 2,
            "pexels_queries": 3,
            "pexels_photo_limit": 2,
            "pexels_video_limit": 1,
            "pixabay_queries": 3,
            "pixabay_photo_limit": 2,
            "pixabay_video_limit": 1,
            "nasa_queries": 3,
            "nasa_limit": 2,
            "wikivid_queries": 3,
            "wikivid_limit": 2,
            "dvids_queries": 2,
            "dvids_limit": 2,
        }
    scale = min(3.0, max(1.5, target_duration_min / 4.0))
    return {
        "wikimedia_queries": min(24, int(round(8 * scale))),
        "wikimedia_limit": min(10, int(round(5 * (0.8 + 0.35 * scale)))),
        "prelinger_queries": min(12, int(round(5 * scale))),
        "prelinger_limit": min(4, int(round(2 * (0.8 + 0.35 * scale)))),
        "pexels_queries": min(10, int(round(3 * scale))),
        "pexels_photo_limit": min(8, int(round(2 * scale))),
        "pexels_video_limit": min(4, int(round(1 * scale))),
        "pixabay_queries": min(10, int(round(3 * scale))),
        "pixabay_photo_limit": min(8, int(round(2 * scale))),
        "pixabay_video_limit": min(4, int(round(1 * scale))),
        "nasa_queries": min(8, int(round(3 * scale))),
        "nasa_limit": min(5, int(round(2 * scale))),
        "wikivid_queries": min(4, int(round(3 * scale))),
        "wikivid_limit": min(5, int(round(2 * scale))),
        "dvids_queries": min(6, int(round(2 * scale))),
        "dvids_limit": min(4, int(round(2 * scale))),
    }


def tag_asset_source_episode(media_path: Path, episode_id: str) -> None:
    """Record episode_id inside the asset's .meta.json source_episodes list."""
    mp = meta_path_for(media_path)
    if not mp.exists():
        return
    try:
        data = json.loads(mp.read_text(encoding="utf-8"))
        eps = list(data.get("source_episodes") or [])
        if episode_id not in eps:
            eps.append(episode_id)
            data["source_episodes"] = eps
            mp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def reuse_companion_assets(
    companion_id: str,
    episode_id: str,
    vault_dir: Path,
    episodes_root: Path | None = None,
) -> list[str]:
    """Reuse valid assets from a parent episode (assets/, fetch_manifest.json, visual_plan.json)."""
    ep_root = episodes_root or (PROJECT_ROOT / "episodes")
    parent_dir = ep_root / Path(companion_id).name
    if not parent_dir.exists():
        return []

    reused: list[str] = []
    seen: set[str] = set()

    parent_assets_dir = parent_dir / "assets"
    if parent_assets_dir.exists():
        for p in sorted(parent_assets_dir.iterdir()):
            if not p.is_file() or p.suffix.lower() == ".json":
                continue
            mp = meta_path_for(p)
            if not mp.exists():
                continue
            dst = vault_dir / p.name
            dst_mp = meta_path_for(dst)
            if not dst.exists():
                shutil.copy2(p, dst)
            if not dst_mp.exists():
                shutil.copy2(mp, dst_mp)
            tag_asset_source_episode(dst, episode_id)
            if p.name not in seen:
                seen.add(p.name)
                reused.append(p.name)

    candidate_names: list[str] = []
    vp_path = parent_dir / "visual_plan.json"
    if vp_path.exists():
        try:
            vp = json.loads(vp_path.read_text(encoding="utf-8"))
            candidate_names.extend(b.get("asset_filename", "") for b in vp.get("beats", []))
        except Exception:
            pass
    fm_path = parent_dir / "work" / "fetch_manifest.json"
    if fm_path.exists():
        try:
            fm = json.loads(fm_path.read_text(encoding="utf-8"))
            candidate_names.extend(fm.get("assets", []))
        except Exception:
            pass

    for fn in candidate_names:
        if not fn or fn in seen:
            continue
        media_p = vault_dir / fn
        if media_p.exists() and meta_path_for(media_p).exists():
            tag_asset_source_episode(media_p, episode_id)
            seen.add(fn)
            reused.append(fn)

    return reused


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

    stats = {"wikimedia": 0, "archive": 0, "pexels": 0, "pixabay": 0, "nasa": 0, "wikimedia_video": 0, "dvids": 0, "companion_reused": 0}
    collected_names: list[str] = []

    if brief.companion_of:
        reused = reuse_companion_assets(brief.companion_of, brief.episode_id, VAULT_MEDIA_DIR)
        for fn in reused:
            if fn not in collected_names:
                collected_names.append(fn)
                stats["companion_reused"] += 1
        logger.info(
            "Companion reuse from %s: %d valid assets ready.",
            brief.companion_of,
            len(reused),
        )
        if len(collected_names) >= 15:
            manifest_data = {
                "episode_id": brief.episode_id,
                "companion_of": brief.companion_of,
                "stats": stats,
                "total": len(collected_names),
                "assets": collected_names,
            }
            manifest_path.write_text(json.dumps(manifest_data, indent=2), encoding="utf-8")
            logger.info("Skipping external fetch; companion episode already provides %d assets.", len(collected_names))
            return

    limits = compute_fetch_limits(brief.target_duration_minutes)
    enabled_sources = {s.lower() for s in brief.sources_enabled}
    logger.info(
        "Starting asset fetch for %s (dur=%.1fm, limits=%s, queries=%d/%d, sources=%s)...",
        brief.episode_id,
        brief.target_duration_minutes,
        f"wm={limits['wikimedia_queries']}x{limits['wikimedia_limit']}",
        len(all_queries),
        len(era_queries),
        sorted(enabled_sources),
    )

    if "wikimedia" in enabled_sources:
        for q in all_queries[: limits["wikimedia_queries"]]:
            paths = fetch_wikimedia_images(
                q, VAULT_MEDIA_DIR, limit=limits["wikimedia_limit"], force=force
            )
            for p in paths:
                tag_asset_source_episode(p, brief.episode_id)
                if p.name not in collected_names:
                    collected_names.append(p.name)
                    stats["wikimedia"] += 1

    if "prelinger" in enabled_sources or "archive" in enabled_sources:
        for q in era_queries[: limits["prelinger_queries"]]:
            paths = fetch_prelinger_videos(
                q, VAULT_MEDIA_DIR, limit=limits["prelinger_limit"], force=force
            )
            for p in paths:
                tag_asset_source_episode(p, brief.episode_id)
                if p.name not in collected_names:
                    collected_names.append(p.name)
                    stats["archive"] += 1

    if "pexels" in enabled_sources and os.getenv("PEXELS_API_KEY", "").strip():
        for q in era_queries[: limits["pexels_queries"]]:
            paths = fetch_pexels_assets(
                q,
                VAULT_MEDIA_DIR,
                photo_limit=limits["pexels_photo_limit"],
                video_limit=limits["pexels_video_limit"],
                force=force,
            )
            for p in paths:
                tag_asset_source_episode(p, brief.episode_id)
                if p.name not in collected_names:
                    collected_names.append(p.name)
                    stats["pexels"] += 1
    else:
        logger.info("Pexels skipped (disabled or PEXELS_API_KEY not set).")

    if "pixabay" in enabled_sources and os.getenv("PIXABAY_API_KEY", "").strip():
        for q in era_queries[: limits["pixabay_queries"]]:
            paths = fetch_pixabay_assets(
                q,
                VAULT_MEDIA_DIR,
                photo_limit=limits["pixabay_photo_limit"],
                video_limit=limits["pixabay_video_limit"],
                force=force,
            )
            for p in paths:
                tag_asset_source_episode(p, brief.episode_id)
                if p.name not in collected_names:
                    collected_names.append(p.name)
                    stats["pixabay"] += 1
    else:
        logger.info("Pixabay skipped (disabled or PIXABAY_API_KEY not set).")

    if "nasa" in enabled_sources:
        for q in era_queries[: limits["nasa_queries"]]:
            paths = fetch_nasa_assets(q, VAULT_MEDIA_DIR, limit=limits["nasa_limit"], force=force)
            for p in paths:
                tag_asset_source_episode(p, brief.episode_id)
                if p.name not in collected_names:
                    collected_names.append(p.name)
                    stats["nasa"] += 1

    if "wikimedia_video" in enabled_sources:
        if "wikimedia" in enabled_sources:
            logger.info("Cooldown 10.0s between Wikimedia images and wikimedia_video to avoid HTTP 429...")
            time.sleep(10.0)
        consecutive_429 = 0
        for q in all_queries[: min(4, limits["wikivid_queries"])]:
            try:
                paths = fetch_wikimedia_videos(q, VAULT_MEDIA_DIR, limit=limits["wikivid_limit"], force=force)
                consecutive_429 = 0
            except WikimediaRateLimitError as exc:
                consecutive_429 += 1
                logger.warning("wikimedia_video rate-limited (%s) [%d/2].", exc, consecutive_429)
                if consecutive_429 >= 2:
                    logger.warning("Stopping wikimedia_video after 2 consecutive HTTP 429 responses.")
                    break
                continue
            for p in paths:
                tag_asset_source_episode(p, brief.episode_id)
                if p.name not in collected_names:
                    collected_names.append(p.name)
                    stats["wikimedia_video"] += 1

    if "dvids" in enabled_sources:
        for q in era_queries[: limits["dvids_queries"]]:
            paths = fetch_dvids_assets(q, VAULT_MEDIA_DIR, limit=limits["dvids_limit"], force=force)
            for p in paths:
                tag_asset_source_episode(p, brief.episode_id)
                if p.name not in collected_names:
                    collected_names.append(p.name)
                    stats["dvids"] += 1

    manifest_data = {
        "episode_id": brief.episode_id,
        "stats": stats,
        "total": len(collected_names),
        "assets": collected_names,
    }
    manifest_path.write_text(json.dumps(manifest_data, indent=2), encoding="utf-8")
    logger.info(
        "Fetch complete: %d assets (Wikimedia=%d, WikiVid=%d, NASA=%d, DVIDS=%d, Prelinger=%d, Pexels=%d, Pixabay=%d).",
        len(collected_names),
        stats["wikimedia"],
        stats["wikimedia_video"],
        stats["nasa"],
        stats["dvids"],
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
