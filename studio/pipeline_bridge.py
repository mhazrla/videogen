"""Bridge connecting Studio JobManager / CLI to scripts/00a..04 with checkpoints & live logs."""

from __future__ import annotations

import logging
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import studio.config as cfg

logger = logging.getLogger(__name__)

STAGES: list[tuple[str, str, str]] = [
    ("00a", "scripts/00a_generate_script.py", "Generate Outline & Narration"),
    ("00b", "scripts/00b_generate_vo.py", "Generate Voice-Over (edge-tts)"),
    ("00c", "scripts/00c_generate_srt.py", "Generate Subtitles (faster-whisper)"),
    ("01a", "scripts/01a_fetch_assets.py", "Fetch Public Domain Assets"),
    ("01b", "scripts/01b_filter_assets.py", "Filter & Normalize Assets"),
    ("02", "scripts/02_visual_matcher.py", "Semantic Visual Matching (OpenCLIP)"),
    ("03", "scripts/03_compose_beats.py", "Compose Beat Clips"),
    ("04", "scripts/04_assemble_video.py", "Assemble Final Video"),
]


def _append_pipeline_log(episode_dir: Path, message: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_path = episode_dir / "pipeline.log"
    with log_path.open("a", encoding="utf-8") as f:
        f.write(f"[{ts}] {message}\n")


def run_pipeline_stages(
    episode_dir: Path,
    start_from: str = "00a",
    stop_after: Optional[str] = None,
    force: bool = False,
    clean_work: bool = False,
    job_ctx: Any = None,
) -> dict[str, Any]:
    """Execute pipeline scripts sequentially from start_from up to stop_after."""
    ep_dir = episode_dir.resolve()
    if not (ep_dir / "brief.json").exists():
        raise FileNotFoundError(f"brief.json not found in {ep_dir}")

    stage_ids = [s[0] for s in STAGES]
    if start_from not in stage_ids:
        raise ValueError(f"Invalid start_from: {start_from!r}")
    if stop_after is not None and stop_after not in stage_ids:
        raise ValueError(f"Invalid stop_after: {stop_after!r}")

    start_idx = stage_ids.index(start_from)
    end_idx = stage_ids.index(stop_after) if stop_after else len(STAGES) - 1
    if end_idx < start_idx:
        raise ValueError(f"stop_after ({stop_after}) cannot precede start_from ({start_from}).")

    selected = STAGES[start_idx : end_idx + 1]
    python_exe = cfg.PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
    if not python_exe.exists():
        python_exe = Path(sys.executable)

    _append_pipeline_log(
        ep_dir,
        f"START BRIDGE | start_from={start_from} | stop_after={stop_after or 'END'} | force={force}",
    )

    t_total = time.perf_counter()
    stage_timings: list[dict[str, Any]] = []

    for idx, (sid, rel_script, desc) in enumerate(selected):
        script_path = cfg.PROJECT_ROOT / rel_script
        cmd = [str(python_exe), str(script_path), "--episode", str(ep_dir)]
        if force:
            cmd.append("--force")

        msg = f"--> [{sid}] {desc}"
        _append_pipeline_log(ep_dir, msg)
        if job_ctx:
            job_ctx.log(msg)
            job_ctx.set_progress(int((idx / max(1, len(selected))) * 95))

        t0 = time.perf_counter()
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            cwd=str(cfg.PROJECT_ROOT),
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            clean_ln = line.rstrip()
            if clean_ln:
                print(clean_ln)
                if job_ctx:
                    job_ctx.log(clean_ln)
        ret = proc.wait()
        dur = round(time.perf_counter() - t0, 2)

        if ret != 0:
            err_msg = f"ERROR: [{sid}] failed with exit code {ret} after {dur}s."
            _append_pipeline_log(ep_dir, err_msg)
            raise RuntimeError(err_msg)

        done_msg = f"<-- [{sid}] Selesai dalam {dur}s"
        _append_pipeline_log(ep_dir, done_msg)
        if job_ctx:
            job_ctx.log(done_msg)
        stage_timings.append({"stage": sid, "duration_sec": dur})

    if clean_work and (not stop_after or stop_after == "04"):
        final_mp4 = ep_dir / "final_output.mp4"
        work_dir = ep_dir / "work"
        if final_mp4.exists() and work_dir.exists():
            removed = 0
            for p in [*work_dir.glob("beat_*.mp4"), work_dir / "video_only.mp4", work_dir / "video_subbed.mp4"]:
                if p.exists():
                    p.unlink()
                    removed += 1
            _append_pipeline_log(ep_dir, f"CleanWork: removed {removed} temporary files.")

    total_dur = round(time.perf_counter() - t_total, 2)
    _append_pipeline_log(ep_dir, f"BRIDGE SELESAI | Total Durasi: {total_dur}s")
    if job_ctx:
        job_ctx.set_progress(100)

    return {
        "episode_dir": str(ep_dir),
        "stages": stage_timings,
        "total_duration_sec": total_dur,
        "stopped_after": stop_after,
    }
