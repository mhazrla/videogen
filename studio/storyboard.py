"""Storyboard Workbench, Script Editor, & Assets (Fonts/BGM/Vault) Manager."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

import studio.config as cfg
from src.fetchers.base import meta_path_for
from src.schemas import AssetMetadata, BriefConfig, UsageHistory, VisualPlan

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm"}
FONT_EXTS = {".ttf", ".otf"}
BGM_EXTS = {".mp3", ".wav", ".ogg", ".m4a", ".flac"}


def safe_resolve_under(base_dir: Path, rel_path: str) -> Path:
    """Strictly resolve a relative path under base_dir; raises ValueError on traversal."""
    base_resolved = base_dir.resolve()
    target = (base_resolved / rel_path).resolve()
    target.relative_to(base_resolved)
    return target


def _episode_dir(episode_id: str) -> Path:
    clean_id = Path(episode_id).name
    if clean_id != episode_id or not clean_id:
        raise ValueError(f"Invalid episode_id: {episode_id!r}")
    ep_dir = safe_resolve_under(cfg.PROJECT_ROOT / "episodes", clean_id)
    if not ep_dir.exists():
        raise FileNotFoundError(f"Episode not found: {episode_id}")
    return ep_dir


def get_episode_script(episode_id: str) -> dict[str, Any]:
    ep_dir = _episode_dir(episode_id)
    narasi_path = ep_dir / "narasi.txt"
    brief_path = ep_dir / "brief.json"
    text = narasi_path.read_text(encoding="utf-8") if narasi_path.exists() else ""
    brief = (
        json.loads(brief_path.read_text(encoding="utf-8"))
        if brief_path.exists()
        else {}
    )
    return {
        "episode_id": episode_id,
        "narasi_text": text,
        "word_count": len(text.split()),
        "brief": brief,
    }


def save_episode_script(episode_id: str, narasi_text: str) -> dict[str, Any]:
    ep_dir = _episode_dir(episode_id)
    clean = (narasi_text or "").replace("\r\n", "\n").strip() + "\n"
    (ep_dir / "narasi.txt").write_text(clean, encoding="utf-8")
    return {
        "episode_id": episode_id,
        "word_count": len(clean.split()),
        "saved": True,
    }


def list_vault_candidates(current_episode_id: str = "") -> list[dict[str, Any]]:
    vault_media = cfg.PROJECT_ROOT / "vault" / "media"
    usage_path = cfg.PROJECT_ROOT / "vault" / "usage_history.json"
    history = (
        UsageHistory.model_validate_json(usage_path.read_text(encoding="utf-8"))
        if usage_path.exists()
        else UsageHistory()
    )

    if not vault_media.exists():
        return []

    items: list[dict[str, Any]] = []
    for p in sorted(vault_media.iterdir()):
        if not p.is_file() or p.suffix.lower() not in (IMAGE_EXTS | VIDEO_EXTS):
            continue
        mpath = meta_path_for(p)
        if not mpath.exists():
            continue
        try:
            meta = AssetMetadata.model_validate_json(mpath.read_text(encoding="utf-8"))
            items.append(
                {
                    **meta.model_dump(),
                    "recently_used": history.is_recently_used(
                        p.name, current_episode_id, window=5
                    ),
                }
            )
        except Exception:
            continue
    return items


def get_storyboard(episode_id: str) -> dict[str, Any]:
    ep_dir = _episode_dir(episode_id)
    brief = BriefConfig.model_validate_json((ep_dir / "brief.json").read_text(encoding="utf-8"))
    plan_path = ep_dir / "visual_plan.json"
    plan = (
        VisualPlan.model_validate_json(plan_path.read_text(encoding="utf-8")).model_dump()
        if plan_path.exists()
        else None
    )
    pacing_path = ep_dir / "work" / "pacing_report.txt"
    pacing_text = pacing_path.read_text(encoding="utf-8") if pacing_path.exists() else ""

    return {
        "episode_id": episode_id,
        "brief": brief.model_dump(),
        "visual_plan": plan,
        "pacing_report": pacing_text,
        "vault_assets": list_vault_candidates(episode_id),
    }


def swap_beat_asset(
    episode_id: str,
    beat_index: int,
    new_asset_filename: str,
    motion_effect: Optional[str] = None,
) -> dict[str, Any]:
    ep_dir = _episode_dir(episode_id)
    plan_path = ep_dir / "visual_plan.json"
    if not plan_path.exists():
        raise FileNotFoundError("visual_plan.json not found for this episode.")

    vault_media = cfg.PROJECT_ROOT / "vault" / "media"
    asset_path = safe_resolve_under(vault_media, Path(new_asset_filename).name)
    if not asset_path.exists():
        raise FileNotFoundError(f"Asset not found in vault/media: {new_asset_filename}")

    mpath = meta_path_for(asset_path)
    meta = AssetMetadata.model_validate_json(mpath.read_text(encoding="utf-8"))

    plan = VisualPlan.model_validate_json(plan_path.read_text(encoding="utf-8"))
    updated_beat = None
    for b in plan.beats:
        if b.beat_index == beat_index:
            b.asset_filename = meta.filename
            b.media_type = meta.media_type
            badge = f"{meta.source_name} · {meta.license}"
            b.source_badge_text = badge
            b.archive_label = badge
            if meta.media_type == "video":
                b.clip_start_sec = 0.0
                b.video_start_sec = 0.0
                b.motion_effect = motion_effect or "static_clip"
            else:
                b.clip_start_sec = None
                b.video_start_sec = None
                b.motion_effect = motion_effect or "ken_burns_in"
            updated_beat = b
            break

    if updated_beat is None:
        raise KeyError(f"Beat index {beat_index} not found.")

    plan_path.write_text(plan.model_dump_json(indent=2), encoding="utf-8")
    return updated_beat.model_dump()


def list_studio_assets() -> dict[str, list[dict[str, Any]]]:
    fonts_dir = cfg.PROJECT_ROOT / "assets" / "fonts"
    bgm_dir = cfg.PROJECT_ROOT / "assets" / "bgm"
    fonts = [
        {"name": p.name, "size_kb": round(p.stat().st_size / 1024, 1)}
        for p in (sorted(fonts_dir.iterdir()) if fonts_dir.exists() else [])
        if p.is_file() and p.suffix.lower() in FONT_EXTS
    ]
    bgm = [
        {"name": p.name, "size_kb": round(p.stat().st_size / 1024, 1)}
        for p in (sorted(bgm_dir.iterdir()) if bgm_dir.exists() else [])
        if p.is_file() and p.suffix.lower() in BGM_EXTS
    ]
    return {"fonts": fonts, "bgm": bgm}


def save_uploaded_asset(category: str, filename: str, content: bytes) -> dict[str, Any]:
    clean_name = re.sub(r"[^a-zA-Z0-9._-]", "_", Path(filename).name)
    ext = Path(clean_name).suffix.lower()
    if category == "fonts":
        if ext not in FONT_EXTS:
            raise ValueError(f"Unsupported font extension: {ext}")
        dest_dir = cfg.PROJECT_ROOT / "assets" / "fonts"
    elif category == "bgm":
        if ext not in BGM_EXTS:
            raise ValueError(f"Unsupported audio extension: {ext}")
        dest_dir = cfg.PROJECT_ROOT / "assets" / "bgm"
    else:
        raise ValueError(f"Unsupported asset category: {category!r}")

    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = safe_resolve_under(dest_dir, clean_name)
    dest.write_bytes(content)
    return {"name": dest.name, "category": category, "size_kb": round(len(content) / 1024, 1)}
