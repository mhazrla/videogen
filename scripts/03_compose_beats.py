"""Stage 03: Render each visual_plan.json beat to uniform 30fps MP4 clips (16:9 or 9:16) with Auto-Polish."""

from __future__ import annotations

import argparse
import concurrent.futures
import logging
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.cinematic_polish import (
    get_color_grade_vf,
    render_chapter_title_card_png,
    render_stat_callout_png,
    trim_scan_border,
)
from src.overlay_builder import (
    build_archive_badge,
    build_chapter_lower_third,
    resolve_canvas_size,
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
FPS = 30
MAX_WORKERS = 2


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
    res = subprocess.run(cmd, capture_output=True, text=True)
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


def _load_rgba_overlay(png_path: Path) -> tuple[np.ndarray, np.ndarray]:
    with Image.open(png_path) as im:
        rgba = np.array(im.convert("RGBA"), dtype=np.float32)
    bgr = rgba[:, :, [2, 1, 0]]
    alpha = rgba[:, :, 3:4] / 255.0
    return bgr, alpha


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
) -> np.ndarray:
    with Image.open(img_path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        rgb = np.array(im)
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    if prevent_pillarbox:
        bgr = trim_scan_border(bgr)
    ih, iw = bgr.shape[:2]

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


def _render_photo_beat(task: BeatRenderTask) -> None:
    w, h = task.width, task.height
    grade_vf = get_color_grade_vf(task.color_grade_preset)
    base_bgr = _prepare_photo_canvas(
        task.media_path,
        w,
        h,
        apply_default_vignette=(not grade_vf),
        prevent_pillarbox=task.prevent_pillarbox,
    )

    badge_ov = _load_rgba_overlay(task.badge_png) if (task.badge_png and task.badge_png.exists()) else None
    lower_ov = _load_rgba_overlay(task.lower_third_png) if (task.lower_third_png and task.lower_third_png.exists()) else None
    card_ov = _load_rgba_overlay(task.title_card_png) if (task.title_card_png and task.title_card_png.exists()) else None
    stat_ov = _load_rgba_overlay(task.stat_callout_png) if (task.stat_callout_png and task.stat_callout_png.exists()) else None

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
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(task.out_mp4),
        ]
    )

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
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
            ).astype(np.float32)

            if badge_ov is not None:
                bbgr, balpha = badge_ov
                frame = frame * (1.0 - balpha) + bbgr * balpha
            if lower_ov is not None and i < lower_max_f:
                lbgr, lalpha = lower_ov
                frame = frame * (1.0 - lalpha) + lbgr * lalpha
            if card_ov is not None:
                cw = _alpha_window(i, 0, card_max_f, fade_in_f=11, fade_out_f=14)
                if cw > 0.0:
                    cbgr, calpha = card_ov
                    eff_a = calpha * cw
                    frame = frame * (1.0 - eff_a) + cbgr * eff_a
            if stat_ov is not None:
                sw = _alpha_window(i, stat_start_f, stat_end_f, fade_in_f=6, fade_out_f=8)
                if sw > 0.0:
                    sbgr, salpha = stat_ov
                    eff_a = salpha * sw
                    frame = frame * (1.0 - eff_a) + sbgr * eff_a

            proc.stdin.write(np.clip(frame, 0, 255).astype(np.uint8).tobytes())
    finally:
        proc.stdin.close()

    stderr_out = proc.stderr.read().decode(errors="ignore") if proc.stderr else ""
    ret = proc.wait()
    if ret != 0:
        raise RuntimeError(f"FFmpeg photo beat {task.beat_index} failed:\n{stderr_out}")


def _render_video_beat(task: BeatRenderTask) -> None:
    w, h = task.width, task.height
    vid_dur, _, _, _ = _probe_video_info(task.media_path)
    target_dur = task.n_frames / FPS
    start_t = task.clip_start_sec

    use_loop = False
    if vid_dur <= 0.0 or vid_dur < target_dur + 0.2:
        start_t = 0.0
        use_loop = True
    elif start_t + target_dur > vid_dur:
        start_t = max(0.0, vid_dur - target_dur - 0.1)

    cmd = ["ffmpeg", "-y"]
    if use_loop:
        cmd.extend(["-stream_loop", "-1"])
    else:
        cmd.extend(["-ss", f"{start_t:.3f}"])
    cmd.extend(["-i", str(task.media_path)])

    grade_vf = get_color_grade_vf(task.color_grade_preset)
    grade_chain = f",{grade_vf}" if grade_vf else ",vignette=PI/5"

    if task.prevent_pillarbox and w > h:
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

    if task.badge_png and task.badge_png.exists():
        cmd.extend(["-i", str(task.badge_png)])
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

    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            cur_label,
            "-frames:v",
            str(task.n_frames),
            "-r",
            str(FPS),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(task.out_mp4),
        ]
    )

    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg video beat {task.beat_index} failed:\n{res.stderr}")


def _render_worker(task: BeatRenderTask) -> tuple[int, str]:
    tmp_mp4 = task.out_mp4.with_suffix(".tmp.mp4")
    tmp_task = BeatRenderTask(**{**task.__dict__, "out_mp4": tmp_mp4})
    if task.media_type == "image":
        _render_photo_beat(tmp_task)
    else:
        _render_video_beat(tmp_task)
    tmp_mp4.replace(task.out_mp4)
    return task.beat_index, task.out_mp4.name


def run(episode_dir: Path, force: bool = False) -> None:
    t0 = time.perf_counter()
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
    width, height = resolve_canvas_size(canvas_format)

    plan = VisualPlan.model_validate_json(plan_path.read_text(encoding="utf-8"))
    work_dir = episode_dir / "work"
    overlays_dir = work_dir / "overlays"
    overlays_dir.mkdir(parents=True, exist_ok=True)

    tasks_to_run: list[BeatRenderTask] = []
    skipped = 0

    for beat in plan.beats:
        start_frame = round(beat.start_sec * FPS)
        end_frame = round(beat.end_sec * FPS)
        n_frames = max(1, end_frame - start_frame)
        out_mp4 = work_dir / f"beat_{beat.beat_index:03d}.mp4"

        if not force and _is_clip_valid(out_mp4, n_frames, width, height):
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
        if not is_shorts and beat.is_chapter_start and beat.chapter_title:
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
        if enable_stats and beat.stat_callout:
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

        media_path = VAULT_MEDIA_DIR / beat.asset_filename
        if not media_path.exists():
            raise FileNotFoundError(f"Missing media asset for beat {beat.beat_index}: {media_path}")

        tasks_to_run.append(
            BeatRenderTask(
                beat_index=beat.beat_index,
                n_frames=n_frames,
                width=width,
                height=height,
                media_path=media_path,
                media_type=beat.media_type,
                camera_motion=beat.camera_motion or beat.motion_effect,
                clip_start_sec=beat.clip_start_sec or 0.0,
                badge_png=badge_png,
                lower_third_png=lower_png,
                title_card_png=card_png,
                stat_callout_png=stat_png,
                stat_start_s=stat_start_s,
                stat_dur_s=stat_dur_s,
                color_grade_preset=color_grade,
                out_mp4=out_mp4,
                prevent_pillarbox=prevent_pillarbox,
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
    with concurrent.futures.ProcessPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {executor.submit(_render_worker, t): t for t in tasks_to_run}
        for fut in concurrent.futures.as_completed(futures):
            b_idx, fname = fut.result()
            logger.info("Rendered beat %03d -> %s", b_idx, fname)

    elapsed = time.perf_counter() - t0
    logger.info("Beat composition complete in %.2fs.", elapsed)


def main() -> None:
    parser = argparse.ArgumentParser(description="Compose 30fps beat clips from visual_plan.json.")
    parser.add_argument("--episode", required=True, type=Path, help="Path to episode directory")
    parser.add_argument("--force", action="store_true", help="Re-render all beat clips")
    args = parser.parse_args()

    run(args.episode.resolve(), force=args.force)


if __name__ == "__main__":
    main()
