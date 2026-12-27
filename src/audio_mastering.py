"""3-Layer Cinematic Audio & Mastering Engine (VO -18 LUFS, Sub-Ambience, Micro-SFX)."""

from __future__ import annotations

import json
import logging
import subprocess
import wave
from pathlib import Path
from typing import Any, Literal

import numpy as np

from src.editorial_router import resolve_sfx_cue_file, write_manual_assets_manifest

logger = logging.getLogger("src.audio_mastering")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ASSETS_SFX_DIR = PROJECT_ROOT / "assets" / "sfx"
SAMPLE_RATE = 48000


def _run_ffmpeg(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg audio command failed: {proc.stderr[-600:]}")


def _write_stereo_wav(path: Path, samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(samples, -0.98, 0.98)
    pcm = (clipped * 32767.0).astype(np.int16)
    if pcm.ndim == 1:
        pcm = np.column_stack([pcm, pcm])
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return path


def master_vo_18lufs(vo_wav: Path, out_m4a: Path, force: bool = False) -> Path:
    """Master narration VO to -18 LUFS with warmth EQ, gentle compression, and true-peak limit."""
    if not vo_wav.exists():
        raise FileNotFoundError(f"VO WAV not found: {vo_wav}")
    out_m4a.parent.mkdir(parents=True, exist_ok=True)
    if not force and out_m4a.exists() and out_m4a.stat().st_size > 1024:
        return out_m4a

    af_chain = (
        "highpass=f=75,"
        "equalizer=f=3000:t=q:w=1.2:g=1.5,"
        "equalizer=f=6500:t=q:w=1.5:g=-1.5,"
        "acompressor=threshold=-18dB:ratio=2.5:attack=15:release=180,"
        "loudnorm=I=-18:TP=-1.5:LRA=9"
    )
    _run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(vo_wav),
            "-af",
            af_chain,
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            "2",
            str(out_m4a),
        ]
    )
    logger.info("Mastered VO (-18 LUFS) -> %s", out_m4a.name)
    return out_m4a


def build_sub_ambience_bed(
    duration_sec: float,
    out_m4a: Path,
    external_audio: Path | None = None,
    target_db: float = -28.0,
    force: bool = False,
) -> Path:
    """Create atmospheric non-music sub-ambience bed (-26 to -30 dB below VO)."""
    out_m4a.parent.mkdir(parents=True, exist_ok=True)
    if not force and out_m4a.exists() and out_m4a.stat().st_size > 1024:
        return out_m4a

    dur = max(1.0, float(duration_sec))
    fade_out_start = max(0.0, dur - 2.5)
    fade_filter = f"afade=t=in:st=0:d=1.5,afade=t=out:st={fade_out_start:.3f}:d=2.5"

    if external_audio and external_audio.exists():
        _run_ffmpeg(
            [
                "ffmpeg",
                "-y",
                "-stream_loop",
                "-1",
                "-i",
                str(external_audio),
                "-t",
                f"{dur:.3f}",
                "-af",
                f"{fade_filter},volume=-18dB",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-ar",
                str(SAMPLE_RATE),
                "-ac",
                "2",
                str(out_m4a),
            ]
        )
        logger.info("Built external sub-ambience bed -> %s", out_m4a.name)
        return out_m4a

    # Procedural documentary dark sub-drone + filtered brown/pink air bed (55-220 Hz, slow LFO)
    rng = np.random.default_rng(1894)
    n_samples = int(round(dur * SAMPLE_RATE))
    t = np.linspace(0.0, dur, n_samples, endpoint=False, dtype=np.float32)

    # Low harmonic sub-drone (58 Hz + subtle 116 Hz + 87 Hz fifth-free dark rumble)
    lfo = 0.72 + 0.28 * np.sin(2.0 * np.pi * 0.08 * t)
    drone = (
        0.55 * np.sin(2.0 * np.pi * 58.0 * t)
        + 0.22 * np.sin(2.0 * np.pi * 116.0 * t + 0.4)
        + 0.12 * np.sin(2.0 * np.pi * 174.0 * t + 1.1)
    ) * lfo

    # Filtered brown noise for gentle atmospheric room air
    white = rng.standard_normal(n_samples).astype(np.float32)
    brown = np.cumsum(white)
    brown -= np.mean(brown)
    max_b = float(np.max(np.abs(brown))) or 1.0
    brown = (brown / max_b) * 0.65

    left = 0.55 * drone + 0.45 * brown
    right = 0.55 * drone + 0.45 * np.roll(brown, int(0.017 * SAMPLE_RATE))

    # Scale to target dBFS (~ -28 dB so it sits -26 to -30 dB under -18 LUFS VO)
    gain = float(10.0 ** (target_db / 20.0))
    stereo = np.column_stack([left * gain, right * gain])

    tmp_wav = out_m4a.with_suffix(".tmp.wav")
    try:
        _write_stereo_wav(tmp_wav, stereo, SAMPLE_RATE)
        _run_ffmpeg(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(tmp_wav),
                "-af",
                f"highpass=f=45,lowpass=f=220,{fade_filter}",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-ar",
                str(SAMPLE_RATE),
                "-ac",
                "2",
                str(out_m4a),
            ]
        )
    finally:
        tmp_wav.unlink(missing_ok=True)

    logger.info("Built procedural documentary sub-ambience bed (%.1fdB) -> %s", target_db, out_m4a.name)
    return out_m4a


def generate_procedural_sfx_wav(
    kind: Literal["cos", "chapt"],
    out_wav: Path,
    force: bool = False,
) -> Path:
    """Generate procedural non-music documentary SFX WAV ('cos' whoosh or 'chapt' sub-boom)."""
    if not force and out_wav.exists() and out_wav.stat().st_size > 512:
        return out_wav

    rng = np.random.default_rng(42 if kind == "cos" else 99)
    if kind == "cos":
        dur = 0.60
        n = int(round(dur * SAMPLE_RATE))
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        env = np.sin(np.pi * (t / dur)) ** 1.7
        noise = rng.standard_normal(n).astype(np.float32)
        # Soft lowpass smoothing via moving average
        kernel = np.ones(24, dtype=np.float32) / 24.0
        smooth = np.convolve(noise, kernel, mode="same")
        air = smooth * env
        peak = float(np.max(np.abs(air))) or 1.0
        amp = float(10.0 ** (-16.0 / 20.0))
        sig = (air / peak) * amp
        stereo = np.column_stack([sig, np.roll(sig, 180)])
    else:
        dur = 1.20
        n = int(round(dur * SAMPLE_RATE))
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        # Pitch-drop sub-boom (64 Hz -> 36 Hz)
        freq = 36.0 + 28.0 * np.exp(-t * 4.5)
        phase = 2.0 * np.pi * np.cumsum(freq) / SAMPLE_RATE
        attack = np.minimum(1.0, t / 0.025)
        decay = np.exp(-t * 3.1)
        boom = np.sin(phase) * attack * decay
        peak = float(np.max(np.abs(boom))) or 1.0
        amp = float(10.0 ** (-14.0 / 20.0))
        sig = (boom / peak) * amp
        stereo = np.column_stack([sig, sig])

    return _write_stereo_wav(out_wav, stereo, SAMPLE_RATE)


def _render_sfx_timeline_m4a(
    cues_sec: list[float],
    sfx_wav: Path,
    duration_sec: float,
    out_m4a: Path,
    gain_db: float = 0.0,
) -> Path:
    """Place SFX WAV at exact timestamps onto a silent timeline of duration_sec."""
    out_m4a.parent.mkdir(parents=True, exist_ok=True)
    dur = max(1.0, float(duration_sec))
    valid_cues = sorted({round(max(0.0, float(c)), 3) for c in cues_sec if 0.0 <= float(c) < dur - 0.1})

    if not valid_cues:
        _run_ffmpeg(
            [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"anullsrc=r={SAMPLE_RATE}:cl=stereo",
                "-t",
                f"{dur:.3f}",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                str(out_m4a),
            ]
        )
        return out_m4a

    # Build delayed streams + silent base so total duration is exact
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-t",
        f"{dur:.3f}",
        "-i",
        f"anullsrc=r={SAMPLE_RATE}:cl=stereo",
    ]
    filter_parts: list[str] = []
    mix_labels = ["[0:a]"]
    # Cap simultaneous ffmpeg inputs to 40 cues for command-line safety
    for idx, cue_s in enumerate(valid_cues[:40], start=1):
        cmd.extend(["-i", str(sfx_wav)])
        delay_ms = int(round(cue_s * 1000.0))
        lbl = f"[s{idx}]"
        filter_parts.append(f"[{idx}:a]adelay={delay_ms}|{delay_ms}{lbl}")
        mix_labels.append(lbl)

    vol_suffix = f",volume={gain_db:.1f}dB" if abs(gain_db) > 0.05 else ""
    mix_expr = (
        f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:normalize=0"
        f"{vol_suffix},alimiter=limit=0.95[out]"
    )
    filter_parts.append(mix_expr)

    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[out]",
            "-t",
            f"{dur:.3f}",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            "2",
            str(out_m4a),
        ]
    )
    _run_ffmpeg(cmd)
    return out_m4a


def build_micro_sfx_tracks(
    episode_dir: Path,
    duration_sec: float,
    beats: list[dict[str, Any]] | None = None,
    chapter_timestamps: list[float] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Generate sfx_transitions.m4a ('cos'), sfx_chapters.m4a ('chapt'), and sfx_manifest.json."""
    audio_dir = episode_dir / "work" / "audio"
    sfx_lib_dir = audio_dir / "sfx_lib"
    audio_dir.mkdir(parents=True, exist_ok=True)
    sfx_lib_dir.mkdir(parents=True, exist_ok=True)

    trans_m4a = audio_dir / "sfx_transitions.m4a"
    chapt_m4a = audio_dir / "sfx_chapters.m4a"
    manifest_path = audio_dir / "sfx_manifest.json"

    if (
        not force
        and trans_m4a.exists()
        and chapt_m4a.exists()
        and manifest_path.exists()
        and trans_m4a.stat().st_size > 512
    ):
        return json.loads(manifest_path.read_text(encoding="utf-8"))

    # Resolve chapter timestamps
    if chapter_timestamps is None:
        ch_json = episode_dir / "chapter_timestamps.json"
        if ch_json.exists():
            try:
                raw = json.loads(ch_json.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    chapter_timestamps = [float(item.get("start_sec", 0.0)) for item in raw if isinstance(item, dict)]
                elif isinstance(raw, dict):
                    chapter_timestamps = [float(item.get("start_sec", 0.0)) for item in raw.get("chapters", [])]
            except Exception:
                chapter_timestamps = []
        else:
            chapter_timestamps = []

    if not chapter_timestamps and beats:
        chapter_timestamps = [
            float(b.get("start_sec", 0.0))
            for b in beats
            if b.get("is_chapter_start") and float(b.get("start_sec", 0.0)) >= 0.0
        ]

    # Resolve transition ('cos') cues: Moment-Locks + Remotion diagrams
    cos_cues: list[float] = []
    if beats:
        for b in beats:
            st = float(b.get("start_sec", 0.0))
            if st < 0.2:
                continue
            is_diag = b.get("asset_type") == "motion_diagram" or b.get("media_type") == "motion_diagram"
            is_hero = bool(b.get("is_hero_moment"))
            if is_diag or is_hero:
                if not cos_cues or (st - cos_cues[-1]) >= 1.2:
                    cos_cues.append(st)

    # Choose local SFX WAV if present, else procedural
    cos_wav = ASSETS_SFX_DIR / "cos.wav"
    if not cos_wav.exists():
        cos_wav = generate_procedural_sfx_wav("cos", sfx_lib_dir / "cos.wav", force=force)

    chapt_wav = ASSETS_SFX_DIR / "chapt.wav"
    if not chapt_wav.exists():
        chapt_wav = generate_procedural_sfx_wav("chapt", sfx_lib_dir / "chapt.wav", force=force)

    _render_sfx_timeline_m4a(cos_cues, cos_wav, duration_sec, trans_m4a, gain_db=-6.0)
    _render_sfx_timeline_m4a(chapter_timestamps or [], chapt_wav, duration_sec, chapt_m4a)

    manifest = {
        "duration_sec": round(duration_sec, 3),
        "cos_wav": str(cos_wav),
        "chapt_wav": str(chapt_wav),
        "sfx_transitions_m4a": str(trans_m4a),
        "sfx_chapters_m4a": str(chapt_m4a),
        "cos_cues_sec": [round(c, 3) for c in cos_cues],
        "chapter_cues_sec": [round(float(c), 3) for c in (chapter_timestamps or [])],
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    logger.info(
        "Built micro-SFX tracks: %d 'cos' cues, %d 'chapt' cues.",
        len(manifest["cos_cues_sec"]),
        len(manifest["chapter_cues_sec"]),
    )
    return manifest


def build_editorial_sfx_track(
    episode_dir: Path,
    duration_sec: float,
    beats: list[dict[str, Any]],
    force: bool = False,
) -> dict[str, Any]:
    """Place per-segment editorial sfx_cue audio files at beat start_sec and log missing SFX cues."""
    audio_dir = episode_dir / "work" / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    out_m4a = audio_dir / "sfx_editorial_cues.m4a"
    manifest_path = audio_dir / "sfx_editorial_manifest.json"

    if not force and out_m4a.exists() and manifest_path.exists() and out_m4a.stat().st_size > 512:
        cached = json.loads(manifest_path.read_text(encoding="utf-8"))
        return {
            "sfx_editorial_m4a": out_m4a,
            "placed_cues": cached.get("placed_cues", []),
            "missing_sfx": cached.get("missing_sfx", []),
        }

    dur = max(1.0, float(duration_sec))
    search_dirs = [episode_dir / "assets" / "sfx", ASSETS_SFX_DIR]
    placed_cues: list[dict[str, Any]] = []
    missing_sfx: list[dict[str, Any]] = []
    resolved_pairs: list[tuple[float, Path]] = []
    seen_segment_ids: set[str] = set()

    for b in beats:
        cue = str(b.get("sfx_cue") or "").strip()
        if not cue:
            continue
        seg_id = str(b.get("segment_id") or "").strip()
        if seg_id:
            if seg_id in seen_segment_ids:
                continue
            seen_segment_ids.add(seg_id)
        st = max(0.0, float(b.get("start_sec", 0.0)))
        if st >= dur - 0.05:
            continue
        found = resolve_sfx_cue_file(cue, search_dirs)
        if found is not None:
            resolved_pairs.append((st, found))
            placed_cues.append(
                {
                    "segment_id": seg_id or f"B{b.get('beat_index', 0)}",
                    "sfx_cue": cue,
                    "start_sec": round(st, 3),
                    "file": str(found),
                }
            )
        else:
            import re as _re

            clean_slug = _re.sub(r"[^a-z0-9_]+", "_", cue.lower()).strip("_") or "sfx"
            missing_sfx.append(
                {
                    "segment_id": seg_id or f"B{b.get('beat_index', 0)}",
                    "sfx_cue": cue,
                    "start_sec": round(st, 3),
                    "expected_path": f"assets/sfx/{clean_slug}.wav",
                }
            )

    write_manual_assets_manifest(episode_dir, missing_sfx=missing_sfx)

    if not resolved_pairs:
        _run_ffmpeg(
            [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"anullsrc=r={SAMPLE_RATE}:cl=stereo",
                "-t",
                f"{dur:.3f}",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                str(out_m4a),
            ]
        )
    else:
        cmd = [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-t",
            f"{dur:.3f}",
            "-i",
            f"anullsrc=r={SAMPLE_RATE}:cl=stereo",
        ]
        filter_parts: list[str] = []
        mix_labels = ["[0:a]"]
        for idx, (st_sec, sfx_p) in enumerate(resolved_pairs[:40], start=1):
            cmd.extend(["-i", str(sfx_p)])
            delay_ms = int(round(st_sec * 1000.0))
            lbl = f"[es{idx}]"
            filter_parts.append(f"[{idx}:a]adelay={delay_ms}|{delay_ms},volume=-4dB{lbl}")
            mix_labels.append(lbl)
        filter_parts.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:normalize=0,alimiter=limit=0.95[out]"
        )
        cmd.extend(
            [
                "-filter_complex",
                ";".join(filter_parts),
                "-map",
                "[out]",
                "-t",
                f"{dur:.3f}",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-ar",
                str(SAMPLE_RATE),
                "-ac",
                "2",
                str(out_m4a),
            ]
        )
        _run_ffmpeg(cmd)

    manifest_obj = {
        "duration_sec": round(dur, 3),
        "placed_cues": placed_cues,
        "missing_sfx": missing_sfx,
    }
    manifest_path.write_text(json.dumps(manifest_obj, indent=2), encoding="utf-8")
    logger.info(
        "Editorial SFX track: %d cue(s) placed, %d missing logged to manual_assets_manifest.json.",
        len(placed_cues),
        len(missing_sfx),
    )
    return {
        "sfx_editorial_m4a": out_m4a,
        "placed_cues": placed_cues,
        "missing_sfx": missing_sfx,
    }


def build_3layer_audio_master(
    episode_dir: Path,
    vo_wav: Path,
    duration_sec: float,
    external_ambience: Path | None = None,
    beats: list[dict[str, Any]] | None = None,
    chapter_timestamps: list[float] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Build all 3 audio layers for both FFmpeg assembly and CapCut Draft Export."""
    audio_dir = episode_dir / "work" / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    vo_m4a = master_vo_18lufs(vo_wav, audio_dir / "vo_mastered_18lufs.m4a", force=force)
    amb_m4a = build_sub_ambience_bed(
        duration_sec,
        audio_dir / "sub_ambience_bed.m4a",
        external_audio=external_ambience,
        force=force,
    )
    sfx_manifest = build_micro_sfx_tracks(
        episode_dir,
        duration_sec,
        beats=beats,
        chapter_timestamps=chapter_timestamps,
        force=force,
    )
    result: dict[str, Any] = {
        "vo_m4a": vo_m4a,
        "ambience_m4a": amb_m4a,
        "sfx_transitions_m4a": Path(sfx_manifest["sfx_transitions_m4a"]),
        "sfx_chapters_m4a": Path(sfx_manifest["sfx_chapters_m4a"]),
        "sfx_manifest": sfx_manifest,
    }
    if beats and any(b.get("sfx_cue") for b in beats):
        ed_res = build_editorial_sfx_track(episode_dir, duration_sec, beats=beats, force=force)
        result["sfx_editorial_m4a"] = ed_res["sfx_editorial_m4a"]
        result["editorial_sfx_manifest"] = ed_res
    return result
