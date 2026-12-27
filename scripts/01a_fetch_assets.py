"""Stage 01a: Fetch public domain images and video clips into vault/media/."""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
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
from src.fetchers.extra_sources import (
    fetch_esa,
    fetch_loc,
    fetch_openverse,
    fetch_smithsonian,
    ingest_local_custom_clips,
)
from src.fetchers.pexels import fetch_pexels_assets
from src.fetchers.pixabay import fetch_pixabay_assets
from src.fetchers.wikimedia import fetch_wikimedia_images
from src.pd_fetchers import (
    WikimediaRateLimitError,
    fetch_dvids_assets,
    fetch_nasa_assets,
    fetch_wikimedia_videos,
)
from src.schemas import AssetMetadata, BriefConfig, OutlineData
from src.visual_guardrail import check_topic_relevance

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("01a_fetch_assets")

VAULT_MEDIA_DIR = PROJECT_ROOT / "vault" / "media"
VAULT_QUARANTINE_DIR = PROJECT_ROOT / "vault" / "quarantine"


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


def compute_required_unique_assets(brief: BriefConfig) -> int:
    """Estimate required unique clean assets (~1.45x estimated non-diagram beats, scaled up when Vision QC + objects_only filter is active)."""
    is_portrait = brief.canvas_format == "portrait" or brief.upload_target == "youtube_shorts"
    avg_beat_sec = 2.6 if is_portrait else 5.2
    eff_sec = float(brief.target_duration_sec or (brief.target_duration_minutes * 60.0))
    est_beats = max(6, int(math.ceil(eff_sec / avg_beat_sec)))
    if brief.enable_motion_diagrams:
        est_non_diag = max(4, int(math.ceil(est_beats * (1.0 - brief.motion_diagram_ratio))))
    else:
        est_non_diag = est_beats
    multiplier = 2.4 if (brief.visual_guardrail_mode == "objects_only" and brief.enable_vision_qc) else 1.5
    return max(15, int(math.ceil(est_non_diag * multiplier)))


_JUNK_TITLE_SUBSTRINGS = (
    "mangle",
    "wringer",
    "laundry",
    "sink",
    "calandar",
    "gardiner house",
    "storefront",
    "belize city",
    "bulla",
    "jewelry",
    "pottery",
    "portrait",
    "painting",
)


def _count_unblacklisted_assets(filenames: list[str], vault_dir: Path, guardrail_mode: str) -> int:
    """Count assets that are not persistently Vision-blacklisted or junk for the active guardrail mode."""
    clean = 0
    for fn in filenames:
        mpath = meta_path_for(vault_dir / fn)
        if not mpath.exists():
            continue
        try:
            meta = AssetMetadata.model_validate_json(mpath.read_text(encoding="utf-8"))
        except Exception:
            continue
        flags = set(meta.vision_flags or [])
        if flags & {"watermark_or_text", "poor_quality"}:
            continue
        if guardrail_mode == "objects_only" and (meta.vision_has_human or "human_detected" in flags):
            continue
        title_low = f"{meta.title} {' '.join(meta.keywords or [])}".lower()
        if any(jk in title_low for jk in _JUNK_TITLE_SUBSTRINGS):
            continue
        clean += 1
    return clean


def _build_fallback_engineering_queries(brief: BriefConfig) -> list[str]:
    """Build broader era/domain-appropriate technical fallback queries for long episodes."""
    hay = f"{brief.title} {brief.topic} {brief.era_context}".lower()
    queries: list[str] = []
    if any(k in hay for k in ("canal", "aqueduct", "swing", "lock", "waterway", "bridge")):
        queries.extend(
            [
                "swing bridge",
                "hydraulic engine",
                "canal lock gate",
                "cast iron bridge England",
                "industrial canal barge",
                "steel bridge gears",
                "stone aqueduct England",
                "Victorian iron bridge",
                "waterway lock mechanism",
                "hydraulic accumulator",
                "canal basin England",
                "iron truss bridge",
                "riveted iron girder",
                "bridge pivot pier",
            ]
        )
    else:
        queries.extend(
            [
                "electric motor industrial",
                "gearbox mechanism",
                "metal gears closeup",
                "roller chain sprocket",
                "elevator machinery room",
                "hydraulic mechanism",
            ]
        )
    return queries


_VISUAL_DIR_FILLER_RE = re.compile(
    r"\b(?:cinematic|shot|shots|pan|panning|zoom|zooming|close-up|closeup|tight|wide|view|"
    r"slow|fast|smooth|dramatic|showing|highlighting|camera|dolly|tilt|tracking|angle|framing|"
    r"across|along|inside|outside|looking|onto|into|toward|towards|over|under|from|with|the|and|a|an)\b",
    re.IGNORECASE,
)


def extract_editorial_visual_queries(outline: OutlineData, max_queries: int = 10) -> list[str]:
    """Extract concise concrete physical queries from editorial_segments[].visual_direction."""
    if not getattr(outline, "editorial_segments", None):
        return []
    queries: list[str] = []
    seen_low: set[str] = set()
    for seg in outline.editorial_segments:
        if getattr(seg, "visual_type", "") not in ("stock_broll", "archival_footage"):
            continue
        raw = str(getattr(seg, "visual_direction", "") or "").strip()
        if not raw:
            continue
        cleaned = _VISUAL_DIR_FILLER_RE.sub(" ", raw)
        tokens = re.findall(r"[A-Za-z0-9\-]{2,}", cleaned)
        if not tokens:
            continue
        phrase = " ".join(tokens[:5]).strip()
        low = phrase.lower()
        if len(phrase) >= 4 and low not in seen_low:
            seen_low.add(low)
            queries.append(phrase)
            if len(queries) >= max_queries:
                break
    return queries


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

    def _is_quarantined(filename: str) -> bool:
        return bool(filename) and (VAULT_QUARANTINE_DIR / filename).exists()

    parent_work_media = parent_dir / "work" / "media"
    if parent_work_media.exists():
        work_candidates: list[str] = []
        approved_path = parent_dir / "work" / "approved_assets.json"
        if approved_path.exists():
            try:
                work_candidates = list(json.loads(approved_path.read_text(encoding="utf-8")).get("assets", []) or [])
            except Exception:
                work_candidates = []
        if not work_candidates:
            work_candidates = [
                p.name
                for p in sorted(parent_work_media.iterdir())
                if p.is_file() and p.suffix.lower() != ".json"
            ]
        for fn in work_candidates:
            if not fn or fn in seen or _is_quarantined(fn):
                continue
            media_p = parent_work_media / fn
            if media_p.exists() and meta_path_for(media_p).exists():
                seen.add(fn)
                reused.append(fn)

    parent_assets_dir = parent_dir / "assets"
    if parent_assets_dir.exists():
        for p in sorted(parent_assets_dir.iterdir()):
            if not p.is_file() or p.suffix.lower() == ".json":
                continue
            if _is_quarantined(p.name):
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
        if not fn or fn in seen or _is_quarantined(fn):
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
    load_dotenv(PROJECT_ROOT / ".env", override=False)

    brief = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))
    outline = OutlineData.model_validate_json(outline_path.read_text(encoding="utf-8"))

    chapter_queries: list[str] = []
    for ch in outline.chapters:
        chapter_queries.extend(ch.visual_keywords)

    editorial_queries = extract_editorial_visual_queries(outline)
    all_queries = list(dict.fromkeys([*brief.search_era_keywords, *editorial_queries, *chapter_queries]))
    era_queries = list(dict.fromkeys(brief.search_era_keywords))

    stats = {
        "wikimedia": 0,
        "archive": 0,
        "pexels": 0,
        "pixabay": 0,
        "nasa": 0,
        "wikimedia_video": 0,
        "dvids": 0,
        "openverse": 0,
        "loc": 0,
        "smithsonian": 0,
        "esa": 0,
        "local_clips": 0,
        "companion_reused": 0,
    }
    collected_names: list[str] = []

    for lp in ingest_local_custom_clips(episode_dir, VAULT_MEDIA_DIR):
        tag_asset_source_episode(lp, brief.episode_id)
        if lp.name not in collected_names:
            collected_names.append(lp.name)
            stats["local_clips"] += 1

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
    ep_media_dir = episode_dir / "work" / "media"
    ep_media_dir.mkdir(parents=True, exist_ok=True)
    topic_ctx = f"{brief.title} {brief.topic} {brief.era_context}"
    is_astronomy_topic = any(
        w in topic_ctx.lower()
        for w in ("astronomy", "space", "galaxy", "nebula", "black hole", "planet", "telescope", "cosmos", "nasa", "esa")
    )
    is_waterway_topic = any(
        w in topic_ctx.lower()
        for w in ("canal", "aqueduct", "bridge", "lock", "waterway", "ship", "river", "dam", "viaduct")
    )
    is_wind_turbine_topic = any(
        w in topic_ctx.lower()
        for w in ("wind turbine", "wind turbines", "wind farm", "nacelle", "feathering")
    )
    wind_turbine_clean_queries = [
        # 1. Wind Turbines & Wind Farms (Wide / Atmospheric)
        "modern wind turbine farm landscape",
        "offshore wind turbines ocean",
        "wind turbine blades sky closeup",
        "wind turbines storm clouds",
        "white wind turbine tower",
        "wind power turbines sunset",
        "offshore wind farm waves",
        # 2. Blades, Hub & Nacelle Exterior
        "wind turbine rotor hub closeup",
        "wind turbine nacelle structure",
        "wind turbine blade aerodynamic",
        "wind turbine tower steel base",
        "anemometer wind sensor roof",
        # 3. Internal Mechanical Core
        "industrial planetary gearbox gears",
        "heavy electric generator rotor",
        "industrial hydraulic disc brake",
        "steel drive shaft bearing closeup",
        "high voltage switchgear cabinet",
        "industrial steel gears macro",
        "copper generator windings stator",
        # 4. Storm, Wind Physics & Foundations
        "hurricane storm clouds ocean aerial",
        "heavy ocean waves storm",
        "reinforced concrete foundation rebar",
        "steel tower welding structure",
        "weather radar storm spiral",
    ]
    if is_wind_turbine_topic:
        all_queries = list(dict.fromkeys([*wind_turbine_clean_queries, *all_queries]))
        era_queries = list(dict.fromkeys([*wind_turbine_clean_queries, *era_queries]))
    elif not is_waterway_topic:
        _unsafe_query_re = re.compile(
            r"\b(truss|bridge|stairway|floating|passage)\b|(?<!inter)(?<!drive\s)\b(lock|locking)\b",
            re.IGNORECASE,
        )
        all_queries = [q for q in all_queries if not _unsafe_query_re.search(q)]
        era_queries = [q for q in era_queries if not _unsafe_query_re.search(q)]
        if "escalator" in topic_ctx.lower() or "moving walkway" in topic_ctx.lower():
            escalator_clean_queries = [
                "empty escalator",
                "escalator steps",
                "moving walkway",
                "subway escalator",
                "airport escalator",
                "metal gears closeup",
                "roller chain sprocket",
                "electric motor industrial",
                "gearbox mechanism",
                "elevator machinery room",
            ]
            all_queries = list(dict.fromkeys([*escalator_clean_queries, *all_queries]))
            era_queries = list(dict.fromkeys([*escalator_clean_queries, *era_queries]))
    enabled_sources = {s.lower() for s in brief.sources_enabled}
    if not is_astronomy_topic:
        enabled_sources.discard("esa")
    required_unique = compute_required_unique_assets(brief)
    logger.info(
        "Starting asset fetch for %s (dur=%.1fm, required_unique=%d, limits=%s, queries=%d/%d, sources=%s)...",
        brief.episode_id,
        brief.target_duration_minutes,
        required_unique,
        f"wm={limits['wikimedia_queries']}x{limits['wikimedia_limit']}",
        len(all_queries),
        len(era_queries),
        sorted(enabled_sources),
    )

    # Run wikimedia_video BEFORE heavy wikimedia image fetching so it has fresh API quota
    if "wikimedia_video" in enabled_sources:
        consecutive_429 = 0
        vid_queries = (
            ["canal", "aqueduct", "swing bridge", "lock gate", "hydraulic", "iron bridge", "waterway", "canal barge"]
            if is_waterway_topic
            else (
                [
                    "wind turbine",
                    "offshore wind turbines",
                    "wind farm",
                    "hurricane storm clouds",
                    "ocean waves storm",
                    "industrial gears",
                    "electric generator rotor",
                ]
                if is_wind_turbine_topic
                else list(dict.fromkeys([*era_queries, "escalator", "moving walkway", "industrial machinery", "electric motor", "gears"]))
            )
        )
        for q in vid_queries[: max(5, limits["wikivid_queries"])]:
            try:
                paths = fetch_wikimedia_videos(q, ep_media_dir, limit=limits["wikivid_limit"], force=force)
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
        if "wikimedia" in enabled_sources:
            logger.info("Cooldown 3.0s between wikimedia_video and Wikimedia images...")
            time.sleep(3.0)

    # Round 1: Subject & era-specific queries
    if "wikimedia" in enabled_sources:
        for q in all_queries[: limits["wikimedia_queries"]]:
            paths = fetch_wikimedia_images(
                q, ep_media_dir, limit=limits["wikimedia_limit"], force=force
            )
            for p in paths:
                tag_asset_source_episode(p, brief.episode_id)
                if p.name not in collected_names:
                    collected_names.append(p.name)
                    stats["wikimedia"] += 1

        # Round 2 (Auto-Top-Up): Mechanical & industrial context queries if pool < required_unique
        clean_count = _count_unblacklisted_assets(
            collected_names, ep_media_dir, brief.visual_guardrail_mode
        )
        if clean_count < required_unique:
            logger.info(
                "Auto-Top-Up Round 2: clean pool %d < required %d; running mechanical context queries...",
                clean_count,
                required_unique,
            )
            for fq in _build_fallback_engineering_queries(brief):
                if fq in all_queries:
                    continue
                paths = fetch_wikimedia_images(fq, ep_media_dir, limit=12, force=force)
                for p in paths:
                    tag_asset_source_episode(p, brief.episode_id)
                    if p.name not in collected_names:
                        collected_names.append(p.name)
                        stats["wikimedia"] += 1
                clean_count = _count_unblacklisted_assets(
                    collected_names, ep_media_dir, brief.visual_guardrail_mode
                )
                if clean_count >= required_unique:
                    break

    if "prelinger" in enabled_sources or "archive" in enabled_sources:
        for q in era_queries[: limits["prelinger_queries"]]:
            paths = fetch_prelinger_videos(
                q, ep_media_dir, limit=limits["prelinger_limit"], force=force
            )
            for p in paths:
                tag_asset_source_episode(p, brief.episode_id)
                if p.name not in collected_names:
                    collected_names.append(p.name)
                    stats["archive"] += 1

    pixabay_fallback = False
    if "pexels" in enabled_sources and os.getenv("PEXELS_API_KEY", "").strip():
        for q in era_queries[: limits["pexels_queries"]]:
            paths = fetch_pexels_assets(
                q,
                ep_media_dir,
                photo_limit=limits["pexels_photo_limit"],
                video_limit=limits["pexels_video_limit"],
                force=force,
            )
            for p in paths:
                tag_asset_source_episode(p, brief.episode_id)
                if p.name not in collected_names:
                    collected_names.append(p.name)
                    stats["pexels"] += 1
    elif "pexels" in enabled_sources:
        logger.warning("Pexels enabled in sources_enabled, but PEXELS_API_KEY is empty in .env!")
        if "pixabay" not in enabled_sources and os.getenv("PIXABAY_API_KEY", "").strip():
            pixabay_fallback = True
            logger.info("Auto-enabling Pixabay fallback (PIXABAY_API_KEY is set) for stock video/photo clips.")

    if ("pixabay" in enabled_sources or pixabay_fallback) and os.getenv("PIXABAY_API_KEY", "").strip():
        pix_queries = era_queries[: limits["pixabay_queries"]]
        if pixabay_fallback:
            pix_queries = _build_fallback_engineering_queries(brief)[: limits["pixabay_queries"]]
        for q in pix_queries:
            paths = fetch_pixabay_assets(
                q,
                ep_media_dir,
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
            paths = fetch_nasa_assets(q, ep_media_dir, limit=limits["nasa_limit"], force=force)
            for p in paths:
                tag_asset_source_episode(p, brief.episode_id)
                if p.name not in collected_names:
                    collected_names.append(p.name)
                    stats["nasa"] += 1

    # Round 3 (Auto-Top-Up): Neutral domain B-roll if still < required_unique
    clean_count = _count_unblacklisted_assets(
        collected_names, ep_media_dir, brief.visual_guardrail_mode
    )
    if clean_count < required_unique:
        logger.info(
            "Auto-Top-Up Round 3: clean pool %d < required %d; fetching neutral domain B-roll...",
            clean_count,
            required_unique,
        )
        if is_waterway_topic:
            round3_queries = [
                "iron bridge",
                "steel gears",
                "canal water",
                "industrial machinery",
                "metal bridge",
                "canal locks",
                "hydraulic lift",
                "waterway lock",
                "arch bridge",
                "steam pump",
                "cast iron gears",
                "canal towpath",
            ]
        elif is_wind_turbine_topic:
            round3_queries = list(dict.fromkeys([
                *wind_turbine_clean_queries,
                "wind power station",
                "offshore wind turbine",
                "industrial turbine rotor",
                "storm clouds ocean",
            ]))
        else:
            round3_queries = list(dict.fromkeys([
                *era_queries,
                "empty escalator",
                "escalator steps",
                "subway escalator",
                "airport escalator",
                "moving walkway",
                "industrial gears closeup",
                "roller chain sprocket",
                "electric motor gearbox",
                "elevator machinery room",
                "mechanical brake disc",
                "industrial machinery",
            ]))[:14]
        for bq in round3_queries:
            if clean_count >= required_unique:
                break
            if "pexels" in enabled_sources and os.getenv("PEXELS_API_KEY", "").strip():
                paths = fetch_pexels_assets(bq, ep_media_dir, photo_limit=4, video_limit=2, force=force)
                for p in paths:
                    tag_asset_source_episode(p, brief.episode_id)
                    if p.name not in collected_names:
                        collected_names.append(p.name)
                        stats["pexels"] += 1
            elif ("pixabay" in enabled_sources or pixabay_fallback) and os.getenv("PIXABAY_API_KEY", "").strip():
                paths = fetch_pixabay_assets(bq, ep_media_dir, photo_limit=4, video_limit=2, force=force)
                for p in paths:
                    tag_asset_source_episode(p, brief.episode_id)
                    if p.name not in collected_names:
                        collected_names.append(p.name)
                        stats["pixabay"] += 1
            if "wikimedia" in enabled_sources:
                paths = fetch_wikimedia_images(bq, ep_media_dir, limit=12, force=force)
                for p in paths:
                    tag_asset_source_episode(p, brief.episode_id)
                    if p.name not in collected_names:
                        collected_names.append(p.name)
                        stats["wikimedia"] += 1
            clean_count = _count_unblacklisted_assets(
                collected_names, ep_media_dir, brief.visual_guardrail_mode
            )

    if "dvids" in enabled_sources:
        for q in era_queries[: limits["dvids_queries"]]:
            paths = fetch_dvids_assets(q, ep_media_dir, limit=limits["dvids_limit"], force=force)
            for p in paths:
                tag_asset_source_episode(p, brief.episode_id)
                if p.name not in collected_names:
                    collected_names.append(p.name)
                    stats["dvids"] += 1

    for extra_key, extra_fn in (
        ("openverse", fetch_openverse),
        ("loc", fetch_loc),
        ("smithsonian", fetch_smithsonian),
        ("esa", fetch_esa),
    ):
        if extra_key in enabled_sources:
            for q in era_queries[:3]:
                try:
                    paths = extra_fn(q, ep_media_dir, limit=6)
                except Exception as exc:
                    logger.warning("%s query '%s' error: %s", extra_key, q, exc)
                    continue
                for p in paths:
                    tag_asset_source_episode(p, brief.episode_id)
                    if p.name not in collected_names:
                        collected_names.append(p.name)
                        stats[extra_key] += 1

    # Final Topic Relevance Gate before persisting fetch_manifest.json (Patch S12.1)
    filtered_names: list[str] = []
    rejected_meta_by_src: dict[str, int] = {}
    for fname in collected_names:
        fpath = ep_media_dir / fname
        mpath = fpath.with_suffix(".meta.json")
        hay = fname
        if mpath.exists():
            try:
                m = AssetMetadata.model_validate_json(mpath.read_text(encoding="utf-8"))
                hay = f"{fname} {m.title} {m.creator} {' '.join(m.keywords or [])}"
            except Exception:
                pass
        reason = check_topic_relevance(hay, topic_ctx)
        if reason:
            logger.info("Topic Relevance Gate skipped %s (%s)", fname, reason)
            low_f = fname.lower()
            skey = "wikimedia_video" if low_f.startswith("wikivid_") else ("wikimedia" if low_f.startswith("wikimedia_") else ("pexels" if low_f.startswith("pexels_") else ("pixabay" if low_f.startswith("pixabay_") else ("openverse" if low_f.startswith("openverse_") else "other"))))
            rejected_meta_by_src[skey] = rejected_meta_by_src.get(skey, 0) + 1
            continue
        filtered_names.append(fname)
    collected_names = filtered_names

    manifest_data = {
        "episode_id": brief.episode_id,
        "stats": stats,
        "total": len(collected_names),
        "assets": collected_names,
    }
    manifest_path.write_text(json.dumps(manifest_data, indent=2), encoding="utf-8")

    # Write fetch_diagnostics.json for 02b_validate_plan & Storyboard telemetry
    diag_sources: dict[str, dict[str, Any]] = {}
    for skey in sorted(enabled_sources | {"pixabay"}):
        errs: list[str] = []
        if skey == "pexels" and not os.getenv("PEXELS_API_KEY", "").strip():
            errs.append("PEXELS_API_KEY is empty in .env")
        raw_cnt = int(stats.get(skey, 0))
        if raw_cnt > 0 or skey in enabled_sources:
            diag_sources[skey] = {
                "raw_fetched": raw_cnt,
                "http_errors": errs,
                "rejected_metadata": rejected_meta_by_src.get(skey, 0),
                "rejected_yolo": 0,
                "rejected_ocr": 0,
                "rejected_vision": 0,
                "approved": 0,
            }
    diag_path = episode_dir / "work" / "fetch_diagnostics.json"
    diag_path.write_text(
        json.dumps({"episode_id": brief.episode_id, "sources": diag_sources}, indent=2),
        encoding="utf-8",
    )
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
