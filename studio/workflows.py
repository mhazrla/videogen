"""6-Stage Start-Anywhere Workflow Orchestrator status & metadata."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import studio.config as cfg
from src.schemas import BriefConfig


def get_workflow_overview(episode_id: str) -> dict[str, Any]:
    ep_dir = (cfg.PROJECT_ROOT / "episodes" / Path(episode_id).name).resolve()
    if not ep_dir.exists():
        raise FileNotFoundError(f"Episode not found: {episode_id}")

    brief = BriefConfig.model_validate_json((ep_dir / "brief.json").read_text(encoding="utf-8"))
    files = {
        "brief": (ep_dir / "brief.json").exists(),
        "outline": (ep_dir / "outline.json").exists(),
        "narasi": (ep_dir / "narasi.txt").exists(),
        "vo": (ep_dir / "vo.wav").exists(),
        "srt": (ep_dir / "narasi.srt").exists(),
        "visual_plan": (ep_dir / "visual_plan.json").exists(),
        "final_video": (ep_dir / "final_output.mp4").exists(),
        "youtube_package": (ep_dir / "youtube_package.json").exists()
        and (ep_dir / "youtube_package.md").exists(),
    }

    stages = [
        {"id": 1, "name": "Trend & Brief", "ready": files["brief"]},
        {"id": 2, "name": "Script (00a Checkpoint)", "ready": files["narasi"] and files["outline"]},
        {"id": 3, "name": "VO & Subtitles (00b-00c)", "ready": files["vo"] and files["srt"]},
        {"id": 4, "name": "Assets & Matcher (01a-02 Checkpoint)", "ready": files["visual_plan"]},
        {"id": 5, "name": "Render & Assemble (03-04)", "ready": files["final_video"]},
        {"id": 6, "name": "YouTube Packaging", "ready": files["youtube_package"]},
    ]

    log_path = ep_dir / "pipeline.log"
    recent_log = (
        "\n".join(log_path.read_text(encoding="utf-8").splitlines()[-25:])
        if log_path.exists()
        else ""
    )

    return {
        "episode_id": brief.episode_id,
        "brief": brief.model_dump(),
        "files": files,
        "stages": stages,
        "recent_log": recent_log,
    }
