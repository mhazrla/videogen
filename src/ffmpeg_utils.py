"""FFmpeg hardware encoder detection and resilient execution helpers."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger("src.ffmpeg_utils")

_CACHE_LOCK = threading.Lock()
_ENCODER_CACHE: dict[tuple[str, bool, bool], dict[str, Any]] = {}


def is_low_cpu_mode() -> bool:
    """Return True when VIDEOGEN_LOW_CPU is enabled."""
    return os.getenv("VIDEOGEN_LOW_CPU", "").strip().lower() in ("1", "true", "yes", "on")


def ffmpeg_low_cpu_args() -> list[str]:
    """Return FFmpeg thread-cap args when low-CPU mode is active."""
    if not is_low_cpu_mode():
        return []
    return ["-threads", "2", "-filter_threads", "2", "-filter_complex_threads", "2"]


def inject_ffmpeg_low_cpu_args(cmd: list[str]) -> list[str]:
    """Inject FFmpeg thread/filter-thread caps if low-CPU mode is active."""
    if not is_low_cpu_mode() or not cmd:
        return list(cmd)
    exe = Path(str(cmd[0])).name.lower()
    if not exe.startswith("ffmpeg"):
        return list(cmd)
    if "-filter_threads" in cmd:
        return list(cmd)
    extra = ffmpeg_low_cpu_args()
    out = list(cmd)
    insert_at = 2 if len(out) > 1 and out[1] == "-y" else 1
    out[insert_at:insert_at] = extra
    return out


def subprocess_low_cpu_kwargs() -> dict[str, Any]:
    """Return Windows BELOW_NORMAL_PRIORITY_CLASS kwargs when low-CPU mode is active."""
    if is_low_cpu_mode() and sys.platform == "win32" and hasattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS"):
        return {"creationflags": subprocess.BELOW_NORMAL_PRIORITY_CLASS}
    return {}


def _cpu_spec(draft: bool = False) -> dict[str, Any]:
    threads = "2" if is_low_cpu_mode() else "0"
    if draft:
        return {
            "codec": "libx264",
            "encode_args": ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-threads", threads],
            "is_hardware": False,
            "label": "libx264 (CPU draft ultrafast)",
        }
    return {
        "codec": "libx264",
        "encode_args": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-threads", threads],
        "is_hardware": False,
        "label": "libx264 (CPU veryfast)",
    }


def _probe_encoder(codec: str, extra_args: list[str]) -> bool:
    """Run a 0.5-second FFmpeg null encode probe to verify encoder availability."""
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=1280x720:r=30:d=0.5",
        "-c:v",
        codec,
        *extra_args,
        "-pix_fmt",
        "yuv420p",
        "-f",
        "null",
        "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
        return proc.returncode == 0
    except Exception:
        return False


def detect_best_h264_encoder(
    preferred: str | None = None,
    draft: bool | None = None,
) -> dict[str, Any]:
    """Detect and cache the fastest working H.264 encoder (NVENC -> QSV -> AMF -> libx264)."""
    pref = (preferred or os.getenv("VIDEOGEN_ENCODER", "auto")).strip().lower()
    if pref not in ("auto", "cpu", "nvenc", "qsv", "amf"):
        pref = "auto"
    is_draft = bool(draft) if draft is not None else (os.getenv("VIDEOGEN_DRAFT", "").strip() == "1")
    low_cpu = is_low_cpu_mode()

    cache_key = (pref, is_draft, low_cpu)
    with _CACHE_LOCK:
        cached = _ENCODER_CACHE.get(cache_key)
        if cached is not None:
            return dict(cached)

    if pref == "cpu":
        spec = _cpu_spec(draft=is_draft)
    else:
        candidates: list[tuple[str, str, list[str]]] = [
            (
                "nvenc",
                "h264_nvenc",
                ["-preset", "p1" if is_draft else "p4", "-cq", "24" if is_draft else "20"],
            ),
            (
                "qsv",
                "h264_qsv",
                ["-preset", "veryfast" if is_draft else "faster", "-global_quality", "24" if is_draft else "20"],
            ),
            (
                "amf",
                "h264_amf",
                ["-quality", "speed" if is_draft else "balanced", "-rc", "cqp", "-qp_i", "20", "-qp_p", "20"],
            ),
        ]
        if pref in ("nvenc", "qsv", "amf"):
            candidates = [c for c in candidates if c[0] == pref]

        spec = _cpu_spec(draft=is_draft)
        for short_name, codec, args in candidates:
            if _probe_encoder(codec, args):
                spec = {
                    "codec": codec,
                    "encode_args": ["-c:v", codec, *args],
                    "is_hardware": True,
                    "label": f"{codec} ({short_name.upper()} hardware)",
                }
                break

    with _CACHE_LOCK:
        _ENCODER_CACHE[cache_key] = dict(spec)
    logger.info("Selected H.264 encoder: %s", spec["label"])
    return dict(spec)


def clear_encoder_cache() -> None:
    with _CACHE_LOCK:
        _ENCODER_CACHE.clear()


def run_ffmpeg_with_hw_fallback(
    build_cmd_fn: Callable[[dict[str, Any]], list[str]],
    encoder_spec: dict[str, Any],
    cwd: Path | None = None,
) -> None:
    """Execute FFmpeg command; if a hardware encoder fails mid-run, fall back cleanly to libx264."""
    sp_kwargs = subprocess_low_cpu_kwargs()
    cmd = inject_ffmpeg_low_cpu_args(build_cmd_fn(encoder_spec))
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(cwd) if cwd else None, **sp_kwargs)
    if proc.returncode == 0:
        return
    if encoder_spec.get("is_hardware"):
        logger.warning(
            "Hardware encoder %s failed (exit=%d); falling back to CPU libx264: %s",
            encoder_spec.get("codec"),
            proc.returncode,
            (proc.stderr or "")[-300:],
        )
        cpu = _cpu_spec(draft=("ultrafast" in " ".join(encoder_spec.get("encode_args", []))))
        cpu_cmd = inject_ffmpeg_low_cpu_args(build_cmd_fn(cpu))
        proc2 = subprocess.run(cpu_cmd, capture_output=True, text=True, cwd=str(cwd) if cwd else None, **sp_kwargs)
        if proc2.returncode == 0:
            return
        raise RuntimeError(
            f"FFmpeg CPU fallback failed ({proc2.returncode}):\n{proc2.stderr[-1200:]}"
        )
    raise RuntimeError(f"FFmpeg failed ({proc.returncode}):\n{proc.stderr[-1200:]}")
