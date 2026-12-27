"""Stage 03: Render each visual_plan.json beat to uniform 30fps MP4 clips (16:9 or 9:16) with Auto-Polish."""

from __future__ import annotations

import argparse
import concurrent.futures
import gc
import hashlib
import json
import logging
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageOps

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.cinematic_polish import (
    ensure_soft_vignette_overlay,
    get_color_grade_vf,
    render_chapter_title_card_png,
    render_stat_callout_png,
    trim_scan_border,
)
from src.diagram_planner import generate_diagram_spec, review_diagram_still_with_vision_qc
from src.editorial_router import (
    choose_cutaway_motion,
    is_editorial_mode,
    render_cutaway_pan_clip,
    render_editorial_hud_badge_png,
    render_editorial_placeholder_png,
    render_minimal_hud_stat_png,
    render_static_editorial_card_clip,
)
from src.ffmpeg_utils import (
    detect_best_h264_encoder,
    inject_ffmpeg_low_cpu_args,
    is_low_cpu_mode,
    run_ffmpeg_with_hw_fallback,
    subprocess_low_cpu_kwargs,
)
from src.overlay_builder import (
    build_archive_badge,
    build_chapter_lower_third,
    render_hook_headline_png,
    resolve_canvas_size,
)
from src.parallax_25d import apply_hero_25d_parallax_frame, build_foreground_depth_mask
from src.remotion_renderer import (
    render_motion_diagram,
    render_motion_diagrams_batch,
    render_motion_still,
)
from src.schemas import BriefConfig, VisualPlan

Image.MAX_IMAGE_PIXELS = None

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("03_compose_beats")

VAULT_MEDIA_DIR = PROJECT_ROOT / "vault" / "media"


def _resolve_episode_media_file(episode_dir: Path, filename: str, companion_of: str | None = None) -> Path:
    ep_path = episode_dir / "work" / "media" / filename
    if ep_path.exists():
        return ep_path
    if companion_of:
        par_path = episode_dir.parent / companion_of / "work" / "media" / filename
        if par_path.exists():
            return par_path
    return VAULT_MEDIA_DIR / filename
FPS = 30


def _resolve_max_workers() -> int:
    """Resolve safe parallel FFmpeg worker count (default min(3, cpu_count), or 1 in low-CPU mode)."""
    default_workers = 1 if is_low_cpu_mode() else min(3, os.cpu_count() or 2)
    raw = os.environ.get("VIDEOGEN_WORKERS", "").strip()
    if not raw:
        return default_workers
    try:
        parsed = int(raw)
        return max(1, min(parsed, os.cpu_count() or parsed))
    except ValueError:
        return default_workers


MAX_WORKERS = _resolve_max_workers()


@dataclass
class BeatRenderTask:
    beat_index: int
    n_frames: int
    width: int
    height: int
    media_path: Path
    media_type: str
    camera_motion: str
    clip_start_sec: float
    badge_png: Path | None
    lower_third_png: Path | None
    title_card_png: Path | None
    stat_callout_png: Path | None
    stat_start_s: float
    stat_dur_s: float
    color_grade_preset: str
    out_mp4: Path
    prevent_pillarbox: bool = True
    portrait_framing: str = "smart_crop_pan"
    diagram_spec: dict[str, Any] | None = None
    canvas_format: str = "landscape"
    fallback_media_path: Path | None = None
    fallback_media_type: str | None = None
    enable_vision_qc: bool = False
    topic_context: str = ""
    narration_text: str = ""
    portrait_motion_style: str | None = None
    vignette_png: Path | None = None
    use_hero_parallax: bool = False
    encoder: str = "auto"
    draft: bool = False
    content_hash: str = ""
    hash_path: Path | None = None
    hook_headline_png: Path | None = None
    visual_type: str | None = None
    visual_direction: str = ""
    segment_id: str | None = None
    hud_text: str | None = None
    editorial_hud_badge_png: Path | None = None


def compute_beat_content_hash(
    beat: Any,
    media_path: Path | None,
    width: int,
    height: int,
    color_grade: str,
    show_badge: bool,
    show_lower: bool,
    ch_style: str,
    vignette_enabled: bool,
    draft: bool,
) -> str:
    """Compute deterministic SHA-256 fingerprint for beat inputs to enable content-hash caching."""
    asset_stat: dict[str, Any] = {}
    if media_path is not None and media_path.exists() and media_path.is_file():
        st = media_path.stat()
        asset_stat = {"size": st.st_size, "mtime_ns": st.st_mtime_ns}
    payload = {
        "diagram_spec": getattr(beat, "diagram_spec", None),
        "asset_filename": getattr(beat, "asset_filename", ""),
        "asset_stat": asset_stat,
        "duration_sec": round(float(getattr(beat, "duration_sec", 0.0)), 4),
        "motion_effect": getattr(beat, "motion_effect", ""),
        "camera_motion": getattr(beat, "camera_motion", ""),
        "stat_callout": getattr(beat, "stat_callout", None),
        "visual_type": getattr(beat, "visual_type", None),
        "hud_text": getattr(beat, "hud_text", None),
        "width": width,
        "height": height,
        "color_grade": color_grade,
        "show_badge": show_badge,
        "show_lower": show_lower,
        "ch_style": ch_style,
        "vignette_enabled": vignette_enabled,
        "draft": draft,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _is_hash_cache_hit(hash_path: Path, expected_hash: str) -> bool:
    """Return True if hash_path matches expected_hash (or if legacy clip has no hash file)."""
    if not hash_path.exists():
        return True
    try:
        data = json.loads(hash_path.read_text(encoding="utf-8"))
        return data.get("sha256") == expected_hash
    except Exception:
        return False


def _write_beat_hash(hash_path: Path | None, beat_index: int, content_hash: str) -> None:
    if hash_path is None or not content_hash:
        return
    hash_path.parent.mkdir(parents=True, exist_ok=True)
    hash_path.write_text(
        json.dumps({"beat_index": beat_index, "sha256": content_hash}, indent=2),
        encoding="utf-8",
    )


PORTRAIT_MOTION_STYLES = ("zoom_in", "pull_back", "snap_punch", "pan_horizontal")


def assign_portrait_motion_styles(
    beats: list[Any],
    max_pan_ratio: float = 0.25,
) -> dict[int, str]:
    """Deterministically assign 4 dynamic portrait motion styles to photo beats.

    Rules:
    - Never repeat the same style on two consecutive photo beats.
    - 'snap_punch' is only used on beats >= 2.4s.
    - 'pan_horizontal' is capped at <= max_pan_ratio (default 25%) of photo beats.
    """
    photo_beats: list[Any] = []
    for b in beats:
        is_diag = (
            getattr(b, "asset_type", None) == "motion_diagram"
            or getattr(b, "media_type", None) == "motion_diagram"
        )
        if not is_diag and getattr(b, "media_type", "") == "image":
            photo_beats.append(b)

    total_photos = len(photo_beats)
    if total_photos == 0:
        return {}

    max_pan_count = int(total_photos * max_pan_ratio)
    pan_used = 0
    prev_style: str | None = None
    assigned: dict[int, str] = {}

    for pos, beat in enumerate(photo_beats):
        b_idx = int(getattr(beat, "beat_index", pos + 1))
        dur = float(getattr(beat, "duration_sec", 0.0) or 0.0)
        start_offset = (b_idx - 1) % len(PORTRAIT_MOTION_STYLES)
        ordered = [
            PORTRAIT_MOTION_STYLES[(start_offset + k) % len(PORTRAIT_MOTION_STYLES)]
            for k in range(len(PORTRAIT_MOTION_STYLES))
        ]
        chosen: str | None = None
        for st in ordered:
            if st == prev_style:
                continue
            if st == "snap_punch" and dur < 2.4:
                continue
            if st == "pan_horizontal" and pan_used >= max_pan_count:
                continue
            chosen = st
            break

        if chosen is None:
            chosen = "pull_back" if prev_style == "zoom_in" else "zoom_in"

        if chosen == "pan_horizontal":
            pan_used += 1
        prev_style = chosen
        assigned[b_idx] = chosen

    return assigned


def _probe_video_info(video_path: Path) -> tuple[float, int, int, int]:
    """Return (duration_sec, nb_frames, width, height) for a video file."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "format=duration:stream=width,height,nb_frames",
        "-of",
        "default=noprint_wrappers=1:nokey=0",
        str(video_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, **subprocess_low_cpu_kwargs())
    if res.returncode != 0:
        return 0.0, 0, 0, 0
    duration, nb_frames, w, h = 0.0, 0, 0, 0
    for ln in res.stdout.splitlines():
        if "=" not in ln:
            continue
        k, v = ln.strip().split("=", 1)
        if k == "duration" and v != "N/A":
            duration = float(v)
        elif k == "nb_frames" and v.isdigit():
            nb_frames = int(v)
        elif k == "width" and v.isdigit():
            w = int(v)
        elif k == "height" and v.isdigit():
            h = int(v)
    return duration, nb_frames, w, h


def _is_clip_valid(mp4_path: Path, expected_frames: int, width: int, height: int) -> bool:
    if not mp4_path.exists() or mp4_path.stat().st_size < 10_000:
        return False
    dur, nb_frames, w, h = _probe_video_info(mp4_path)
    if w != width or h != height:
        return False
    if nb_frames > 0:
        return abs(nb_frames - expected_frames) <= 1
    expected_dur = expected_frames / FPS
    return abs(dur - expected_dur) <= 0.1


def _build_vignette_mask(w: int, h: int) -> np.ndarray:
    xs = np.linspace(-1.0, 1.0, w, dtype=np.float32)
    ys = np.linspace(-1.0, 1.0, h, dtype=np.float32)
    xv, yv = np.meshgrid(xs, ys)
    dist2 = xv * xv + yv * yv
    mask = np.clip(1.0 - 0.18 * dist2, 0.72, 1.0)
    return mask[:, :, np.newaxis]


def _load_rgba_overlay(
    png_path: Path,
) -> tuple[int, int, int, int, np.ndarray, np.ndarray, np.ndarray, np.ndarray] | None:
    """Load RGBA PNG and crop to non-zero alpha bounding box using uint16 fixed-point buffers."""
    with Image.open(png_path) as im:
        rgba = np.array(im.convert("RGBA"), dtype=np.uint8)
    alpha_u8 = rgba[:, :, 3]
    ys, xs = np.nonzero(alpha_u8 > 0)
    if ys.size == 0 or xs.size == 0:
        return None
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    roi = rgba[y0:y1, x0:x1]
    bgr_u16 = roi[:, :, [2, 1, 0]].astype(np.uint16)
    alpha_256 = ((roi[:, :, 3:4].astype(np.uint16) * 256) // 255)
    inv_alpha_256 = 256 - alpha_256
    premul_u16 = bgr_u16 * alpha_256
    return y0, y1, x0, x1, bgr_u16, alpha_256, inv_alpha_256, premul_u16


def _blend_overlay_roi_inplace(
    frame: np.ndarray,
    overlay: tuple[int, int, int, int, np.ndarray, np.ndarray, np.ndarray, np.ndarray],
    weight: float = 1.0,
) -> None:
    """Alpha-blend an overlay ROI in-place onto a uint8 BGR frame without float32 allocations."""
    y0, y1, x0, x1, bgr_u16, alpha_256, inv_alpha_256, premul_u16 = overlay
    roi_u16 = frame[y0:y1, x0:x1].astype(np.uint16)
    if weight >= 0.9999:
        roi_u16 *= inv_alpha_256
        roi_u16 += premul_u16
    else:
        w_int = max(0, min(256, int(round(weight * 256))))
        eff_a = (alpha_256 * w_int) >> 8
        roi_u16 *= (256 - eff_a)
        roi_u16 += bgr_u16 * eff_a
    roi_u16 >>= 8
    np.clip(roi_u16, 0, 255, out=roi_u16)
    frame[y0:y1, x0:x1] = roi_u16.astype(np.uint8)


def _alpha_window(frame_idx: int, start_f: int, end_f: int, fade_in_f: int, fade_out_f: int) -> float:
    if frame_idx < start_f or frame_idx >= end_f:
        return 0.0
    if fade_in_f > 0 and (frame_idx - start_f) < fade_in_f:
        return (frame_idx - start_f + 1) / fade_in_f
    if fade_out_f > 0 and (end_f - frame_idx) <= fade_out_f:
        return max(0.0, (end_f - frame_idx) / fade_out_f)
    return 1.0


def _prepare_photo_canvas(
    img_path: Path,
    width: int,
    height: int,
    apply_default_vignette: bool = True,
    prevent_pillarbox: bool = True,
    portrait_framing: str = "smart_crop_pan",
) -> np.ndarray:
    with Image.open(img_path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        rgb = np.array(im)
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    if prevent_pillarbox:
        bgr = trim_scan_border(bgr)
    ih, iw = bgr.shape[:2]
    media_aspect = iw / max(1, ih)

    scale_cover = max(width / iw, height / ih)
    cw, ch = int(round(iw * scale_cover)), int(round(ih * scale_cover))
    cover = cv2.resize(bgr, (cw, ch), interpolation=cv2.INTER_LANCZOS4)
    x0 = max(0, (cw - width) // 2)
    # Bias vertical crop slightly toward upper-third on landscape cover to preserve subjects/heads
    y0 = max(0, (ch - height) // 3) if (prevent_pillarbox and width > height) else max(0, (ch - height) // 2)
    bg = cover[y0 : y0 + height, x0 : x0 + width].copy()

    if prevent_pillarbox and width > height:
        # Full-bleed cover/fill on landscape canvas (zero black/blurred pillarbox bars)
        canvas = bg
    elif height > width and portrait_framing == "smart_crop_pan":
        # Hard 100% full-bleed 9:16 cover for portrait smart_crop_pan (0 letterbox bars for any aspect ratio)
        canvas = bg
    else:
        bg = cv2.GaussianBlur(bg, (65, 65), 0)
        bg = (bg.astype(np.float32) * 0.36).astype(np.uint8)

        scale_fit = min(width / iw, height / ih)
        fw, fh = int(round(iw * scale_fit)), int(round(ih * scale_fit))
        fg = cv2.resize(bgr, (fw, fh), interpolation=cv2.INTER_LANCZOS4)
        fx = (width - fw) // 2
        fy = (height - fh) // 2
        bg[fy : fy + fh, fx : fx + fw] = fg
        canvas = bg

    if apply_default_vignette:
        vignette = _build_vignette_mask(width, height)
        return np.clip(canvas.astype(np.float32) * vignette, 0, 255).astype(np.uint8)
    return canvas


def _prepare_portrait_cover_strip(
    img_path: Path,
    width: int,
    height: int,
    prevent_pillarbox: bool = True,
) -> np.ndarray:
    """Scale any image to full-bleed 1.05x cover height/width for smooth 9:16 horizontal pan."""
    with Image.open(img_path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        rgb = np.array(im)
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    if prevent_pillarbox:
        bgr = trim_scan_border(bgr)
    ih, iw = bgr.shape[:2]
    scale_cover = max(width / max(1, iw), height / max(1, ih)) * 1.05
    cw = max(width, int(round(iw * scale_cover)))
    ch = max(height, int(round(ih * scale_cover)))
    resized = cv2.resize(bgr, (cw, ch), interpolation=cv2.INTER_LANCZOS4)
    y0 = max(0, (ch - height) // 2)
    return resized[y0 : y0 + height, :].copy()


def _render_photo_beat(task: BeatRenderTask) -> None:
    w, h = task.width, task.height
    grade_vf = get_color_grade_vf(task.color_grade_preset)
    is_portrait_pan = h > w and task.portrait_framing == "smart_crop_pan"
    portrait_strip = (
        _prepare_portrait_cover_strip(
            task.media_path, w, h, prevent_pillarbox=task.prevent_pillarbox
        )
        if is_portrait_pan
        else None
    )
    base_bgr = (
        portrait_strip
        if portrait_strip is not None
        else _prepare_photo_canvas(
            task.media_path,
            w,
            h,
            apply_default_vignette=(not grade_vf),
            prevent_pillarbox=task.prevent_pillarbox,
            portrait_framing=task.portrait_framing,
        )
    )
    vignette_mask = _build_vignette_mask(w, h) if (is_portrait_pan and not grade_vf) else None
    portrait_style = (task.portrait_motion_style or "pan_horizontal") if is_portrait_pan else None
    portrait_center_crop = None
    if is_portrait_pan and portrait_strip is not None and portrait_style != "pan_horizontal":
        x_c = max(0, (portrait_strip.shape[1] - w) // 2)
        portrait_center_crop = portrait_strip[:, x_c : x_c + w].copy()

    badge_ov = _load_rgba_overlay(task.badge_png) if (task.badge_png and task.badge_png.exists()) else None
    ed_hud_ov = (
        _load_rgba_overlay(task.editorial_hud_badge_png)
        if (task.editorial_hud_badge_png and task.editorial_hud_badge_png.exists())
        else None
    )
    lower_ov = _load_rgba_overlay(task.lower_third_png) if (task.lower_third_png and task.lower_third_png.exists()) else None
    card_ov = _load_rgba_overlay(task.title_card_png) if (task.title_card_png and task.title_card_png.exists()) else None
    stat_ov = _load_rgba_overlay(task.stat_callout_png) if (task.stat_callout_png and task.stat_callout_png.exists()) else None
    hook_ov = _load_rgba_overlay(task.hook_headline_png) if (task.hook_headline_png and task.hook_headline_png.exists()) else None
    vig_ov = _load_rgba_overlay(task.vignette_png) if (task.vignette_png and task.vignette_png.exists()) else None
    fg_parallax_mask = build_foreground_depth_mask(h, w) if (task.use_hero_parallax and not is_portrait_pan) else None

    enc = detect_best_h264_encoder(preferred=task.encoder, draft=task.draft)
    try:
        _render_photo_beat_with_encoder(task, enc, w, h, is_portrait_pan, portrait_strip, portrait_style, portrait_center_crop, base_bgr, vignette_mask, badge_ov, lower_ov, card_ov, stat_ov, hook_ov, vig_ov, fg_parallax_mask, grade_vf, ed_hud_ov=ed_hud_ov)
    except (BrokenPipeError, OSError, RuntimeError) as exc:
        if enc.get("is_hardware"):
            logger.warning(
                "Hardware encoder %s failed on photo beat %d (%s); falling back to CPU libx264.",
                enc.get("codec"),
                task.beat_index,
                exc,
            )
            cpu_enc = detect_best_h264_encoder(preferred="cpu", draft=task.draft)
            _render_photo_beat_with_encoder(task, cpu_enc, w, h, is_portrait_pan, portrait_strip, portrait_style, portrait_center_crop, base_bgr, vignette_mask, badge_ov, lower_ov, card_ov, stat_ov, hook_ov, vig_ov, fg_parallax_mask, grade_vf, ed_hud_ov=ed_hud_ov)
        else:
            raise


def _render_photo_beat_with_encoder(
    task: BeatRenderTask,
    enc: dict[str, Any],
    w: int,
    h: int,
    is_portrait_pan: bool,
    portrait_strip: Any,
    portrait_style: str | None,
    portrait_center_crop: Any,
    base_bgr: Any,
    vignette_mask: Any,
    badge_ov: Any,
    lower_ov: Any,
    card_ov: Any,
    stat_ov: Any,
    hook_ov: Any,
    vig_ov: Any,
    fg_parallax_mask: Any,
    grade_vf: str | None,
    ed_hud_ov: Any = None,
) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{w}x{h}",
        "-r",
        str(FPS),
        "-i",
        "-",
    ]
    if grade_vf:
        cmd.extend(["-vf", grade_vf])
    cmd.extend(
        [
            "-frames:v",
            str(task.n_frames),
            *enc["encode_args"],
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-an",
            str(task.out_mp4),
        ]
    )

    cmd = inject_ffmpeg_low_cpu_args(cmd)
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        **subprocess_low_cpu_kwargs(),
    )
    assert proc.stdin is not None

    cx, cy = w / 2.0, h / 2.0
    lower_max_f = 4 * FPS
    card_max_f = min(task.n_frames, int(round(2.7 * FPS)))
    stat_start_f = int(round(task.stat_start_s * FPS))
    stat_end_f = min(task.n_frames, stat_start_f + int(round(task.stat_dur_s * FPS)))

    try:
        for i in range(task.n_frames):
            t = i / max(1, task.n_frames - 1)
            ease = t * t * (3.0 - 2.0 * t)
            cm = task.camera_motion

            if cm in ("zoom_in", "ken_burns_in"):
                scale = 1.0 + 0.08 * ease
                tx, ty = 0.0, 0.0
            elif cm in ("zoom_out", "ken_burns_out"):
                scale = 1.08 - 0.08 * ease
                tx, ty = 0.0, 0.0
            elif cm == "pan_left":
                scale = 1.08
                tx, ty = 42.0 - 84.0 * ease, 0.0
            elif cm == "pan_right":
                scale = 1.08
                tx, ty = -42.0 + 84.0 * ease, 0.0
            elif cm == "static_hold":
                scale = 1.0 + 0.015 * ease
                tx, ty = 0.0, 0.0
            else:
                scale = 1.0 + 0.06 * ease
                tx, ty = 0.0, 0.0

            if is_portrait_pan and portrait_strip is not None:
                if portrait_style == "pan_horizontal" or portrait_center_crop is None:
                    max_x = max(0, portrait_strip.shape[1] - w)
                    pan_rtl = (task.camera_motion == "pan_left") or (
                        task.beat_index % 2 == 1 and task.camera_motion != "pan_right"
                    )
                    x_off = (max_x * (1.0 - ease)) if pan_rtl else (max_x * ease)
                    M = np.array(
                        [
                            [1.0, 0.0, -x_off],
                            [0.0, 1.0, 0.0],
                        ],
                        dtype=np.float32,
                    )
                    frame = cv2.warpAffine(
                        portrait_strip,
                        M,
                        (w, h),
                        flags=cv2.INTER_LINEAR,
                        borderMode=cv2.BORDER_REFLECT_101,
                    )
                else:
                    if portrait_style == "zoom_in":
                        p_scale = 1.02 + 0.16 * ease
                    elif portrait_style == "pull_back":
                        p_scale = 1.22 - 0.19 * ease
                    elif portrait_style == "snap_punch":
                        half_f = max(1, task.n_frames // 2)
                        if i < half_f:
                            t_half = i / max(1, half_f - 1)
                            p_scale = 1.04 + 0.015 * t_half
                        else:
                            t_half2 = (i - half_f) / max(1, task.n_frames - half_f - 1)
                            p_scale = 1.30 + 0.015 * t_half2
                    else:
                        p_scale = 1.02 + 0.16 * ease
                    M = np.array(
                        [
                            [p_scale, 0.0, (1.0 - p_scale) * cx],
                            [0.0, p_scale, (1.0 - p_scale) * cy],
                        ],
                        dtype=np.float32,
                    )
                    frame = cv2.warpAffine(
                        portrait_center_crop,
                        M,
                        (w, h),
                        flags=cv2.INTER_LINEAR,
                        borderMode=cv2.BORDER_REFLECT_101,
                    )
                if vignette_mask is not None:
                    frame = np.clip(frame.astype(np.float32) * vignette_mask, 0, 255).astype(np.uint8)
            elif task.use_hero_parallax:
                frame = apply_hero_25d_parallax_frame(
                    base_bgr,
                    t,
                    w,
                    h,
                    motion_mode=task.camera_motion or "zoom_in",
                    fg_mask=fg_parallax_mask,
                )
            else:
                M = np.array(
                    [
                        [scale, 0.0, (1.0 - scale) * cx + tx],
                        [0.0, scale, (1.0 - scale) * cy + ty],
                    ],
                    dtype=np.float32,
                )
                frame = cv2.warpAffine(
                    base_bgr,
                    M,
                    (w, h),
                    flags=cv2.INTER_LINEAR,
                    borderMode=cv2.BORDER_REFLECT_101,
                )

            if vig_ov is not None:
                _blend_overlay_roi_inplace(frame, vig_ov)
            if badge_ov is not None:
                _blend_overlay_roi_inplace(frame, badge_ov)
            if ed_hud_ov is not None:
                _blend_overlay_roi_inplace(frame, ed_hud_ov)
            if lower_ov is not None and i < lower_max_f:
                _blend_overlay_roi_inplace(frame, lower_ov)
            if card_ov is not None:
                cw = _alpha_window(i, 0, card_max_f, fade_in_f=11, fade_out_f=14)
                if cw > 0.0:
                    _blend_overlay_roi_inplace(frame, card_ov, weight=cw)
            if stat_ov is not None:
                sw = _alpha_window(i, stat_start_f, stat_end_f, fade_in_f=6, fade_out_f=8)
                if sw > 0.0:
                    _blend_overlay_roi_inplace(frame, stat_ov, weight=sw)
            if hook_ov is not None:
                hook_max_f = min(task.n_frames, int(round(2.8 * FPS)))
                if i < hook_max_f:
                    hw = _alpha_window(i, 0, hook_max_f, fade_in_f=0, fade_out_f=8)
                    if hw > 0.0:
                        _blend_overlay_roi_inplace(frame, hook_ov, weight=hw)

            proc.stdin.write(frame.tobytes())
    finally:
        try:
            proc.stdin.close()
        except Exception:
            pass

    stderr_out = proc.stderr.read().decode(errors="ignore") if proc.stderr else ""
    ret = proc.wait()
    if ret != 0:
        raise RuntimeError(f"FFmpeg photo beat {task.beat_index} failed:\n{stderr_out}")


def _render_video_beat(task: BeatRenderTask) -> None:
    w, h = task.width, task.height
    vid_dur, _, _, _ = _probe_video_info(task.media_path)
    target_dur = task.n_frames / FPS
    start_t = task.clip_start_sec

    is_prelinger = task.media_path.name.lower().startswith("archive_")
    if not is_prelinger:
        mpath = task.media_path.with_suffix(".meta.json")
        if mpath.exists():
            try:
                is_prelinger = "prelinger" in mpath.read_text(encoding="utf-8").lower()
            except Exception:
                pass
    min_start = 10.0 if (is_prelinger and vid_dur > 15.0) else 0.0
    if min_start > 0.0:
        start_t = max(start_t, min_start)

    use_loop = False
    if vid_dur <= 0.0 or vid_dur < target_dur + 0.2:
        start_t = 0.0
        use_loop = True
    elif start_t + target_dur > vid_dur:
        start_t = max(min_start if vid_dur >= target_dur + min_start + 0.2 else 0.0, vid_dur - target_dur - 0.1)

    cmd = ["ffmpeg", "-y"]
    if use_loop:
        cmd.extend(["-stream_loop", "-1"])
    else:
        cmd.extend(["-ss", f"{start_t:.3f}"])
    cmd.extend(["-i", str(task.media_path)])

    grade_vf = get_color_grade_vf(task.color_grade_preset)
    grade_chain = f",{grade_vf}" if grade_vf else ",vignette=PI/5"

    if h > w and task.portrait_framing == "smart_crop_pan":
        pan_dur = max(0.1, target_dur)
        filter_parts = [
            f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}:'(iw-{w})*(0.5-0.5*cos(PI*min(t/{pan_dur:.3f},1)))':(ih-{h})/2,fps=30{grade_chain}[base]",
        ]
    elif task.prevent_pillarbox and w > h:
        filter_parts = [
            f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps=30{grade_chain}[base]",
        ]
    else:
        filter_parts = [
            f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=25:5,eq=brightness=-0.25[bg]",
            f"[0:v]scale={w}:{h}:force_original_aspect_ratio=decrease[fg]",
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,fps=30{grade_chain}[base]",
        ]
    cur_label = "[base]"
    next_in = 1

    if task.vignette_png and task.vignette_png.exists():
        cmd.extend(["-i", str(task.vignette_png)])
        out_l = f"[v{next_in}]"
        filter_parts.append(f"{cur_label}[{next_in}:v]overlay=0:0{out_l}")
        cur_label = out_l
        next_in += 1

    if task.badge_png and task.badge_png.exists():
        cmd.extend(["-i", str(task.badge_png)])
        out_l = f"[v{next_in}]"
        filter_parts.append(f"{cur_label}[{next_in}:v]overlay=0:0{out_l}")
        cur_label = out_l
        next_in += 1

    if task.editorial_hud_badge_png and task.editorial_hud_badge_png.exists():
        cmd.extend(["-i", str(task.editorial_hud_badge_png)])
        out_l = f"[v{next_in}]"
        filter_parts.append(f"{cur_label}[{next_in}:v]overlay=0:0{out_l}")
        cur_label = out_l
        next_in += 1

    if task.lower_third_png and task.lower_third_png.exists():
        cmd.extend(["-i", str(task.lower_third_png)])
        out_l = f"[v{next_in}]"
        filter_parts.append(f"{cur_label}[{next_in}:v]overlay=0:0:enable='between(t,0,4)'{out_l}")
        cur_label = out_l
        next_in += 1

    if task.title_card_png and task.title_card_png.exists():
        cmd.extend(["-loop", "1", "-t", "2.7", "-i", str(task.title_card_png)])
        card_l = f"[card{next_in}]"
        out_l = f"[v{next_in}]"
        filter_parts.append(f"[{next_in}:v]format=rgba,fade=t=in:st=0:d=0.35:alpha=1,fade=t=out:st=2.25:d=0.45:alpha=1{card_l}")
        filter_parts.append(f"{cur_label}{card_l}overlay=0:0:enable='between(t,0,2.7)'{out_l}")
        cur_label = out_l
        next_in += 1

    if task.stat_callout_png and task.stat_callout_png.exists():
        st_s = task.stat_start_s
        en_s = st_s + task.stat_dur_s
        cmd.extend(["-loop", "1", "-t", f"{en_s + 0.1:.2f}", "-i", str(task.stat_callout_png)])
        stat_l = f"[stat{next_in}]"
        out_l = f"[v{next_in}]"
        filter_parts.append(
            f"[{next_in}:v]format=rgba,fade=t=in:st={st_s:.2f}:d=0.2:alpha=1,"
            f"fade=t=out:st={max(st_s, en_s - 0.25):.2f}:d=0.25:alpha=1{stat_l}"
        )
        filter_parts.append(f"{cur_label}{stat_l}overlay=0:0:enable='between(t,{st_s:.2f},{en_s:.2f})'{out_l}")
        cur_label = out_l
        next_in += 1

    if task.hook_headline_png and task.hook_headline_png.exists():
        hk_end = min(2.8, target_dur)
        cmd.extend(["-loop", "1", "-t", f"{hk_end + 0.1:.2f}", "-i", str(task.hook_headline_png)])
        hk_l = f"[hook{next_in}]"
        out_l = f"[v{next_in}]"
        filter_parts.append(
            f"[{next_in}:v]format=rgba,fade=t=out:st={max(0.1, hk_end - 0.25):.2f}:d=0.25:alpha=1{hk_l}"
        )
        filter_parts.append(f"{cur_label}{hk_l}overlay=0:0:enable='between(t,0,{hk_end:.2f})'{out_l}")
        cur_label = out_l
        next_in += 1

    enc = detect_best_h264_encoder(preferred=task.encoder, draft=task.draft)

    def _build_vid_cmd(e: dict[str, Any]) -> list[str]:
        return [
            *cmd,
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            cur_label,
            "-frames:v",
            str(task.n_frames),
            "-r",
            str(FPS),
            *e["encode_args"],
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-an",
            str(task.out_mp4),
        ]

    run_ffmpeg_with_hw_fallback(_build_vid_cmd, enc)


def _render_slate_fallback_beat(task: BeatRenderTask) -> None:
    dur_sec = max(0.1, task.n_frames / FPS)
    enc = detect_best_h264_encoder(preferred=task.encoder, draft=task.draft)

    def _build_slate_cmd(e: dict[str, Any]) -> list[str]:
        return [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x0B1220:s={task.width}x{task.height}:r={FPS}:d={dur_sec:.3f}",
            "-frames:v",
            str(task.n_frames),
            "-r",
            str(FPS),
            *e["encode_args"],
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-an",
            str(task.out_mp4),
        ]

    run_ffmpeg_with_hw_fallback(_build_slate_cmd, enc)


def _render_motion_diagram_beat(task: BeatRenderTask) -> bool:
    """Render a motion_diagram beat via Remotion. Returns True if fallback asset/slate was used."""
    spec = task.diagram_spec
    if spec:
        if task.enable_vision_qc and spec.get("template") == "layered_svg":
            preview_png = task.out_mp4.parent / "remotion_previews" / f"beat_{task.beat_index:03d}.png"
            qc_frame = max(1, int(task.n_frames * 0.75))
            still_ok = (preview_png.exists() and preview_png.stat().st_size >= 500) or render_motion_still(
                diagram_spec=spec,
                output_png=preview_png,
                frame=qc_frame,
                canvas_format=task.canvas_format,
                duration_sec=task.n_frames / FPS,
                fps=FPS,
                work_dir=task.out_mp4.parent,
            )
            if still_ok:
                qc_res = review_diagram_still_with_vision_qc(
                    preview_png, task.narration_text, task.topic_context
                )
                if qc_res.get("status") == "fail":
                    logger.warning(
                        "Beat %03d diagram still Vision QC rejected: %s. Regenerating once...",
                        task.beat_index,
                        qc_res.get("reason", ""),
                    )
                    regen = generate_diagram_spec(
                        beat={"narration_text": task.narration_text, "beat_index": task.beat_index},
                        template="layered_svg",
                        topic_context=task.topic_context,
                        canvas_format=task.canvas_format,
                        qc_feedback=qc_res.get("reason", ""),
                        max_retries=0,
                    )
                    if regen is None:
                        spec = None
                    else:
                        still_ok2 = render_motion_still(
                            diagram_spec=regen,
                            output_png=preview_png,
                            frame=qc_frame,
                            canvas_format=task.canvas_format,
                            duration_sec=task.n_frames / FPS,
                            fps=FPS,
                            work_dir=task.out_mp4.parent,
                        )
                        qc_res2 = (
                            review_diagram_still_with_vision_qc(
                                preview_png, task.narration_text, task.topic_context
                            )
                            if still_ok2
                            else {"status": "fail", "reason": "Still re-render failed"}
                        )
                        if qc_res2.get("status") == "fail":
                            logger.warning(
                                "Beat %03d regenerated diagram still rejected (%s); using fallback asset.",
                                task.beat_index,
                                qc_res2.get("reason", ""),
                            )
                            spec = None
                        else:
                            spec = regen

    if spec:
        raw_mp4 = task.out_mp4.with_suffix(".remotion.mp4")
        try:
            ok = (raw_mp4.exists() and raw_mp4.stat().st_size >= 1000) or render_motion_diagram(
                diagram_spec=spec,
                output_mp4=raw_mp4,
                duration_sec=task.n_frames / FPS,
                canvas_format=task.canvas_format,
                fps=FPS,
                work_dir=task.out_mp4.parent,
            )
            if ok and raw_mp4.exists():
                sub_task = BeatRenderTask(
                    **{
                        **task.__dict__,
                        "media_path": raw_mp4,
                        "media_type": "video",
                        "clip_start_sec": 0.0,
                        "badge_png": None,
                        "stat_callout_png": None,
                        "vignette_png": None,
                        "color_grade_preset": "none",
                    }
                )
                _render_video_beat(sub_task)
                return False
        finally:
            if raw_mp4.exists():
                raw_mp4.unlink(missing_ok=True)

    logger.warning(
        "Beat %03d motion_diagram unavailable/failed; falling back to backup asset or slate.",
        task.beat_index,
    )
    if task.fallback_media_path and task.fallback_media_path.exists():
        fb_type = task.fallback_media_type or (
            "video" if task.fallback_media_path.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"} else "image"
        )
        fb_task = BeatRenderTask(
            **{
                **task.__dict__,
                "media_path": task.fallback_media_path,
                "media_type": fb_type,
                "clip_start_sec": 0.0,
            }
        )
        if fb_type == "image":
            _render_photo_beat(fb_task)
        else:
            _render_video_beat(fb_task)
        return True

    _render_slate_fallback_beat(task)
    return True


def _render_worker(task: BeatRenderTask) -> tuple[int, str]:
    tmp_mp4 = task.out_mp4.with_suffix(".tmp.mp4")
    tmp_task = BeatRenderTask(**{**task.__dict__, "out_mp4": tmp_mp4})
    fallback_marker = task.out_mp4.with_suffix(".fallback")
    if task.visual_type == "minimal_hud_stat":
        from src.editorial_router import clamp_hud_text

        valid_hud = clamp_hud_text(task.hud_text, max_words=4)
        if valid_hud:
            card_png = task.out_mp4.parent / "overlays" / f"editorial_hud_{task.beat_index:03d}.png"
            bg_img = task.media_path if (task.media_path.exists() and task.media_type == "image") else None
            render_minimal_hud_stat_png(
                hud_text=valid_hud,
                out_png=card_png,
                width=task.width,
                height=task.height,
                bg_image=bg_img,
            )
            render_static_editorial_card_clip(
                card_png=card_png,
                out_mp4=tmp_mp4,
                duration_sec=task.n_frames / FPS,
                width=task.width,
                height=task.height,
                fps=FPS,
                encoder=task.encoder,
                draft=task.draft,
            )
        elif task.media_path.exists() and task.media_type == "video":
            _render_video_beat(tmp_task)
        elif task.media_path.exists() and task.media_type == "image":
            _render_photo_beat(tmp_task)
        else:
            _render_slate_fallback_beat(tmp_task)
    elif task.visual_type == "cutaway_pan" and task.media_path.exists() and task.media_type == "image":
        motion = task.camera_motion or choose_cutaway_motion(task.visual_direction)
        render_cutaway_pan_clip(
            image_path=task.media_path,
            out_mp4=tmp_mp4,
            duration_sec=task.n_frames / FPS,
            width=task.width,
            height=task.height,
            motion=motion,
            fps=FPS,
            encoder=task.encoder,
            draft=task.draft,
        )
    elif task.visual_type in ("hero_clip", "cutaway_pan") and not task.media_path.exists():
        ph_png = task.out_mp4.parent / "overlays" / f"editorial_slot_{task.beat_index:03d}.png"
        render_editorial_placeholder_png(
            segment_id=task.segment_id or f"S{task.beat_index:02d}",
            visual_type=task.visual_type,
            visual_direction=task.visual_direction,
            out_png=ph_png,
            width=task.width,
            height=task.height,
        )
        render_static_editorial_card_clip(
            card_png=ph_png,
            out_mp4=tmp_mp4,
            duration_sec=task.n_frames / FPS,
            width=task.width,
            height=task.height,
            fps=FPS,
            encoder=task.encoder,
            draft=task.draft,
        )
    elif task.media_type == "motion_diagram":
        used_fallback = _render_motion_diagram_beat(tmp_task)
        if used_fallback:
            fallback_marker.write_text("fallback", encoding="utf-8")
        else:
            fallback_marker.unlink(missing_ok=True)
    elif task.media_type == "image":
        _render_photo_beat(tmp_task)
    else:
        _render_video_beat(tmp_task)
    tmp_mp4.replace(task.out_mp4)
    _write_beat_hash(task.hash_path, task.beat_index, task.content_hash)
    return task.beat_index, task.out_mp4.name
    tmp_mp4.replace(task.out_mp4)
    return task.beat_index, task.out_mp4.name


def compute_beat_clip_start_sec(
    beat: Any,
    media_path: Path,
    hero_cumulative_offset: dict[str, float],
) -> float:
    """Compute clip start offset, advancing sequentially for multi-beat hero_clip assets."""
    if getattr(beat, "visual_type", None) == "hero_clip" and getattr(beat, "media_type", None) == "video":
        hkey = str(media_path.resolve())
        if getattr(beat, "trim_start", None) is not None and float(beat.trim_start) > 0:
            eff_start = float(beat.trim_start)
        else:
            eff_start = hero_cumulative_offset.get(hkey, float(getattr(beat, "clip_start_sec", 0.0) or 0.0))
        hero_cumulative_offset[hkey] = round(eff_start + float(getattr(beat, "duration_sec", 0.0) or 0.0), 3)
        return eff_start
    if getattr(beat, "trim_start", None) is not None:
        return float(beat.trim_start)
    return float(getattr(beat, "clip_start_sec", 0.0) or 0.0)


def run(
    episode_dir: Path,
    force: bool = False,
    encoder: str = "auto",
    draft: bool = False,
) -> None:
    t0 = time.perf_counter()
    if is_low_cpu_mode():
        try:
            cv2.setNumThreads(2)
        except Exception:
            pass
    brief_path = episode_dir / "brief.json"
    plan_path = episode_dir / "visual_plan.json"
    if not plan_path.exists():
        raise FileNotFoundError(f"visual_plan.json not found at {plan_path}")

    brief = (
        BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))
        if brief_path.exists()
        else None
    )
    canvas_format = brief.canvas_format if brief else "landscape"
    font_preset = brief.font_preset if brief else None
    is_shorts = bool(brief and brief.upload_target == "youtube_shorts")
    show_badge = brief.show_archive_badge if brief else True
    show_lower = brief.show_chapter_lower_third if brief else True
    ch_style = brief.chapter_transition_style if brief else "lower_third"
    color_grade = brief.color_grade_preset if brief else "none"
    enable_stats = brief.enable_stat_callouts if brief else False
    prevent_pillarbox = brief.prevent_pillarbox if brief else True
    portrait_framing = brief.portrait_framing if brief else "smart_crop_pan"
    editorial_active = is_editorial_mode(brief)
    enable_motion_diagrams = False if editorial_active else (brief.enable_motion_diagrams if brief else False)
    enable_vision_qc = brief.enable_vision_qc if brief else False
    enable_hero_parallax = brief.enable_hero_parallax if brief else True
    topic_context = f"{brief.title} — {brief.topic} ({brief.era_context})" if brief else ""
    is_draft = bool(draft) or (os.getenv("VIDEOGEN_DRAFT", "").strip() == "1")
    enc_pref = (encoder or os.getenv("VIDEOGEN_ENCODER", "auto")).strip().lower()
    width, height = resolve_canvas_size(canvas_format)
    if is_draft:
        width, height = (720, 1280) if height > width else (1280, 720)
    detect_best_h264_encoder(preferred=enc_pref, draft=is_draft)
    global_vignette_png = ensure_soft_vignette_overlay(canvas_format=canvas_format) if not is_draft else None
    hero_parallax_used = 0
    hero_cumulative_offset: dict[str, float] = {}

    plan = VisualPlan.model_validate_json(plan_path.read_text(encoding="utf-8"))
    work_dir = episode_dir / "work"
    beats_out_dir = (work_dir / "draft_beats") if is_draft else work_dir
    beats_out_dir.mkdir(parents=True, exist_ok=True)
    overlays_dir = work_dir / "overlays"
    overlays_dir.mkdir(parents=True, exist_ok=True)

    portrait_styles: dict[int, str] = {}
    if height > width and portrait_framing == "smart_crop_pan":
        portrait_styles = assign_portrait_motion_styles(plan.beats, max_pan_ratio=0.25)
        motion_log_rows: list[dict[str, Any]] = []
        plan_changed = False
        for b in plan.beats:
            assigned_st = portrait_styles.get(b.beat_index)
            if assigned_st:
                if b.motion_style != assigned_st:
                    b.motion_style = assigned_st
                    plan_changed = True
                motion_log_rows.append(
                    {
                        "beat_index": b.beat_index,
                        "asset_filename": b.asset_filename,
                        "duration_sec": b.duration_sec,
                        "motion_style": assigned_st,
                    }
                )
                logger.info(
                    "Beat %03d portrait motion_style=%s (%.2fs, %s)",
                    b.beat_index,
                    assigned_st,
                    b.duration_sec,
                    b.asset_filename,
                )
        if plan_changed:
            plan_path.write_text(plan.model_dump_json(indent=2), encoding="utf-8")
        (work_dir / "portrait_motion_log.json").write_text(
            json.dumps(motion_log_rows, indent=2), encoding="utf-8"
        )

    tasks_to_run: list[BeatRenderTask] = []
    skipped = 0

    for beat in plan.beats:
        start_frame = round(beat.start_sec * FPS)
        end_frame = round(beat.end_sec * FPS)
        n_frames = max(1, end_frame - start_frame)
        out_mp4 = beats_out_dir / f"beat_{beat.beat_index:03d}.mp4"
        hash_path = beats_out_dir / f"beat_{beat.beat_index:03d}.hash.json"

        is_motion_diagram = bool(
            enable_motion_diagrams
            and beat.media_type == "motion_diagram"
            and isinstance(beat.diagram_spec, dict)
            and bool(beat.diagram_spec.get("template"))
        )
        media_path = (
            Path(beat.editorial_asset_path)
            if beat.editorial_asset_path
            else _resolve_episode_media_file(episode_dir, beat.asset_filename, getattr(brief, "companion_of", None))
        )
        c_hash = compute_beat_content_hash(
            beat=beat,
            media_path=None if is_motion_diagram else media_path,
            width=width,
            height=height,
            color_grade=color_grade,
            show_badge=show_badge,
            show_lower=show_lower,
            ch_style=ch_style,
            vignette_enabled=(global_vignette_png is not None),
            draft=is_draft,
        )

        if not force and _is_clip_valid(out_mp4, n_frames, width, height) and _is_hash_cache_hit(hash_path, c_hash):
            skipped += 1
            continue

        badge_png: Path | None = None
        if show_badge and beat.source_badge_text:
            badge_png = overlays_dir / f"badge_{beat.beat_index:03d}.png"
            build_archive_badge(
                beat.source_badge_text,
                badge_png,
                canvas_format=canvas_format,
                font_preset=font_preset,
            )

        lower_png: Path | None = None
        card_png: Path | None = None
        if not is_shorts and beat.is_chapter_start and beat.chapter_number > 1 and beat.chapter_title:
            if ch_style == "clean_title_card":
                card_png = overlays_dir / f"card_{beat.beat_index:03d}.png"
                render_chapter_title_card_png(
                    beat.chapter_number,
                    beat.chapter_title,
                    card_png,
                    canvas_format=canvas_format,
                    font_preset=font_preset,
                )
            elif ch_style == "lower_third" and show_lower:
                lower_png = overlays_dir / f"lower_{beat.beat_index:03d}.png"
                build_chapter_lower_third(
                    beat.chapter_number,
                    beat.chapter_title,
                    lower_png,
                    canvas_format=canvas_format,
                    font_preset=font_preset,
                )

        stat_png: Path | None = None
        stat_start_s = 0.35
        stat_dur_s = 3.0
        if enable_stats and beat.stat_callout and not (editorial_active and beat.hud_text):
            stat_png = overlays_dir / f"stat_{beat.beat_index:03d}.png"
            render_stat_callout_png(
                value=str(beat.stat_callout.get("value", "")),
                label=str(beat.stat_callout.get("label", "")),
                out_png=stat_png,
                canvas_format=canvas_format,
                font_preset=font_preset,
            )
            stat_start_s = float(beat.stat_callout.get("start_offset_s", 0.35))
            stat_dur_s = float(beat.stat_callout.get("duration_s", 3.0))

        is_motion_diagram = False if editorial_active else (
            (beat.asset_type == "motion_diagram") or (beat.media_type == "motion_diagram")
        )
        media_path = (
            Path(beat.editorial_asset_path)
            if beat.editorial_asset_path
            else _resolve_episode_media_file(episode_dir, beat.asset_filename, getattr(brief, "companion_of", None))
        )
        fallback_media_path: Path | None = None
        fallback_media_type: str | None = None

        if is_motion_diagram:
            cand_names: list[str] = []
            if beat.fallback_asset:
                cand_names.append(beat.fallback_asset)
            if beat.asset_filename and beat.asset_filename != "motion_diagram":
                cand_names.append(beat.asset_filename)
            cand_names.extend(beat.candidate_backups or [])
            for cand in cand_names:
                cand_path = _resolve_episode_media_file(episode_dir, cand, getattr(brief, "companion_of", None))
                if cand_path.exists():
                    fallback_media_path = cand_path
                    fallback_media_type = (
                        "video" if cand_path.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"} else "image"
                    )
                    break
        elif beat.visual_type in ("minimal_hud_stat", "hero_clip", "cutaway_pan"):
            pass
        elif not media_path.exists():
            raise FileNotFoundError(f"Missing media asset for beat {beat.beat_index}: {media_path}")

        use_parallax = False
        if (
            enable_hero_parallax
            and not is_motion_diagram
            and beat.media_type == "image"
            and bool(getattr(beat, "is_hero_moment", False))
            and hero_parallax_used < 5
        ):
            use_parallax = True
            hero_parallax_used += 1

        hook_png: Path | None = None
        if canvas_format == "portrait" and beat.beat_index == 1 and brief and getattr(brief, "hook_headline", None):
            hook_png = overlays_dir / f"hook_headline_{beat.beat_index:03d}.png"
            render_hook_headline_png(
                text=str(brief.hook_headline),
                out_png=hook_png,
                canvas_size=(width, height),
                font_preset=font_preset,
            )

        ed_hud_png: Path | None = None
        if (
            editorial_active
            and beat.hud_text
            and beat.visual_type != "minimal_hud_stat"
            and not (brief and brief.export_capcut_draft)
        ):
            ed_hud_png = overlays_dir / f"hud_{beat.beat_index:03d}.png"
            render_editorial_hud_badge_png(
                hud_text=beat.hud_text,
                out_png=ed_hud_png,
                canvas_format=canvas_format,
                font_preset=font_preset,
            )

        tasks_to_run.append(
            BeatRenderTask(
                beat_index=beat.beat_index,
                n_frames=n_frames,
                width=width,
                height=height,
                media_path=media_path,
                media_type="motion_diagram" if is_motion_diagram else beat.media_type,
                camera_motion=beat.camera_motion or beat.motion_effect,
                clip_start_sec=compute_beat_clip_start_sec(beat, media_path, hero_cumulative_offset),
                badge_png=badge_png,
                lower_third_png=lower_png,
                title_card_png=card_png,
                stat_callout_png=stat_png,
                stat_start_s=stat_start_s,
                stat_dur_s=stat_dur_s,
                color_grade_preset=color_grade,
                out_mp4=out_mp4,
                prevent_pillarbox=prevent_pillarbox,
                portrait_framing=portrait_framing,
                diagram_spec=(beat.diagram_spec if (is_motion_diagram and enable_motion_diagrams) else None),
                canvas_format=canvas_format,
                fallback_media_path=fallback_media_path,
                fallback_media_type=fallback_media_type,
                enable_vision_qc=enable_vision_qc,
                topic_context=topic_context,
                narration_text=beat.narration_text,
                portrait_motion_style=portrait_styles.get(beat.beat_index),
                vignette_png=global_vignette_png,
                use_hero_parallax=use_parallax,
                encoder=enc_pref,
                draft=is_draft,
                content_hash=c_hash,
                hash_path=hash_path,
                hook_headline_png=hook_png,
                visual_type=beat.visual_type,
                visual_direction=beat.visual_direction or "",
                segment_id=beat.segment_id,
                hud_text=beat.hud_text,
                editorial_hud_badge_png=ed_hud_png,
            )
        )

    if not tasks_to_run:
        logger.info("Idempotent skip: all %d beat clips already rendered (%dx%d).", skipped, width, height)
        return

    logger.info(
        "Rendering %d beat clips at %dx%d (grade=%s, badge=%s, ch_style=%s, %d skipped)...",
        len(tasks_to_run),
        width,
        height,
        color_grade,
        show_badge,
        ch_style,
        skipped,
    )
    diagram_tasks = [t for t in tasks_to_run if t.media_type == "motion_diagram"]
    media_tasks = [t for t in tasks_to_run if t.media_type != "motion_diagram"]

    if media_tasks:
        workers = min(_resolve_max_workers(), len(media_tasks))
        if workers <= 1:
            for t in media_tasks:
                b_idx, fname = _render_worker(t)
                gc.collect()
                logger.info("Rendered beat %03d -> %s", b_idx, fname)
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
                futures = {executor.submit(_render_worker, t): t for t in media_tasks}
                for fut in concurrent.futures.as_completed(futures):
                    b_idx, fname = fut.result()
                    logger.info("Rendered beat %03d -> %s", b_idx, fname)

    if len(diagram_tasks) >= 2:
        batch_jobs: list[dict[str, Any]] = []
        for dt in diagram_tasks:
            if dt.diagram_spec:
                job: dict[str, Any] = {
                    "beat_index": dt.beat_index,
                    "diagram_spec": dt.diagram_spec,
                    "output_mp4": dt.out_mp4.with_suffix(".tmp.remotion.mp4"),
                    "duration_sec": dt.n_frames / FPS,
                    "canvas_format": dt.canvas_format,
                    "fps": FPS,
                }
                if dt.enable_vision_qc and dt.diagram_spec.get("template") == "layered_svg":
                    job["still_png"] = dt.out_mp4.parent / "remotion_previews" / f"beat_{dt.beat_index:03d}.png"
                    job["still_frame"] = max(1, int(dt.n_frames * 0.75))
                batch_jobs.append(job)
        if batch_jobs:
            logger.info("Batch-rendering %d Remotion diagram(s) in single bundle + browser...", len(batch_jobs))
            render_motion_diagrams_batch(batch_jobs, work_dir=beats_out_dir)

    for dt in diagram_tasks:
        b_idx, fname = _render_worker(dt)
        logger.info("Rendered beat %03d -> %s", b_idx, fname)

    elapsed = time.perf_counter() - t0
    logger.info("Beat composition complete in %.2fs.", elapsed)


def main() -> None:
    parser = argparse.ArgumentParser(description="Compose 30fps beat clips from visual_plan.json.")
    parser.add_argument("--episode", required=True, type=Path, help="Path to episode directory")
    parser.add_argument("--force", action="store_true", help="Re-render all beat clips")
    parser.add_argument("--encoder", choices=["auto", "cpu", "nvenc", "qsv", "amf"], default="auto")
    parser.add_argument("--draft", action="store_true", help="Fast 720p ultrafast draft render")
    args = parser.parse_args()

    run(args.episode.resolve(), force=args.force, encoder=args.encoder, draft=args.draft)


if __name__ == "__main__":
    main()
