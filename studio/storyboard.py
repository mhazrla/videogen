"""Storyboard Workbench, Script Editor, & Assets (Fonts/BGM/Vault) Manager."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any, Optional

import studio.config as cfg
from src.cinematic_polish import asset_thumb_filename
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


def _ensure_asset_thumbnail(
    media_path: Path, media_type: str, keyframe_sec: float, out_thumb: Path
) -> bool:
    """Generate unique asset-keyed thumbnail on demand if missing. Returns True if ready."""
    if out_thumb.exists() and out_thumb.stat().st_size > 0:
        return True
    if not media_path.exists():
        return False
    out_thumb.parent.mkdir(parents=True, exist_ok=True)
    try:
        if media_type == "image":
            from PIL import Image

            with Image.open(media_path) as im:
                im = im.convert("RGB")
                im.thumbnail((320, 180))
                im.save(out_thumb, quality=80)
            return out_thumb.exists()
        for seek_t in (max(0.5, float(keyframe_sec or 0.0)), 0.0):
            cmd = [
                "ffmpeg",
                "-y",
                "-ss",
                f"{seek_t:.2f}",
                "-i",
                str(media_path),
                "-frames:v",
                "1",
                "-vf",
                "scale=480:-2",
                "-q:v",
                "3",
                str(out_thumb),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode == 0 and out_thumb.exists() and out_thumb.stat().st_size > 0:
                return True
        out_thumb.unlink(missing_ok=True)
        return False
    except Exception:
        return False
    return False


def get_storyboard(episode_id: str) -> dict[str, Any]:
    ep_dir = _episode_dir(episode_id)
    brief = BriefConfig.model_validate_json((ep_dir / "brief.json").read_text(encoding="utf-8"))
    plan_path = ep_dir / "visual_plan.json"
    plan = (
        VisualPlan.model_validate_json(plan_path.read_text(encoding="utf-8")).model_dump()
        if plan_path.exists()
        else None
    )
    if plan and plan.get("beats"):
        thumbs_dir = ep_dir / "work" / "thumbs"
        previews_dir = ep_dir / "work" / "remotion_previews"
        vault_media = cfg.PROJECT_ROOT / "vault" / "media"
        for b in plan["beats"]:
            b.setdefault("vision_qc_status", "")
            b.setdefault("vision_qc_note", "")
            is_diag = b.get("asset_type") == "motion_diagram" or b.get("media_type") == "motion_diagram"
            preview_png = previews_dir / f"beat_{int(b['beat_index']):03d}.png"
            if is_diag and preview_png.exists():
                b["thumb_filename"] = preview_png.name
                b["thumb_url"] = f"/api/media/episode/{episode_id}/work/remotion_previews/{preview_png.name}?v={int(preview_png.stat().st_mtime)}"
                continue

            src_fname = (b.get("fallback_asset") or b["asset_filename"]) if is_diag else b["asset_filename"]
            src_mtype = ("video" if Path(src_fname).suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"} else "image") if is_diag else b.get("media_type", "image")
            tname = asset_thumb_filename(src_fname, b.get("clip_start_sec"))
            tpath = thumbs_dir / tname
            _ensure_asset_thumbnail(
                vault_media / src_fname,
                src_mtype,
                float(b.get("clip_start_sec") or 0.0),
                tpath,
            )
            if tpath.exists():
                mtime = int(tpath.stat().st_mtime)
                b["thumb_filename"] = tname
                b["thumb_url"] = f"/api/media/episode/{episode_id}/work/thumbs/{tname}?v={mtime}"
            elif src_mtype == "image":
                b["thumb_filename"] = src_fname
                b["thumb_url"] = f"/api/media/vault/{src_fname}"
            else:
                b["thumb_filename"] = tname
                b["thumb_url"] = ""
    pacing_path = ep_dir / "work" / "pacing_report.txt"
    pacing_text = pacing_path.read_text(encoding="utf-8") if pacing_path.exists() else ""

    guardrail_path = ep_dir / "work" / "guardrail_report.json"
    guardrail_report = (
        json.loads(guardrail_path.read_text(encoding="utf-8"))
        if guardrail_path.exists()
        else None
    )
    vqc_path = ep_dir / "work" / "vision_qc_report.json"
    vision_qc_report = (
        json.loads(vqc_path.read_text(encoding="utf-8"))
        if vqc_path.exists()
        else None
    )
    blocked_map = {
        d["filename"]: d.get("reason", "Blocked by guardrail")
        for d in (guardrail_report or {}).get("blocked_details", [])
    }

    vault_assets = list_vault_candidates(episode_id)
    for va in vault_assets:
        fname = va["filename"]
        va["guardrail_blocked"] = fname in blocked_map
        va["guardrail_reason"] = blocked_map.get(fname, "")

    return {
        "episode_id": episode_id,
        "brief": brief.model_dump(),
        "visual_plan": plan,
        "pacing_report": pacing_text,
        "guardrail_report": guardrail_report,
        "vision_qc_report": vision_qc_report,
        "vault_assets": vault_assets,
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
            b.asset_type = meta.media_type
            b.diagram_spec = None
            badge = f"{meta.source_name} · {meta.license}"
            b.source_badge_text = badge
            b.archive_label = badge
            if meta.media_type == "video":
                b.clip_start_sec = 0.0
                b.video_start_sec = 0.0
                chosen_motion = (motion_effect or "static_clip").lower()
                b.motion_effect = chosen_motion
                b.camera_motion = chosen_motion
            else:
                b.clip_start_sec = None
                b.video_start_sec = None
                chosen_motion = (motion_effect or "zoom_in").lower()
                b.motion_effect = chosen_motion
                b.camera_motion = chosen_motion
            updated_beat = b
            break

    if updated_beat is None:
        raise KeyError(f"Beat index {beat_index} not found.")

    plan_path.write_text(plan.model_dump_json(indent=2), encoding="utf-8")
    tname = asset_thumb_filename(updated_beat.asset_filename, updated_beat.clip_start_sec)
    tpath = ep_dir / "work" / "thumbs" / tname
    _ensure_asset_thumbnail(
        asset_path,
        updated_beat.media_type,
        float(updated_beat.clip_start_sec or 0.0),
        tpath,
    )
    res = updated_beat.model_dump()
    if tpath.exists():
        res["thumb_url"] = f"/api/media/episode/{episode_id}/work/thumbs/{tname}?v={int(tpath.stat().st_mtime)}"
    elif updated_beat.media_type == "image":
        res["thumb_url"] = f"/api/media/vault/{updated_beat.asset_filename}"
    else:
        res["thumb_url"] = ""
    return res


def list_studio_assets() -> dict[str, list[dict[str, Any]]]:
    fonts_dir = cfg.PROJECT_ROOT / "assets" / "fonts"
    bgm_dir = cfg.PROJECT_ROOT / "assets" / "bgm"
    ambient_dir = cfg.PROJECT_ROOT / "assets" / "ambient"
    sfx_dir = cfg.PROJECT_ROOT / "assets" / "sfx"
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
    ambient = [
        {"name": p.name, "size_kb": round(p.stat().st_size / 1024, 1)}
        for p in (sorted(ambient_dir.iterdir()) if ambient_dir.exists() else [])
        if p.is_file() and p.suffix.lower() in BGM_EXTS
    ]
    sfx = [
        {"name": p.name, "size_kb": round(p.stat().st_size / 1024, 1)}
        for p in (sorted(sfx_dir.iterdir()) if sfx_dir.exists() else [])
        if p.is_file() and p.suffix.lower() in BGM_EXTS
    ]
    return {"fonts": fonts, "bgm": bgm, "ambient": ambient, "sfx": sfx}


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
    elif category == "ambient":
        if ext not in BGM_EXTS:
            raise ValueError(f"Unsupported audio extension: {ext}")
        dest_dir = cfg.PROJECT_ROOT / "assets" / "ambient"
    elif category == "sfx":
        if ext not in BGM_EXTS:
            raise ValueError(f"Unsupported audio extension: {ext}")
        dest_dir = cfg.PROJECT_ROOT / "assets" / "sfx"
    else:
        raise ValueError(f"Unsupported asset category: {category!r}")

    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = safe_resolve_under(dest_dir, clean_name)
    dest.write_bytes(content)
    return {"name": dest.name, "category": category, "size_kb": round(len(content) / 1024, 1)}
