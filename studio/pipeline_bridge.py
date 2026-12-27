"""Bridge connecting Studio JobManager / CLI to scripts/00a..04 with checkpoints & live logs."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import studio.config as cfg
from src.schemas import BriefConfig

logger = logging.getLogger(__name__)

STAGES: list[tuple[str, str, str]] = [
    ("00a", "scripts/00a_generate_script.py", "Generate Outline & Narration"),
    ("00b", "scripts/00b_generate_vo.py", "Generate Voice-Over (edge-tts)"),
    ("00c", "scripts/00c_generate_srt.py", "Generate Subtitles (faster-whisper)"),
    ("01a", "scripts/01a_fetch_assets.py", "Fetch Public Domain Assets"),
    ("01b", "scripts/01b_filter_assets.py", "Filter & Normalize Assets"),
    ("02", "scripts/02_visual_matcher.py", "Semantic Visual Matching (OpenCLIP)"),
    ("02b", "scripts/02b_validate_plan.py", "Fail-Fast Plan Validation & Storyboard"),
    ("03", "scripts/03_compose_beats.py", "Compose Beat Clips"),
    ("04", "scripts/04_assemble_video.py", "Assemble Final Video"),
]


def _append_pipeline_log(episode_dir: Path, message: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_path = episode_dir / "pipeline.log"
    with log_path.open("a", encoding="utf-8") as f:
        f.write(f"[{ts}] {message}\n")


def find_companion_episodes(main_episode_dir: Path) -> list[Path]:
    """Return sorted sibling episode directories whose companion_of matches main_brief.episode_id."""
    ep_dir = Path(main_episode_dir).resolve()
    brief_path = ep_dir / "brief.json"
    if not brief_path.exists():
        return []
    try:
        main_brief = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if main_brief.upload_target != "youtube_main":
        return []

    episodes_root = ep_dir.parent
    if not episodes_root.exists():
        return []

    companions: list[Path] = []
    for child in sorted(episodes_root.iterdir()):
        if not child.is_dir() or child.resolve() == ep_dir:
            continue
        c_brief_path = child / "brief.json"
        if not c_brief_path.exists():
            continue
        try:
            c_brief = BriefConfig.model_validate_json(c_brief_path.read_text(encoding="utf-8"))
            if c_brief.companion_of == main_brief.episode_id:
                companions.append(child.resolve())
        except Exception:
            continue
    return companions


def run_pipeline_stages(
    episode_dir: Path,
    start_from: str = "00a",
    stop_after: Optional[str] = None,
    force: bool = False,
    clean_work: bool = False,
    job_ctx: Any = None,
    include_companions: bool = False,
    script_override: Optional[Path] = None,
    plan_only: bool = False,
    render_from_blueprint: bool = False,
    low_cpu: bool = False,
) -> dict[str, Any]:
    """Execute pipeline scripts sequentially from start_from up to stop_after."""
    if plan_only and render_from_blueprint:
        raise ValueError("plan_only and render_from_blueprint cannot both be True.")

    ep_dir = episode_dir.resolve()
    if not (ep_dir / "brief.json").exists():
        raise FileNotFoundError(f"brief.json not found in {ep_dir}")

    if plan_only:
        stop_after = "02b"
    if render_from_blueprint:
        from src.render_blueprint import sync_blueprint_to_visual_plan

        sync_blueprint_to_visual_plan(ep_dir)
        start_from = "02b"
        stop_after = "04"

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
        if sid == "00a" and script_override is not None:
            cmd.extend(["--script-override", str(Path(script_override).resolve())])

        msg = f"--> [{sid}] {desc}"
        _append_pipeline_log(ep_dir, msg)
        if job_ctx:
            job_ctx.log(msg)
            job_ctx.set_progress(int((idx / max(1, len(selected))) * 95))

        t0 = time.perf_counter()
        sub_env = None
        if low_cpu:
            sub_env = os.environ.copy()
            sub_env["VIDEOGEN_LOW_CPU"] = "1"
            sub_env.setdefault("VIDEOGEN_WORKERS", "1")
            sub_env.setdefault("OMP_NUM_THREADS", "2")
            sub_env.setdefault("OPENBLAS_NUM_THREADS", "2")
            sub_env.setdefault("MKL_NUM_THREADS", "2")
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            cwd=str(cfg.PROJECT_ROOT),
            env=sub_env,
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

    blueprint_path: Optional[Path] = None
    blueprint_summary: Optional[dict[str, Any]] = None
    prompts_path: Optional[Path] = None
    if plan_only or stop_after == "02b":
        if (ep_dir / "visual_plan.json").exists():
            import json as _json
            from src.render_blueprint import build_render_blueprint

            blueprint_path = build_render_blueprint(ep_dir)
            brief_bp = BriefConfig.model_validate_json((ep_dir / "brief.json").read_text(encoding="utf-8"))
            if getattr(brief_bp, "narrative_style", "") == "scale_mechanics_editorial":
                try:
                    from src.sfx_fetcher import fetch_sfx_for_episode

                    sfx_res = fetch_sfx_for_episode(ep_dir)
                    if sfx_res.get("downloaded"):
                        blueprint_path = build_render_blueprint(ep_dir)
                except Exception as exc:
                    logger.warning("Auto-SFX fetch skipped/failed: %s", exc)
                if (ep_dir / "editorial_script_package.json").exists():
                    from src.editorial_prompt_pack import build_editorial_prompt_pack

                    prompts_path = build_editorial_prompt_pack(ep_dir)
                    _append_pipeline_log(ep_dir, f"Prompt pack saved -> {prompts_path}")
            blueprint_summary = _json.loads(blueprint_path.read_text(encoding="utf-8")).get("summary")
            _append_pipeline_log(ep_dir, f"Blueprint saved -> {blueprint_path}")

    capcut_draft_dir: Optional[str] = None
    if render_from_blueprint:
        brief_cfg = BriefConfig.model_validate_json((ep_dir / "brief.json").read_text(encoding="utf-8"))
        if getattr(brief_cfg, "export_capcut_draft", False):
            from src.capcut_exporter import export_capcut_draft

            cc_res = export_capcut_draft(episode_dir=ep_dir)
            capcut_draft_dir = str(cc_res.get("draft_dir") or "")
            _append_pipeline_log(ep_dir, f"CapCut Draft exported -> {capcut_draft_dir}")

    total_dur = round(time.perf_counter() - t_total, 2)
    _append_pipeline_log(ep_dir, f"BRIDGE SELESAI | Total Durasi: {total_dur}s")

    companion_results: list[dict[str, Any]] = []
    if include_companions:
        companions = find_companion_episodes(ep_dir)
        for comp_dir in companions:
            msg = f"==> Running Companion Short: {comp_dir.name} ({start_from} -> {stop_after or '04'})"
            _append_pipeline_log(ep_dir, msg)
            print(msg)
            if job_ctx:
                job_ctx.log(msg)
            comp_res = run_pipeline_stages(
                episode_dir=comp_dir,
                start_from=start_from,
                stop_after=stop_after,
                force=force,
                clean_work=clean_work,
                job_ctx=job_ctx,
                include_companions=False,
            )
            companion_results.append(comp_res)

    if job_ctx:
        job_ctx.set_progress(100)

    return {
        "episode_dir": str(ep_dir),
        "stages": stage_timings,
        "total_duration_sec": total_dur,
        "stopped_after": stop_after,
        "blueprint_path": str(blueprint_path) if blueprint_path else None,
        "blueprint_summary": blueprint_summary,
        "prompts_path": str(prompts_path) if prompts_path else None,
        "capcut_draft_dir": capcut_draft_dir,
        "companions": companion_results,
    }
