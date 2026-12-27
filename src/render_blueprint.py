"""2-Phase Render Blueprint builder and synchronizer (work/render_blueprint.json)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Optional

from src.editorial_router import (
    clamp_hud_text,
    resolve_editorial_slot_asset,
    write_manual_assets_manifest,
)
from src.schemas import BriefConfig, VisualPlan

logger = logging.getLogger("src.render_blueprint")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi"}
SFX_EXTS = (".wav", ".mp3", ".m4a", ".ogg", ".flac")


def _resolve_existing_path(episode_dir: Path, raw_path: Optional[str]) -> Optional[Path]:
    if not raw_path:
        return None
    s = str(raw_path).strip()
    if not s or s.startswith("EDITORIAL_PLACEHOLDER:"):
        return None
    p = Path(s)
    if p.is_absolute() and p.exists():
        return p.resolve()
    for base in (episode_dir, episode_dir / "work" / "media", PROJECT_ROOT):
        cand = base / s
        if cand.exists():
            return cand.resolve()
    return None


def _resolve_sfx_exists(episode_dir: Path, cue: str) -> tuple[bool, str]:
    slug = (cue or "").strip()
    expected_rel = f"assets/sfx/{slug}.wav"
    if not slug:
        return False, expected_rel
    for base in (episode_dir / "assets" / "sfx", PROJECT_ROOT / "assets" / "sfx"):
        for ext in SFX_EXTS:
            cand = base / f"{slug}{ext}"
            if cand.exists() and cand.stat().st_size > 0:
                return True, expected_rel
    return False, expected_rel


def _media_kind_from_path(p: Path) -> str:
    return "video" if p.suffix.lower() in VIDEO_EXTS else "image"


def build_render_blueprint(episode_dir: Path) -> Path:
    """Create work/render_blueprint.json from brief.json and visual_plan.json."""
    ep_dir = Path(episode_dir).resolve()
    brief = BriefConfig.model_validate_json((ep_dir / "brief.json").read_text(encoding="utf-8"))
    plan = VisualPlan.model_validate_json((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))

    hero_clips: list[dict[str, Any]] = []
    seen_hero_segs: set[str] = set()
    cutaway_groups: dict[str, dict[str, Any]] = {}
    sfx_groups: dict[str, dict[str, Any]] = {}
    seen_segment_sfx: set[tuple[str, str]] = set()
    bp_beats: list[dict[str, Any]] = []

    for beat in plan.beats:
        vtype = beat.visual_type or beat.asset_type or beat.media_type
        seg_id = beat.segment_id or f"B{beat.beat_index:03d}"
        fn = beat.asset_filename or ""
        is_placeholder = fn.startswith("EDITORIAL_PLACEHOLDER:") or not fn

        beat_sfx_cue: Optional[str] = None
        if beat.sfx_cue:
            cue = beat.sfx_cue.strip()
            seg_cue_key = (seg_id, cue)
            if seg_cue_key not in seen_segment_sfx:
                seen_segment_sfx.add(seg_cue_key)
                beat_sfx_cue = cue
                if cue not in sfx_groups:
                    exists, exp_sfx = _resolve_sfx_exists(ep_dir, cue)
                    sfx_groups[cue] = {
                        "sfx_cue": cue,
                        "expected_path": exp_sfx,
                        "timestamps": [],
                        "exists": exists,
                    }
                ts_val = round(float(beat.start_sec), 3)
                if ts_val not in sfx_groups[cue]["timestamps"]:
                    sfx_groups[cue]["timestamps"].append(ts_val)

        if vtype == "hero_clip":
            found, exp_rel = resolve_editorial_slot_asset(ep_dir, seg_id, "hero_clip")
            if seg_id not in seen_hero_segs:
                seen_hero_segs.add(seg_id)
                hero_clips.append(
                    {
                        "segment_id": seg_id,
                        "expected_path": exp_rel,
                        "target_duration_sec": round(float(beat.duration_sec), 3),
                        "narration": beat.narration_text,
                        "visual_direction": beat.visual_direction or "",
                        "exists": found is not None,
                    }
                )
            if found is not None:
                asset_status = "ready"
                asset_path = str(found.resolve())
                fallback_fn = ""
            elif not is_placeholder and _resolve_existing_path(ep_dir, fn) is not None:
                asset_status = "fallback_stock"
                asset_path = exp_rel
                fallback_fn = fn
            else:
                asset_status = "missing_manual"
                asset_path = exp_rel
                fallback_fn = "" if is_placeholder else fn
        elif vtype == "cutaway_pan":
            found, exp_rel = resolve_editorial_slot_asset(ep_dir, seg_id, "cutaway_pan")
            grp = cutaway_groups.setdefault(
                exp_rel,
                {"segment_ids": [], "expected_path": exp_rel, "exists": found is not None},
            )
            if seg_id not in grp["segment_ids"]:
                grp["segment_ids"].append(seg_id)
            if found is not None:
                grp["exists"] = True
                asset_status = "ready"
                asset_path = str(found.resolve())
                fallback_fn = ""
            elif not is_placeholder and _resolve_existing_path(ep_dir, fn) is not None:
                asset_status = "fallback_stock"
                asset_path = exp_rel
                fallback_fn = fn
            else:
                asset_status = "missing_manual"
                asset_path = exp_rel
                fallback_fn = "" if is_placeholder else fn
        else:
            resolved = _resolve_existing_path(ep_dir, beat.editorial_asset_path or fn)
            if vtype == "minimal_hud_stat" or resolved is not None:
                asset_status = "ready"
            else:
                asset_status = "missing_manual"
            asset_path = str(resolved) if resolved is not None else (beat.editorial_asset_path or fn)
            fallback_fn = "" if is_placeholder else fn

        bp_beats.append(
            {
                "beat_index": beat.beat_index,
                "segment_id": seg_id,
                "chapter": beat.chapter_number,
                "start_sec": round(float(beat.start_sec), 3),
                "end_sec": round(float(beat.end_sec), 3),
                "duration_sec": round(float(beat.duration_sec), 3),
                "narration_text": beat.narration_text,
                "visual_type": vtype,
                "visual_direction": beat.visual_direction or "",
                "asset_status": asset_status,
                "asset_path": asset_path,
                "fallback_stock_filename": fallback_fn,
                "candidate_backups": list(beat.candidate_backups or []),
                "camera_motion": beat.camera_motion or beat.motion_effect,
                "hud_text": beat.hud_text,
                "sfx_cue": beat_sfx_cue,
                "vision_qc_note": beat.vision_qc_note or "",
            }
        )

    sfx_list = list(sfx_groups.values())
    ready_count = sum(1 for b in bp_beats if b["asset_status"] == "ready")
    missing_manual_count = sum(1 for b in bp_beats if b["asset_status"] == "missing_manual")
    missing_sfx_count = sum(1 for s in sfx_list if not s["exists"])

    blueprint = {
        "episode_id": brief.episode_id,
        "narrative_style": brief.narrative_style,
        "title": brief.title,
        "total_duration_sec": round(float(plan.total_duration_sec), 3),
        "summary": {
            "total_beats": len(bp_beats),
            "ready_beats": ready_count,
            "missing_manual_beats": missing_manual_count,
            "missing_sfx_count": missing_sfx_count,
        },
        "manual_assets_checklist": {
            "hero_clips": hero_clips,
            "cutaway_assets": list(cutaway_groups.values()),
            "sfx_files": sfx_list,
        },
        "beats": bp_beats,
    }

    out_path = ep_dir / "work" / "render_blueprint.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(blueprint, indent=2, ensure_ascii=False), encoding="utf-8")
    return out_path


def sync_blueprint_to_visual_plan(episode_dir: Path) -> dict[str, Any]:
    """Apply manual edits & newly placed assets from work/render_blueprint.json into visual_plan.json."""
    ep_dir = Path(episode_dir).resolve()
    bp_path = ep_dir / "work" / "render_blueprint.json"
    vp_path = ep_dir / "visual_plan.json"
    if not bp_path.exists():
        raise FileNotFoundError(f"render_blueprint.json not found at {bp_path}. Run --plan-only first.")
    if not vp_path.exists():
        raise FileNotFoundError(f"visual_plan.json not found at {vp_path}")

    bp_data = json.loads(bp_path.read_text(encoding="utf-8"))
    plan = VisualPlan.model_validate_json(vp_path.read_text(encoding="utf-8"))

    bp_by_idx: dict[int, dict[str, Any]] = {
        int(entry["beat_index"]): entry for entry in (bp_data.get("beats") or []) if "beat_index" in entry
    }

    missing_visuals: list[dict[str, Any]] = []
    missing_sfx: list[dict[str, Any]] = []

    for beat in plan.beats:
        entry = bp_by_idx.get(beat.beat_index)
        if entry is not None:
            if entry.get("visual_type"):
                beat.visual_type = str(entry["visual_type"])
            if "hud_text" in entry:
                raw_hud = entry["hud_text"]
                if raw_hud is None or str(raw_hud).strip() == "":
                    beat.hud_text = None
                else:
                    beat.hud_text = clamp_hud_text(str(raw_hud), max_words=4) or None
                    if beat.hud_text:
                        beat.stat_callout = None
            if entry.get("camera_motion"):
                beat.camera_motion = str(entry["camera_motion"])
                beat.motion_effect = str(entry["camera_motion"])
            if "sfx_cue" in entry:
                cue_val = entry["sfx_cue"]
                beat.sfx_cue = str(cue_val).strip() if cue_val else None

            # 1. Check explicit asset_path or fallback_stock_filename edit from user
            raw_ap = entry.get("asset_path")
            resolved_ap = _resolve_existing_path(ep_dir, raw_ap)
            fb_fn = str(entry.get("fallback_stock_filename") or "").strip()
            resolved_fb = _resolve_existing_path(ep_dir, fb_fn) if fb_fn else None

            ap_changed = resolved_ap is not None and resolved_ap.name != beat.asset_filename
            fb_changed = bool(fb_fn and resolved_fb is not None and fb_fn != beat.asset_filename)

            if ap_changed and resolved_ap is not None:
                kind = _media_kind_from_path(resolved_ap)
                beat.editorial_asset_path = str(resolved_ap)
                beat.asset_filename = resolved_ap.name
                beat.media_type = kind  # type: ignore[assignment]
                beat.asset_type = kind  # type: ignore[assignment]
            elif fb_changed and resolved_fb is not None:
                kind = _media_kind_from_path(resolved_fb)
                beat.editorial_asset_path = None
                beat.asset_filename = resolved_fb.name
                beat.media_type = kind  # type: ignore[assignment]
                beat.asset_type = kind  # type: ignore[assignment]
            elif beat.visual_type not in ("hero_clip", "cutaway_pan") and resolved_fb is not None:
                kind = _media_kind_from_path(resolved_fb)
                beat.editorial_asset_path = None
                beat.asset_filename = resolved_fb.name
                beat.media_type = kind  # type: ignore[assignment]
                beat.asset_type = kind  # type: ignore[assignment]

        # 2. Re-check manual hero/cutaway slots on disk
        if beat.visual_type in ("hero_clip", "cutaway_pan"):
            seg_id = beat.segment_id or f"B{beat.beat_index:03d}"
            found, exp_rel = resolve_editorial_slot_asset(ep_dir, seg_id, beat.visual_type)
            if found is not None:
                kind = _media_kind_from_path(found)
                beat.editorial_asset_path = str(found.resolve())
                beat.asset_filename = found.name
                beat.media_type = kind  # type: ignore[assignment]
                beat.asset_type = kind  # type: ignore[assignment]
            elif not beat.editorial_asset_path or not Path(beat.editorial_asset_path).exists():
                missing_visuals.append(
                    {
                        "segment_id": seg_id,
                        "visual_type": beat.visual_type,
                        "narration": beat.narration_text,
                        "visual_direction": beat.visual_direction or "",
                        "target_duration_sec": beat.duration_sec,
                        "expected_path": exp_rel,
                    }
                )

        # 3. Re-check SFX files on disk
        if beat.sfx_cue:
            exists, exp_sfx = _resolve_sfx_exists(ep_dir, beat.sfx_cue)
            if not exists:
                missing_sfx.append(
                    {
                        "sfx_cue": beat.sfx_cue,
                        "segment_ids": [beat.segment_id or f"B{beat.beat_index:03d}"],
                        "timestamps": [round(float(beat.start_sec), 3)],
                        "expected_path": exp_sfx,
                    }
                )

    vp_path.write_text(plan.model_dump_json(indent=2), encoding="utf-8")
    write_manual_assets_manifest(ep_dir, missing_visuals=missing_visuals, missing_sfx=missing_sfx)
    updated_bp_path = build_render_blueprint(ep_dir)
    return json.loads(updated_bp_path.read_text(encoding="utf-8"))
