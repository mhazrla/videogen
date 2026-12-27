"""Stage 04: Assemble beat clips + optional End Credits + burn-in subtitles + VO + BGM."""

from __future__ import annotations

import argparse
import concurrent.futures
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.audio_mastering import build_3layer_audio_master
from src.cinematic_polish import ensure_starter_sfx
from src.fetchers.base import meta_path_for
from src.ffmpeg_utils import (
    detect_best_h264_encoder,
    inject_ffmpeg_low_cpu_args,
    is_low_cpu_mode,
    run_ffmpeg_with_hw_fallback,
    subprocess_low_cpu_kwargs,
)
from src.overlay_builder import build_end_credits, build_subtitle_ass, resolve_canvas_size
from src.schemas import AssetMetadata, BriefConfig, UsageHistory, VisualPlan

try:
    import pysrt
except Exception:
    pysrt = None

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("04_assemble_video")

VAULT_DIR = PROJECT_ROOT / "vault"
VAULT_MEDIA_DIR = VAULT_DIR / "media"
USAGE_HISTORY_PATH = VAULT_DIR / "usage_history.json"
ASSETS_BGM_DIR = PROJECT_ROOT / "assets" / "bgm"
ASSETS_AMBIENT_DIR = PROJECT_ROOT / "assets" / "ambient"
ASSETS_SFX_DIR = PROJECT_ROOT / "assets" / "sfx"
BGM_EXTS = {".mp3", ".wav", ".ogg", ".m4a", ".flac"}
END_CREDITS_SEC = 7.0
FPS = 30


def _run_ffmpeg(cmd: list[str], cwd: Path | None = None) -> None:
    final_cmd = inject_ffmpeg_low_cpu_args(cmd)
    res = subprocess.run(
        final_cmd,
        capture_output=True,
        text=True,
        cwd=str(cwd) if cwd else None,
        **subprocess_low_cpu_kwargs(),
    )
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg failed:\n{' '.join(final_cmd)}\n{res.stderr}")


def _probe_duration(media_path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(media_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        return 0.0
    try:
        return float(res.stdout.strip())
    except ValueError:
        return 0.0


def _is_final_valid(mp4_path: Path, min_dur: float, expected_w: int, expected_h: int) -> bool:
    if not mp4_path.exists() or mp4_path.stat().st_size < 100_000:
        return False
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,width,height",
        "-of",
        "default=noprint_wrappers=1:nokey=0",
        str(mp4_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        return False
    out = res.stdout
    if "codec_type=video" not in out or "codec_type=audio" not in out:
        return False
    if f"width={expected_w}" not in out or f"height={expected_h}" not in out:
        return False
    return _probe_duration(mp4_path) >= (min_dur - 0.3)


def _collect_attributions(plan: VisualPlan, work_dir: Path | None = None) -> list[AssetMetadata]:
    seen: set[str] = set()
    attributions: list[AssetMetadata] = []
    for beat in plan.beats:
        is_diagram = (beat.asset_type == "motion_diagram") or (beat.media_type == "motion_diagram")
        if is_diagram:
            has_fallback = work_dir is not None and (work_dir / f"beat_{beat.beat_index:03d}.fallback").exists()
            if not has_fallback:
                continue
        if beat.asset_filename in seen:
            continue
        seen.add(beat.asset_filename)
        mpath = meta_path_for((work_dir / "media" / beat.asset_filename) if (work_dir and (work_dir / "media" / beat.asset_filename).exists()) else (VAULT_MEDIA_DIR / beat.asset_filename))
        if mpath.exists():
            attributions.append(
                AssetMetadata.model_validate_json(mpath.read_text(encoding="utf-8"))
            )
    return attributions


def _render_end_credits_clip(
    episode_title: str,
    attributions: list[AssetMetadata],
    work_dir: Path,
    canvas_format: str,
    font_preset: str | None,
) -> Path:
    png_path = work_dir / "end_credits.png"
    mp4_path = work_dir / "end_credits.mp4"
    build_end_credits(
        episode_title,
        attributions,
        png_path,
        canvas_format=canvas_format,
        font_preset=font_preset,
    )

    n_frames = int(round(END_CREDITS_SEC * FPS))
    _run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-i",
            str(png_path),
            "-vf",
            f"fps={FPS},fade=t=in:st=0:d=0.6,fade=t=out:st={END_CREDITS_SEC - 0.8:.2f}:d=0.8",
            "-frames:v",
            str(n_frames),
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
            str(mp4_path),
        ]
    )
    return mp4_path


def _find_audio_bed(audio_dir: Path, preferred_track: str | None = None) -> Path | None:
    if not audio_dir.exists():
        return None
    if preferred_track:
        specific = audio_dir / Path(preferred_track).name
        if specific.exists() and specific.is_file():
            return specific
    candidates = sorted(
        p for p in audio_dir.iterdir() if p.is_file() and p.suffix.lower() in BGM_EXTS
    )
    return candidates[0] if candidates else None


def resolve_background_audio(brief: BriefConfig) -> Path | None:
    """Resolve background audio track strictly honoring audio_mode (bgm | voice_only | ambient_sfx)."""
    if brief.audio_mode == "voice_only":
        logger.info("Audio mode 'voice_only': skipping BGM and ambient tracks.")
        return None
    if brief.audio_mode == "ambient_sfx":
        track = _find_audio_bed(ASSETS_AMBIENT_DIR, brief.ambient_track)
        if not track:
            logger.warning("Audio mode 'ambient_sfx' but %s is empty; assembling with vo.wav only.", ASSETS_AMBIENT_DIR)
        return track
    return _find_audio_bed(ASSETS_BGM_DIR, brief.bgm_track)


def _update_usage_history(episode_id: str, used_assets: list[str]) -> None:
    VAULT_DIR.mkdir(parents=True, exist_ok=True)
    history = (
        UsageHistory.model_validate_json(USAGE_HISTORY_PATH.read_text(encoding="utf-8"))
        if USAGE_HISTORY_PATH.exists()
        else UsageHistory()
    )
    history.record_episode(episode_id, used_assets)
    USAGE_HISTORY_PATH.write_text(history.model_dump_json(indent=2), encoding="utf-8")
    logger.info(
        "Updated usage_history.json (%d unique assets recorded for %s).",
        len(used_assets),
        episode_id,
    )


def _collect_sfx_cues(brief: BriefConfig, plan: VisualPlan) -> list[tuple[Path, int, str]]:
    """Return list of (sfx_path, delay_ms, volume_str) for chapter starts and stat callouts."""
    if not brief.enable_auto_sfx or brief.audio_mode == "voice_only":
        return []

    sfx_map = ensure_starter_sfx(ASSETS_SFX_DIR)
    cues: list[tuple[Path, int, str]] = []
    for beat in plan.beats:
        if beat.is_chapter_start and beat.beat_index > 1:
            delay_ms = max(0, int(round(beat.start_sec * 1000)))
            cues.append((sfx_map["whoosh"], delay_ms, "-20dB"))
        elif beat.is_chapter_start and beat.beat_index == 1 and brief.chapter_transition_style == "clean_title_card":
            cues.append((sfx_map["chapter"], 0, "-20dB"))

        if brief.enable_stat_callouts and beat.stat_callout:
            offset = float(beat.stat_callout.get("start_offset_s", 0.35))
            delay_ms = max(0, int(round((beat.start_sec + offset) * 1000)))
            cues.append((sfx_map["stat"], delay_ms, "-22dB"))
    return cues


def mix_episode_audio(
    vo_path: Path,
    brief: BriefConfig,
    plan: VisualPlan,
    video_dur: float,
    out_wav: Path,
    episode_dir: Path | None = None,
    force: bool = False,
) -> None:
    """Build 3-layer audio master (VO -18 LUFS, Sub-Ambience, Micro-SFX) and mix safely."""
    ep_dir = episode_dir or vo_path.parent
    bed_file = resolve_background_audio(brief)
    beat_dicts = [b.model_dump() for b in plan.beats]
    layers = build_3layer_audio_master(
        episode_dir=ep_dir,
        vo_wav=vo_path,
        duration_sec=video_dur,
        external_ambience=bed_file,
        beats=beat_dicts,
        force=force,
    )

    if brief.audio_mode == "voice_only":
        _run_ffmpeg(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(layers["vo_m4a"]),
                "-af",
                f"apad=whole_dur={video_dur:.3f},alimiter=limit=0.95",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(out_wav),
            ]
        )
        return

    logger.info(
        "Mixing 3-layer audio (mode=%s, vo=-18LUFS, bed=%s, sfx_cos=%d, sfx_chapt=%d)...",
        brief.audio_mode,
        bed_file.name if bed_file else "procedural",
        len(layers["sfx_manifest"].get("cos_cues_sec", [])),
        len(layers["sfx_manifest"].get("chapter_cues_sec", [])),
    )
    ed_sfx_m4a = layers.get("sfx_editorial_m4a")
    has_ed_sfx = bool(
        ed_sfx_m4a
        and Path(ed_sfx_m4a).exists()
        and (layers.get("editorial_sfx_manifest") or {}).get("placed_cues")
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(layers["vo_m4a"]),
        "-i",
        str(layers["ambience_m4a"]),
        "-i",
        str(layers["sfx_transitions_m4a"]),
        "-i",
        str(layers["sfx_chapters_m4a"]),
    ]
    if has_ed_sfx:
        cmd.extend(["-i", str(ed_sfx_m4a)])
        mix_inputs = "[a0][1:a][2:a][3:a][4:a]amix=inputs=5"
    else:
        mix_inputs = "[a0][1:a][2:a][3:a]amix=inputs=4"
    cmd.extend(
        [
            "-filter_complex",
            (
                f"[0:a]apad=whole_dur={video_dur:.3f}[a0];"
                f"{mix_inputs}:duration=first:normalize=0:dropout_transition=0,"
                "alimiter=limit=0.95[aout]"
            ),
            "-map",
            "[aout]",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(out_wav),
        ]
    )
    _run_ffmpeg(cmd)


def _srt_long_gaps(srt_path: Path | None, min_gap_sec: float = 0.7) -> list[float]:
    """Return timestamps where consecutive SRT subtitle blocks have a gap >= min_gap_sec."""
    if not srt_path or not srt_path.exists() or pysrt is None:
        return []
    try:
        subs = pysrt.open(str(srt_path), encoding="utf-8")
    except Exception:
        return []
    gaps: list[float] = []
    for a, b in zip(subs, subs[1:]):
        a_end = a.end.ordinal / 1000.0
        b_start = b.start.ordinal / 1000.0
        if (b_start - a_end) >= min_gap_sec:
            gaps.append(b_start)
    return gaps


def build_transition_plan(
    plan: VisualPlan,
    srt_path: Path | None = None,
) -> list[tuple[str, float]]:
    """Return per-boundary transition specs (transition_name, duration_sec) between beats."""
    gap_times = _srt_long_gaps(srt_path, min_gap_sec=0.7)
    transitions: list[tuple[str, float]] = []
    for i in range(len(plan.beats) - 1):
        nxt = plan.beats[i + 1]
        cur = plan.beats[i]
        has_long_gap = any(abs(g - nxt.start_sec) <= 0.35 for g in gap_times)
        if nxt.is_chapter_start or has_long_gap:
            tdur = 0.45 if min(cur.duration_sec, nxt.duration_sec) >= 1.1 else 0.25
            transitions.append(("fadeblack", tdur))
        else:
            tdur = 0.25 if min(cur.duration_sec, nxt.duration_sec) >= 0.7 else 0.0
            transitions.append(("fade", tdur))
    return transitions


def _concat_xfade_chunk(
    clips: list[Path],
    transitions: list[tuple[str, float]],
    out_mp4: Path,
    encoder_spec: dict[str, Any] | None = None,
) -> None:
    """Concatenate <= 18 clips with zero-drift tpad + xfade transitions."""
    if len(clips) == 1:
        _run_ffmpeg(["ffmpeg", "-y", "-i", str(clips[0]), "-c", "copy", str(out_mp4)])
        return

    enc = encoder_spec or detect_best_h264_encoder()
    durs = [max(0.1, _probe_duration(c)) for c in clips]
    in_cmd = ["ffmpeg", "-y"]
    for c in clips:
        in_cmd.extend(["-i", str(c)])

    filter_parts: list[str] = []
    # Pad outgoing clips by transition duration so xfade overlap never shortens total duration
    for idx in range(len(clips)):
        tdur = transitions[idx][1] if idx < len(transitions) else 0.0
        if tdur > 0.0:
            filter_parts.append(
                f"[{idx}:v]fps=30,format=yuv420p,tpad=stop_mode=clone:stop_duration={tdur:.3f}[p{idx}]"
            )
        else:
            filter_parts.append(f"[{idx}:v]fps=30,format=yuv420p[p{idx}]")

    cur_lbl = "[p0]"
    running_offset = 0.0
    for idx in range(len(clips) - 1):
        tname, tdur = transitions[idx]
        running_offset += durs[idx]
        if tdur <= 0.0:
            # Instant cut via 1-frame fade
            tdur = 0.034
        nxt_lbl = f"[p{idx + 1}]"
        out_lbl = "[vout]" if idx == len(clips) - 2 else f"[x{idx}]"
        filter_parts.append(
            f"{cur_lbl}{nxt_lbl}xfade=transition={tname}:duration={tdur:.3f}:offset={running_offset:.3f}{out_lbl}"
        )
        cur_lbl = out_lbl

    fc = ";".join(filter_parts)

    def _build_chunk_cmd(e: dict[str, Any]) -> list[str]:
        return [
            *in_cmd,
            "-filter_complex",
            fc,
            "-map",
            "[vout]",
            *e["encode_args"],
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-an",
            str(out_mp4),
        ]

    run_ffmpeg_with_hw_fallback(_build_chunk_cmd, enc)


def build_chapter_chunk_ranges(
    plan: VisualPlan,
    total_clips: int,
    max_chunk: int = 16,
) -> list[tuple[int, int]]:
    """Split clip indices [0, total_clips) into chapter-aligned chunks of <= max_chunk clips."""
    if total_clips <= max_chunk:
        return [(0, total_clips)] if total_clips > 0 else []

    ranges: list[tuple[int, int]] = []
    start = 0
    n_beats = len(plan.beats)
    for i in range(1, total_clips):
        is_ch = i < n_beats and bool(plan.beats[i].is_chapter_start)
        cur_len = i - start
        if cur_len >= max_chunk or (is_ch and cur_len >= 10):
            ranges.append((start, i))
            start = i
    if start < total_clips:
        ranges.append((start, total_clips))
    return ranges


def _concat_clips_with_xfade(
    all_clips: list[Path],
    plan: VisualPlan,
    srt_path: Path | None,
    video_only: Path,
    work_dir: Path,
    encoder_spec: dict[str, Any] | None = None,
) -> None:
    """Apply fade (0.25s) and chapter/gap fadeblack (0.45s) across chapter chunks in parallel."""
    transitions = build_transition_plan(plan, srt_path)
    # Pad transitions list if End Credits clip was appended
    while len(transitions) < max(0, len(all_clips) - 1):
        transitions.append(("fadeblack", 0.45))

    if len(all_clips) <= 1:
        _concat_xfade_chunk(all_clips, [], video_only, encoder_spec=encoder_spec)
        return

    enc = encoder_spec or detect_best_h264_encoder()
    ranges = build_chapter_chunk_ranges(plan, len(all_clips), max_chunk=16)
    if len(ranges) == 1:
        _concat_xfade_chunk(all_clips, transitions[: len(all_clips) - 1], video_only, encoder_spec=enc)
        return

    xfade_workers = 1 if is_low_cpu_mode() else 2
    logger.info(
        "Assembling %d chapter chunk(s) in parallel (max %d workers, encoder=%s)...",
        len(ranges),
        xfade_workers,
        enc["codec"],
    )
    chunk_tasks: list[tuple[int, list[Path], list[tuple[str, float]], Path]] = []
    for c_idx, (s_idx, e_idx) in enumerate(ranges):
        sub_clips = all_clips[s_idx:e_idx]
        sub_trans = transitions[s_idx : s_idx + len(sub_clips) - 1]
        c_mp4 = work_dir / f"xfade_chunk_{c_idx:02d}.mp4"
        chunk_tasks.append((c_idx, sub_clips, sub_trans, c_mp4))

    chunk_files: list[Path] = [t[3] for t in chunk_tasks]
    with concurrent.futures.ThreadPoolExecutor(max_workers=xfade_workers) as pool:
        futs = [
            pool.submit(_concat_xfade_chunk, sub_clips, sub_trans, c_mp4, enc)
            for _, sub_clips, sub_trans, c_mp4 in chunk_tasks
        ]
        for fut in futs:
            fut.result()

    concat_list = work_dir / "concat_beats.txt"
    concat_lines = [f"file '{p.resolve().as_posix()}'" for p in chunk_files]
    concat_list.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")
    _run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list),
            "-c",
            "copy",
            str(video_only),
        ]
    )


def run(
    episode_dir: Path,
    force: bool = False,
    encoder: str = "auto",
    draft: bool = False,
) -> None:
    t0 = time.perf_counter()
    is_draft = bool(draft) or (os.getenv("VIDEOGEN_DRAFT", "").strip() == "1")
    enc_pref = (encoder or os.getenv("VIDEOGEN_ENCODER", "auto")).strip().lower()
    enc_spec = detect_best_h264_encoder(preferred=enc_pref, draft=is_draft)

    brief_path = episode_dir / "brief.json"
    plan_path = episode_dir / "visual_plan.json"
    vo_path = episode_dir / "vo.wav"
    srt_path = episode_dir / "narasi.srt"
    final_path = episode_dir / ("final_output_draft.mp4" if is_draft else "final_output.mp4")
    work_dir = episode_dir / "work"

    for req in (brief_path, plan_path, vo_path):
        if not req.exists():
            raise FileNotFoundError(f"Required input missing: {req}")

    brief = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))
    plan = VisualPlan.model_validate_json(plan_path.read_text(encoding="utf-8"))
    exp_w, exp_h = resolve_canvas_size(brief.canvas_format)
    if is_draft:
        exp_w, exp_h = (720, 1280) if exp_h > exp_w else (1280, 720)

    if not force and _is_final_valid(final_path, plan.total_duration_sec, exp_w, exp_h):
        logger.info("Idempotent skip: %s already exists and is valid (%dx%d).", final_path.name, exp_w, exp_h)
        return

    beats_src_dir = (work_dir / "draft_beats") if is_draft else work_dir
    beat_clips: list[Path] = []
    for beat in plan.beats:
        clip = beats_src_dir / f"beat_{beat.beat_index:03d}.mp4"
        if not clip.exists() and is_draft:
            clip = work_dir / f"beat_{beat.beat_index:03d}.mp4"
        if not clip.exists():
            raise FileNotFoundError(f"Missing beat clip: {clip} (run 03_compose_beats.py first)")
        beat_clips.append(clip)

    all_clips = list(beat_clips)
    if brief.include_end_credits:
        attributions = _collect_attributions(plan, work_dir=work_dir)
        logger.info("Rendering End Credits clip (%ds, %d unique sources)...", int(END_CREDITS_SEC), len(attributions))
        credits_clip = _render_end_credits_clip(
            brief.title,
            attributions,
            work_dir,
            brief.canvas_format,
            brief.font_preset,
        )
        if is_draft:
            draft_credits = work_dir / "end_credits_draft.mp4"
            _run_ffmpeg(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(credits_clip),
                    "-vf",
                    f"scale={exp_w}:{exp_h}",
                    *enc_spec["encode_args"],
                    "-pix_fmt",
                    "yuv420p",
                    "-an",
                    str(draft_credits),
                ]
            )
            credits_clip = draft_credits
        all_clips.append(credits_clip)
    else:
        logger.info("Skipping End Credits (include_end_credits=False).")

    video_only = work_dir / ("video_only_draft.mp4" if is_draft else "video_only.mp4")
    logger.info("Assembling %d clips with cinematic xfade/fadeblack transitions...", len(all_clips))
    try:
        _concat_clips_with_xfade(
            all_clips,
            plan,
            srt_path if srt_path.exists() else None,
            video_only,
            work_dir,
            encoder_spec=enc_spec,
        )
    except Exception as exc:
        logger.warning("xfade transition assembly fallback to concat demuxer (%s)", exc)
        concat_list = work_dir / "concat_beats.txt"
        concat_lines = [f"file '{p.resolve().as_posix()}'" for p in all_clips]
        concat_list.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")
        _run_ffmpeg(
            [
                "ffmpeg",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-c",
                "copy",
                str(video_only),
            ]
        )

    video_track = video_only
    if brief.burn_subtitles and srt_path.exists():
        ass_path = work_dir / "subtitles.ass"
        hl_mode = brief.subtitle_highlight_mode or (
            "karaoke" if brief.canvas_format == "portrait" else "keyword"
        )
        build_subtitle_ass(
            srt_path,
            ass_path,
            canvas_format=brief.canvas_format,
            highlight_mode=hl_mode,
            episode_dir=episode_dir,
        )
        video_subbed = work_dir / "video_subbed.mp4"
        logger.info("Burning subtitles (%s) into %dx%d video via ASS safe-zone...", hl_mode, exp_w, exp_h)
        # Use relative paths with cwd=episode_dir to avoid Windows drive-letter escaping bugs in FFmpeg ass filter
        _run_ffmpeg(
            [
                "ffmpeg",
                "-y",
                "-i",
                "work/video_only.mp4",
                "-vf",
                "ass=work/subtitles.ass",
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-rc-lookahead",
                "10",
                "-preset",
                "medium",
                "-crf",
                "20",
                "-pix_fmt",
                "yuv420p",
                "-an",
                "work/video_subbed.mp4",
            ],
            cwd=episode_dir,
        )
        video_track = video_subbed
    elif srt_path.exists():
        logger.info(
            "Clean 16:9 render (burn_subtitles=False): upload %s directly to YouTube Studio CC.",
            srt_path,
        )

    video_dur = _probe_duration(video_track)
    mixed_audio = work_dir / "mixed_audio.wav"
    mix_episode_audio(vo_path, brief, plan, video_dur, mixed_audio, episode_dir=episode_dir, force=force)

    logger.info("Muxing final_output.mp4...")
    _run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(video_track),
            "-i",
            str(mixed_audio),
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            "-movflags",
            "+faststart",
            str(final_path),
        ]
    )

    unique_assets = list(dict.fromkeys(b.asset_filename for b in plan.beats))
    if brief.upload_target == "youtube_shorts" and brief.companion_of:
        logger.info(
            "Companion Short (companion_of=%s): skipping usage_history update to preserve long-form quota.",
            brief.companion_of,
        )
    else:
        _update_usage_history(brief.episode_id, unique_assets)

    elapsed = time.perf_counter() - t0
    logger.info(
        "Assembly complete in %.2fs -> %s (duration=%.2fs)",
        elapsed,
        final_path,
        _probe_duration(final_path),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Assemble final_output.mp4 from beat clips, VO, and BGM.")
    parser.add_argument("--episode", required=True, type=Path, help="Path to episode directory")
    parser.add_argument("--force", action="store_true", help="Overwrite existing final_output.mp4")
    parser.add_argument("--encoder", choices=["auto", "cpu", "nvenc", "qsv", "amf"], default="auto")
    parser.add_argument("--draft", action="store_true", help="Fast 720p ultrafast draft render")
    args = parser.parse_args()

    run(args.episode.resolve(), force=args.force, encoder=args.encoder, draft=args.draft)


if __name__ == "__main__":
    main()
