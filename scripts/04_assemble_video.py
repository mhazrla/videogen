"""Stage 04: Assemble beat clips + optional End Credits + burn-in subtitles + VO + BGM."""

from __future__ import annotations

import argparse
import logging
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.cinematic_polish import ensure_starter_sfx
from src.fetchers.base import meta_path_for
from src.overlay_builder import build_end_credits, build_subtitle_ass, resolve_canvas_size
from src.schemas import AssetMetadata, BriefConfig, UsageHistory, VisualPlan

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
    res = subprocess.run(cmd, capture_output=True, text=True, cwd=str(cwd) if cwd else None)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg failed:\n{' '.join(cmd)}\n{res.stderr}")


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


def _collect_attributions(plan: VisualPlan) -> list[AssetMetadata]:
    seen: set[str] = set()
    attributions: list[AssetMetadata] = []
    for beat in plan.beats:
        if beat.asset_filename in seen:
            continue
        seen.add(beat.asset_filename)
        mpath = meta_path_for(VAULT_MEDIA_DIR / beat.asset_filename)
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
) -> None:
    """Mix VO + optional BGM/Ambient/RoomTone + Auto Foley SFX with normalize=0 and alimiter."""
    bed_file = resolve_background_audio(brief)
    use_room_tone = (
        brief.audio_mode == "ambient_sfx"
        and bed_file is None
        and brief.enable_room_tone_fallback
    )
    sfx_cues = _collect_sfx_cues(brief, plan)

    cmd = ["ffmpeg", "-y", "-i", str(vo_path)]
    filter_parts = [f"[0:a]apad=whole_dur={video_dur:.3f},aformat=channel_layouts=stereo[vo]"]
    mix_labels = ["[vo]"]
    next_idx = 1

    if bed_file is not None:
        cmd.extend(["-stream_loop", "-1", "-i", str(bed_file)])
        fade_out_start = max(0.0, video_dur - 2.0)
        filter_parts.append(
            f"[{next_idx}:a]atrim=0:{video_dur:.3f},volume=-24dB,"
            f"afade=t=in:st=0:d=2,afade=t=out:st={fade_out_start:.3f}:d=2,"
            f"aformat=channel_layouts=stereo[bed]"
        )
        mix_labels.append("[bed]")
        next_idx += 1
    elif use_room_tone:
        logger.info("Using warm non-music room tone fallback (-34dB) for ambient_sfx.")
        cmd.extend(["-f", "lavfi", "-i", f"anoisesrc=color=brown:r=48000:d={video_dur:.3f}"])
        filter_parts.append(
            f"[{next_idx}:a]lowpass=f=280,highpass=f=45,volume=-34dB,aformat=channel_layouts=stereo[bed]"
        )
        mix_labels.append("[bed]")
        next_idx += 1

    for c_idx, (sfx_path, delay_ms, vol) in enumerate(sfx_cues):
        cmd.extend(["-i", str(sfx_path)])
        lbl = f"[sfx{c_idx}]"
        filter_parts.append(
            f"[{next_idx}:a]volume={vol},adelay={delay_ms}|{delay_ms},aformat=channel_layouts=stereo{lbl}"
        )
        mix_labels.append(lbl)
        next_idx += 1

    if len(mix_labels) == 1:
        filter_parts.append("[vo]alimiter=limit=0.95[aout]")
    else:
        filter_parts.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:normalize=0:dropout_transition=0,"
            f"alimiter=limit=0.95[aout]"
        )

    logger.info(
        "Mixing audio (mode=%s, bed=%s, room_tone=%s, sfx_cues=%d)...",
        brief.audio_mode,
        bed_file.name if bed_file else "none",
        use_room_tone,
        len(sfx_cues),
    )
    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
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


def run(episode_dir: Path, force: bool = False) -> None:
    t0 = time.perf_counter()
    brief_path = episode_dir / "brief.json"
    plan_path = episode_dir / "visual_plan.json"
    vo_path = episode_dir / "vo.wav"
    srt_path = episode_dir / "narasi.srt"
    final_path = episode_dir / "final_output.mp4"
    work_dir = episode_dir / "work"

    for req in (brief_path, plan_path, vo_path):
        if not req.exists():
            raise FileNotFoundError(f"Required input missing: {req}")

    brief = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))
    plan = VisualPlan.model_validate_json(plan_path.read_text(encoding="utf-8"))
    exp_w, exp_h = resolve_canvas_size(brief.canvas_format)

    if not force and _is_final_valid(final_path, plan.total_duration_sec, exp_w, exp_h):
        logger.info("Idempotent skip: final_output.mp4 already exists and is valid (%dx%d).", exp_w, exp_h)
        return

    beat_clips: list[Path] = []
    for beat in plan.beats:
        clip = work_dir / f"beat_{beat.beat_index:03d}.mp4"
        if not clip.exists():
            raise FileNotFoundError(f"Missing beat clip: {clip} (run 03_compose_beats.py first)")
        beat_clips.append(clip)

    all_clips = list(beat_clips)
    if brief.include_end_credits:
        attributions = _collect_attributions(plan)
        logger.info("Rendering End Credits clip (%ds, %d unique sources)...", int(END_CREDITS_SEC), len(attributions))
        credits_clip = _render_end_credits_clip(
            brief.title,
            attributions,
            work_dir,
            brief.canvas_format,
            brief.font_preset,
        )
        all_clips.append(credits_clip)
    else:
        logger.info("Skipping End Credits (include_end_credits=False).")

    concat_list = work_dir / "concat_beats.txt"
    concat_lines = [f"file '{p.resolve().as_posix()}'" for p in all_clips]
    concat_list.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")

    video_only = work_dir / "video_only.mp4"
    logger.info("Concatenating %d clips via FFmpeg concat demuxer (-c copy)...", len(all_clips))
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
        build_subtitle_ass(srt_path, ass_path, canvas_format=brief.canvas_format)
        video_subbed = work_dir / "video_subbed.mp4"
        logger.info("Burning subtitles into %dx%d video via ASS safe-zone...", exp_w, exp_h)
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

    video_dur = _probe_duration(video_track)
    mixed_audio = work_dir / "mixed_audio.wav"
    mix_episode_audio(vo_path, brief, plan, video_dur, mixed_audio)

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
    args = parser.parse_args()

    run(args.episode.resolve(), force=args.force)


if __name__ == "__main__":
    main()
