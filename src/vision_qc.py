"""Vision LLM Auto-QC & Auto-Swap using 4x3 batch contact sheets and Gemini Vision."""

from __future__ import annotations

import io
import json
import logging
import re
from pathlib import Path
from typing import Any, Callable, Optional

import cv2
from PIL import Image, ImageDraw, ImageOps

from src.cinematic_polish import asset_thumb_filename
from src.fetchers.base import meta_path_for
from src.schemas import AssetMetadata, BriefConfig, VisualBeat, VisualPlan
from studio.gemini_pool import get_pool

logger = logging.getLogger("vision_qc")

BATCH_SIZE = 6
GRID_COLS = 3
CELL_W = 640
CELL_H = 360


def _ensure_thumb_image(
    media_path: Path, media_type: str, keyframe_sec: float, out_thumb: Path
) -> Image.Image:
    """Load or generate a 320x180 RGB thumbnail for contact sheet assembly."""
    if out_thumb.exists() and out_thumb.stat().st_size > 0:
        try:
            with Image.open(out_thumb) as im:
                return im.convert("RGB")
        except Exception:
            pass

    out_thumb.parent.mkdir(parents=True, exist_ok=True)
    if media_path.exists():
        try:
            if media_type == "image":
                with Image.open(media_path) as im:
                    im_rgb = ImageOps.exif_transpose(im).convert("RGB")
                    im_rgb.thumbnail((CELL_W, CELL_H))
                    im_rgb.save(out_thumb, quality=80)
                    return im_rgb
            cap = cv2.VideoCapture(str(media_path))
            try:
                fc = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                if fc >= 4:
                    panels: list[Image.Image] = []
                    for ratio in (0.25, 0.50):
                        idx = min(fc - 1, max(0, int(fc * ratio)))
                        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
                        ok, frame = cap.read()
                        if ok and frame is not None:
                            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                            panels.append(ImageOps.fit(Image.fromarray(rgb), (CELL_W // 2, CELL_H)))
                    if len(panels) == 2:
                        combo = Image.new("RGB", (CELL_W, CELL_H), (16, 18, 22))
                        combo.paste(panels[0], (0, 0))
                        combo.paste(panels[1], (CELL_W // 2, 0))
                        combo.save(out_thumb, quality=80)
                        return combo
                    if len(panels) == 1:
                        im_rgb = ImageOps.fit(panels[0], (CELL_W, CELL_H))
                        im_rgb.save(out_thumb, quality=80)
                        return im_rgb
                fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
                cap.set(cv2.CAP_PROP_POS_FRAMES, int(max(0.0, keyframe_sec) * fps))
                ok, frame = cap.read()
                if ok and frame is not None:
                    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    im_rgb = Image.fromarray(rgb)
                    im_rgb.thumbnail((CELL_W, CELL_H))
                    im_rgb.save(out_thumb, quality=80)
                    return im_rgb
            finally:
                cap.release()
        except Exception:
            pass

    return Image.new("RGB", (CELL_W, CELL_H), (28, 32, 40))


def build_contact_sheet(
    beats_with_images: list[tuple[int, Image.Image]],
    cols: int = GRID_COLS,
    cell_w: int = CELL_W,
    cell_h: int = CELL_H,
) -> bytes:
    """Assemble up to 12 beat thumbnails into a labeled 4x3 JPEG contact sheet."""
    n = max(1, len(beats_with_images))
    rows = (n + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cell_w, rows * cell_h), (16, 18, 22))
    draw = ImageDraw.Draw(sheet)

    for idx, (beat_idx, thumb) in enumerate(beats_with_images):
        r = idx // cols
        c = idx % cols
        x0 = c * cell_w
        y0 = r * cell_h

        fitted = ImageOps.fit(thumb.convert("RGB"), (cell_w, cell_h))
        sheet.paste(fitted, (x0, y0))

        label = f"#{beat_idx:02d}"
        draw.rectangle([(x0 + 4, y0 + 4), (x0 + 68, y0 + 32)], fill=(10, 12, 18))
        draw.text((x0 + 10, y0 + 9), label, fill=(255, 220, 90))

    buf = io.BytesIO()
    sheet.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def parse_vision_qc_response(raw_json: str) -> list[dict[str, Any]]:
    """Parse Gemini Vision JSON array/object into normalized QC verdict dicts."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw_json or "").strip(), flags=re.IGNORECASE)
    data = json.loads(cleaned)
    if isinstance(data, dict):
        items = data.get("results") or data.get("beats") or data.get("items") or []
    elif isinstance(data, list):
        items = data
    else:
        items = []

    out: list[dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict) or "beat_index" not in it:
            continue
        status = str(it.get("status", "pass")).lower().strip()
        if status not in ("pass", "fail"):
            status = "pass"
        out.append(
            {
                "beat_index": int(it["beat_index"]),
                "status": status,
                "reason": str(it.get("reason", "")).strip(),
                "issue_type": str(it.get("issue_type", "ok")).strip(),
            }
        )
    return out


def _build_topic_subject_conflict_rule(brief: BriefConfig) -> str:
    """Derive negative-subject conflict rules from the episode topic so related but wrong machines fail."""
    hay = f"{brief.title} {brief.topic} {brief.era_context}".lower()
    if any(k in hay for k in ("elevator", "elevators", "hoistway")) and "escalator" not in hay:
        return (
            "CRITICAL SUBJECT CONFLICT: This documentary is about SKYSCRAPER ELEVATORS / LIFTS, NOT escalators. "
            "Mark 'fail' (issue_type='off_topic') for ANY photo or video showing escalators, moving walkways, "
            "travolators, or mall/airport stairs, even if indoors or architectural.\n"
        )
    if "escalator" in hay and "elevator" not in hay:
        return (
            "CRITICAL SUBJECT CONFLICT: This documentary is about ESCALATORS, NOT closed elevator cabins or bridges. "
            "Mark 'fail' (issue_type='off_topic') for unrelated bridges, canals, or closed elevator doors.\n"
        )
    return (
        "CRITICAL SUBJECT CONFLICT: Reject visuals depicting a different machine/structure than the topic "
        "(e.g., escalators vs elevators, bridges vs tunnels, trains vs cars).\n"
    )


def evaluate_contact_sheet_with_gemini(
    sheet_bytes: bytes,
    batch_beats: list[VisualBeat],
    brief: BriefConfig,
    vision_caller: Optional[Callable[[str, bytes], str]] = None,
) -> list[dict[str, Any]]:
    """Send 1 contact sheet + beat metadata to Gemini Vision and return QC verdicts."""
    beat_lines = [
        f"- #{b.beat_index:02d} | {b.media_type} | guardrail={brief.visual_guardrail_mode}"
        + (f" | direction: {b.visual_direction[:140]}" if getattr(b, "visual_direction", None) else "")
        + f" | narration: {b.narration_text[:160]}"
        for b in batch_beats
    ]
    strict_human_rule = (
        "2) STRICT GUARDRAIL (objects_only): Mark 'fail' with issue_type='human_detected' if ANY human "
        "figure, crowd/passengers on boats or vehicles, silhouette/shadow of head & shoulders, hands, "
        "distant background workers, face, or portrait poster is visible.\n"
        if brief.visual_guardrail_mode == "objects_only"
        else (
            "2) MODEST GUARDRAIL (halal_modest): Mark 'fail' with issue_type='human_detected' if women, "
            "immodest attire, dancing, alcohol, or musical instruments are visible.\n"
            if brief.visual_guardrail_mode == "halal_modest"
            else "2) Guardrail mode is off.\n"
        )
    )
    prompt = (
        "You are a strict documentary video editor auditing a 3x2 high-res contact sheet of candidate visuals.\n"
        f"Documentary Title: {brief.title}\n"
        f"Documentary Topic: {brief.topic}\n"
        f"Era & Geographic Setting: {brief.era_context}\n"
        "Each cell is labeled with its beat number (#01, #02, etc.) in the top-left corner.\n\n"
        "Evaluate EVERY beat listed below against these 3 rules:\n"
        "1) GEOGRAPHIC, CLIMATE, DIRECTION & TOPIC FIDELITY (off_topic): Mark 'fail' (issue_type='off_topic') if the visual "
        "clearly contradicts the beat's direction/narration OR depicts the wrong region, climate, era, iconic landmark, or non-civil-engineering domain "
        "(e.g. Brooklyn Bridge, Tower Bridge, Venice/Amsterdam tourist canals, snowy Alpine mountains, "
        "Roman/ancient stone aqueducts like Segovia/Pont du Gard/Jerwan when topic is not Roman, "
        "molecules/proteins/biology/cells, astronomy/observatories/black holes/ESO, desert sand dunes, "
        "DIY backyard/PVC pipe demos, disaster rubble/grounded Katrina barges, indoor sinks/washing drums/laundry mangles, "
        "neon-lit night highway/toll bridges, modern shops/stores, apartments, modern European passenger trains, "
        "random insects/butterflies/flora, electronic schematics, or generic 3D stock renders) "
        "when inconsistent with Era & Geographic Setting, even if sharing a generic keyword like 'bridge', 'canal', or 'aqueduct'.\n"
        f"{_build_topic_subject_conflict_rule(brief)}"
        f"{strict_human_rule}"
        "3) VISUAL HYGIENE: Mark 'fail' (issue_type='watermark_or_text' or 'poor_quality') if there is a "
        "prominent stock watermark, permanent title/route text overlay (e.g. 'RUTA DE L\\'AIGUA'), "
        "silent-film intertitle text card, or black-screen logo bumper / pitch-black/corrupted frame.\n\n"
        "Beats in this contact sheet:\n"
        + "\n".join(beat_lines)
        + "\n\nReturn ONLY a JSON array of objects, one per beat:\n"
        '[{"beat_index": 1, "status": "pass"|"fail", "reason": "short explanation", '
        '"issue_type": "ok"|"off_topic"|"human_detected"|"watermark_or_text"|"poor_quality"}]'
    )

    if vision_caller is not None:
        raw = vision_caller(prompt, sheet_bytes)
    else:
        raw = get_pool().generate_vision(
            prompt=prompt,
            image_bytes=sheet_bytes,
            mime_type="image/jpeg",
            system_prompt="You are a visual quality-control auditor. Output strictly valid JSON.",
            temperature=0.1,
            json_mode=True,
        )
    return parse_vision_qc_response(raw)


_PERSISTENT_ISSUE_TYPES = {"human_detected", "watermark_or_text", "poor_quality"}
_ROTATION_MOTIONS = ("zoom_in", "zoom_out", "pan_left", "pan_right", "static_hold")


def _record_persistent_vision_flag(
    asset_filename: str, issue_type: str, vault_dir: Path
) -> None:
    """Persist Vision QC flags (human_detected / watermark_or_text / poor_quality) to .meta.json."""
    if issue_type not in _PERSISTENT_ISSUE_TYPES:
        return
    mpath = meta_path_for(vault_dir / asset_filename)
    if not mpath.exists():
        return
    try:
        data = json.loads(mpath.read_text(encoding="utf-8"))
        flags = list(data.get("vision_flags") or [])
        if issue_type not in flags:
            flags.append(issue_type)
            data["vision_flags"] = flags
        if issue_type == "human_detected":
            data["vision_has_human"] = True
        mpath.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.warning("Failed persisting vision flag to %s: %s", mpath.name, exc)


def _is_asset_meta_blocked(
    meta: AssetMetadata, guardrail_mode: str
) -> bool:
    flags = set(meta.vision_flags or [])
    if flags & {"watermark_or_text", "poor_quality"}:
        return True
    if guardrail_mode == "objects_only" and (meta.vision_has_human or "human_detected" in flags):
        return True
    return False


def _pick_best_backup(
    beat: VisualBeat,
    plan_beats: list[VisualBeat],
    vault_dir: Path,
    session_blacklisted: set[str],
    guardrail_mode: str,
    cooldown_beats: int = 12,
    strict_unique_scenes: bool = True,
) -> Optional[str]:
    """Select best backup: (1) unused anywhere in episode, (2) outside 12-beat cooldown (if allowed)."""
    unused_candidates: list[str] = []
    cooldown_candidates: list[str] = []

    for backup_fn in beat.candidate_backups:
        if backup_fn == beat.asset_filename or backup_fn in session_blacklisted:
            continue
        asset_path = vault_dir / backup_fn
        mpath = meta_path_for(asset_path)
        if not asset_path.exists() or not mpath.exists():
            continue
        try:
            meta = AssetMetadata.model_validate_json(mpath.read_text(encoding="utf-8"))
        except Exception:
            continue
        if _is_asset_meta_blocked(meta, guardrail_mode):
            continue

        other_beats = [b for b in plan_beats if b.beat_index != beat.beat_index and b.asset_filename == backup_fn]
        if not other_beats:
            unused_candidates.append(backup_fn)
        elif not strict_unique_scenes and all(abs(b.beat_index - beat.beat_index) >= cooldown_beats for b in other_beats):
            cooldown_candidates.append(backup_fn)

    if unused_candidates:
        return unused_candidates[0]
    if cooldown_candidates and not strict_unique_scenes:
        return cooldown_candidates[0]
    return None


def _infer_source_key(meta: AssetMetadata, filename: str) -> str:
    src = (meta.source_name or "").lower()
    fn = (filename or "").lower()
    if "wikimedia" in src and ("video" in src or meta.media_type == "video") or fn.startswith("wikivid_"):
        return "wikimedia_video"
    if "nasa" in src or fn.startswith("nasa_"):
        return "nasa"
    if "dvids" in src or fn.startswith("dvids_"):
        return "dvids"
    if "prelinger" in src or "internet archive" in src or fn.startswith("archive_"):
        return "prelinger"
    if "wikimedia" in src or fn.startswith("wikimedia_"):
        return "wikimedia"
    if "pixabay" in src or fn.startswith("pixabay_"):
        return "pixabay"
    if "pexels" in src or fn.startswith("pexels_"):
        return "pexels"
    return src or "other"


def _load_manifest_set(episode_dir: Path, brief: BriefConfig) -> Optional[set[str]]:
    manifests: list[Path] = []
    own_m = episode_dir / "work" / "fetch_manifest.json"
    if own_m.exists():
        manifests.append(own_m)
    if brief.companion_of:
        parent_m = episode_dir.parent / brief.companion_of / "work" / "fetch_manifest.json"
        if parent_m.exists():
            manifests.append(parent_m)
    if not manifests:
        return None
    allowed: set[str] = set()
    for mp in manifests:
        try:
            data = json.loads(mp.read_text(encoding="utf-8"))
            allowed.update(str(x) for x in data.get("assets", []) if str(x).strip())
        except Exception:
            continue
    return allowed


def _pick_vault_fallback(
    beat: VisualBeat,
    plan_beats: list[VisualBeat],
    vault_dir: Path,
    session_blacklisted: set[str],
    guardrail_mode: str,
    cooldown_beats: int = 12,
    allowed_manifest: Optional[set[str]] = None,
    enabled_sources: Optional[set[str]] = None,
    strict_unique_scenes: bool = True,
) -> Optional[str]:
    """Fallback across allowed episode/source assets in vault_dir when candidate_backups are exhausted."""
    if not vault_dir.exists():
        return None
    unused: list[str] = []
    cooldown_ok: list[str] = []
    for mpath in sorted(vault_dir.glob("*.meta.json")):
        try:
            meta = AssetMetadata.model_validate_json(mpath.read_text(encoding="utf-8"))
        except Exception:
            continue
        fn = meta.filename
        if fn == beat.asset_filename or fn in session_blacklisted:
            continue
        if allowed_manifest is not None and fn not in allowed_manifest:
            continue
        if enabled_sources and _infer_source_key(meta, fn) not in enabled_sources:
            continue
        if not (vault_dir / fn).exists() or _is_asset_meta_blocked(meta, guardrail_mode):
            continue
        other_beats = [b for b in plan_beats if b.beat_index != beat.beat_index and b.asset_filename == fn]
        if not other_beats:
            unused.append(fn)
        elif not strict_unique_scenes and all(abs(b.beat_index - beat.beat_index) >= cooldown_beats for b in other_beats):
            cooldown_ok.append(fn)
    if unused:
        return unused[0]
    if cooldown_ok and not strict_unique_scenes:
        return cooldown_ok[0]
    return None


def _apply_swap_to_beat(
    beat: VisualBeat,
    new_fn: str,
    vault_dir: Path,
    reason: str,
    plan_beats: list[VisualBeat],
) -> bool:
    asset_path = vault_dir / new_fn
    if not asset_path.exists():
        return False
    mpath = meta_path_for(asset_path)
    if not mpath.exists():
        return False
    meta = AssetMetadata.model_validate_json(mpath.read_text(encoding="utf-8"))
    old_fn = beat.asset_filename
    beat.asset_filename = meta.filename
    beat.media_type = meta.media_type
    badge = f"{meta.source_name} · {meta.license}"
    beat.source_badge_text = badge
    beat.archive_label = badge
    if meta.media_type == "video":
        beat.clip_start_sec = 0.0
        beat.video_start_sec = 0.0
        beat.motion_effect = "static_clip"
        beat.camera_motion = "static_clip"
    else:
        beat.clip_start_sec = None
        beat.video_start_sec = None
        prior_motions = {
            (b.camera_motion or "").lower()
            for b in plan_beats
            if b.beat_index != beat.beat_index and b.asset_filename == new_fn
        }
        chosen_cam = next((m for m in _ROTATION_MOTIONS if m not in prior_motions), "zoom_in")
        beat.camera_motion = chosen_cam
        beat.motion_effect = chosen_cam if chosen_cam in ("pan_left", "pan_right") else "ken_burns_in"
    beat.vision_qc_status = "auto_swapped"
    beat.vision_qc_note = f"Swapped {old_fn} -> {new_fn}: {reason}"
    return True


def run_vision_qc_and_autoswap(
    plan: VisualPlan,
    brief: BriefConfig,
    vault_dir: Path,
    episode_dir: Path,
    vision_caller: Optional[Callable[[str, bytes], str]] = None,
) -> dict[str, Any]:
    """Run batch contact-sheet Vision QC and auto-swap failing beats using candidate_backups."""
    thumbs_dir = episode_dir / "work" / "thumbs"
    checked = 0
    flagged = 0
    auto_swapped = 0
    details: list[dict[str, Any]] = []
    swapped_beats: list[VisualBeat] = []
    session_blacklisted: set[str] = set()

    allowed_manifest = _load_manifest_set(episode_dir, brief)
    enabled_sources = {
        ("prelinger" if s.strip().lower() == "archive" else s.strip().lower())
        for s in (brief.sources_enabled or [])
        if s.strip()
    } or None

    def _audit_batch(batch: list[VisualBeat]) -> dict[int, dict[str, Any]]:
        imgs: list[tuple[int, Image.Image]] = []
        for b in batch:
            tname = asset_thumb_filename(b.asset_filename, b.clip_start_sec)
            im = _ensure_thumb_image(
                vault_dir / b.asset_filename,
                b.media_type,
                float(b.clip_start_sec or 0.0),
                thumbs_dir / tname,
            )
            imgs.append((b.beat_index, im))
        sheet_bytes = build_contact_sheet(imgs)
        verdicts = evaluate_contact_sheet_with_gemini(
            sheet_bytes, batch, brief, vision_caller=vision_caller
        )
        return {v["beat_index"]: v for v in verdicts}

    for start in range(0, len(plan.beats), BATCH_SIZE):
        batch = plan.beats[start : start + BATCH_SIZE]
        try:
            v_map = _audit_batch(batch)
        except Exception as exc:
            logger.warning("Vision QC batch %d failed (%s); preserving existing visual plan.", start // BATCH_SIZE + 1, exc)
            continue

        for beat in batch:
            checked += 1
            v = v_map.get(beat.beat_index)
            if not v or v["status"] == "pass":
                beat.vision_qc_status = "pass"
                beat.vision_qc_note = (v or {}).get("reason", "")
                continue

            flagged += 1
            issue_type = v.get("issue_type", "off_topic")
            # Always add any rejected asset (off_topic, watermark_or_text, human_detected, etc.) to episode session_blacklisted
            session_blacklisted.add(beat.asset_filename)
            if issue_type in _PERSISTENT_ISSUE_TYPES:
                _record_persistent_vision_flag(beat.asset_filename, issue_type, vault_dir)

            reason = f"{issue_type}: {v['reason']}".strip(": ")
            strict_unique = bool(getattr(brief, "strict_unique_scenes", True))
            best_backup = _pick_best_backup(
                beat,
                plan.beats,
                vault_dir,
                session_blacklisted,
                brief.visual_guardrail_mode,
                strict_unique_scenes=strict_unique,
            ) or _pick_vault_fallback(
                beat,
                plan.beats,
                vault_dir,
                session_blacklisted,
                brief.visual_guardrail_mode,
                allowed_manifest=allowed_manifest,
                enabled_sources=enabled_sources,
                strict_unique_scenes=strict_unique,
            )
            swapped_ok = False
            if best_backup and _apply_swap_to_beat(beat, best_backup, vault_dir, reason, plan.beats):
                swapped_ok = True
                auto_swapped += 1
                swapped_beats.append(beat)

            if not swapped_ok:
                beat.vision_qc_status = "flagged"
                beat.vision_qc_note = reason

            details.append(
                {
                    "beat_index": beat.beat_index,
                    "issue_type": issue_type,
                    "reason": v["reason"],
                    "action": beat.vision_qc_status,
                    "final_asset": beat.asset_filename,
                }
            )

    # Optional retry pass on newly swapped beats; if retry still fails, swap to next backup
    if brief.vision_qc_max_retries >= 1 and swapped_beats:
        for start in range(0, len(swapped_beats), BATCH_SIZE):
            sub_batch = swapped_beats[start : start + BATCH_SIZE]
            try:
                v_map2 = _audit_batch(sub_batch)
                for b in sub_batch:
                    v2 = v_map2.get(b.beat_index)
                    if v2 and v2["status"] == "pass":
                        b.vision_qc_note = f"{b.vision_qc_note} (re-verified)"
                    elif v2 and v2["status"] == "fail":
                        it2 = v2.get("issue_type", "off_topic")
                        session_blacklisted.add(b.asset_filename)
                        if it2 in _PERSISTENT_ISSUE_TYPES:
                            _record_persistent_vision_flag(b.asset_filename, it2, vault_dir)
                        strict_unique = bool(getattr(brief, "strict_unique_scenes", True))
                        next_backup = _pick_best_backup(
                            b,
                            plan.beats,
                            vault_dir,
                            session_blacklisted,
                            brief.visual_guardrail_mode,
                            strict_unique_scenes=strict_unique,
                        ) or _pick_vault_fallback(
                            b,
                            plan.beats,
                            vault_dir,
                            session_blacklisted,
                            brief.visual_guardrail_mode,
                            allowed_manifest=allowed_manifest,
                            enabled_sources=enabled_sources,
                            strict_unique_scenes=strict_unique,
                        )
                        if next_backup and _apply_swap_to_beat(
                            b, next_backup, vault_dir, f"Retry ({it2}): {v2['reason']}", plan.beats
                        ):
                            b.vision_qc_note = f"{b.vision_qc_note} (fallback-swapped)"
                        else:
                            b.vision_qc_status = "flagged"
                            b.vision_qc_note = f"Retry failed ({it2}): {v2['reason']}"
            except Exception as exc:
                logger.warning("Vision QC retry pass failed (%s); keeping swapped assets.", exc)

    # Final sweep: guarantee zero session_blacklisted assets remain as final_asset if any clean fallback exists
    for b in plan.beats:
        if b.asset_filename in session_blacklisted:
            strict_unique = bool(getattr(brief, "strict_unique_scenes", True))
            clean_fb = _pick_best_backup(
                b,
                plan.beats,
                vault_dir,
                session_blacklisted,
                brief.visual_guardrail_mode,
                strict_unique_scenes=strict_unique,
            ) or _pick_vault_fallback(
                b,
                plan.beats,
                vault_dir,
                session_blacklisted,
                brief.visual_guardrail_mode,
                allowed_manifest=allowed_manifest,
                enabled_sources=enabled_sources,
                strict_unique_scenes=strict_unique,
            )
            if clean_fb:
                _apply_swap_to_beat(b, clean_fb, vault_dir, "Final blacklist sweep", plan.beats)
            else:
                b.vision_qc_status = "flagged"

    report = {
        "episode_id": brief.episode_id,
        "guardrail_mode": brief.visual_guardrail_mode,
        "checked": checked,
        "flagged": flagged,
        "auto_swapped": auto_swapped,
        "session_blacklisted": sorted(session_blacklisted),
        "rejected_assets": sorted(session_blacklisted),
        "details": details,
    }
    report_path = episode_dir / "work" / "vision_qc_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
