"""Smoke test for Patch S10.1 Remotion Motion Diagram Engine (Level 1 + Level 2)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.remotion_renderer import render_motion_diagram


def probe_clip(mp4_path: Path) -> dict[str, object]:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "format=duration,size:stream=width,height,r_frame_rate,nb_frames",
        "-of",
        "json",
        str(mp4_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return json.loads(res.stdout)


def main() -> int:
    smoke_dir = PROJECT_ROOT / "work" / "remotion_smoke"
    smoke_dir.mkdir(parents=True, exist_ok=True)

    # 1. Level 1: MetricCounter (13,000 MI -> 5,000 MI)
    clip1 = smoke_dir / "smoke_level1_metric_counter.mp4"
    spec1 = {
        "template": "metric_counter",
        "data": {
            "title": "MARITIME ROUTE REDUCTION",
            "from": 13000,
            "to": 5000,
            "suffix": " MI",
            "label": "ATLANTIC TO PACIFIC TRANSIT",
            "secondaryLabel": "CAPE HORN DETOUR",
            "secondaryValue": "13,000 MI",
            "deltaText": "-61.5%",
            "bars": [
                {"label": "Cape Horn Route", "value": 13000},
                {"label": "Panama Canal", "value": 5000, "highlight": True},
            ],
        },
    }

    print(f"[1/2] Rendering Level 1 MetricCounter -> {clip1}")
    ok1 = render_motion_diagram(
        diagram_spec=spec1,
        output_mp4=clip1,
        duration_sec=3.0,
        canvas_format="landscape",
        fps=30,
        work_dir=smoke_dir,
    )
    if not ok1:
        print("ERROR: Failed to render Level 1 MetricCounter clip.")
        return 1

    # 2. Level 2: LayeredSvgAnimator (Lock gate closing + water level rising)
    clip2 = smoke_dir / "smoke_level2_layered_svg.mp4"
    lock_svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 640">
  <rect x="0" y="0" width="1200" height="640" fill="#0B1220" />
  <g id="chamber_walls">
    <rect x="100" y="480" width="1000" height="80" fill="#1E293B" stroke="#94A3B8" stroke-width="2" />
    <rect x="100" y="140" width="40" height="340" fill="#1E293B" stroke="#94A3B8" stroke-width="2" />
    <rect x="1060" y="140" width="40" height="340" fill="#1E293B" stroke="#94A3B8" stroke-width="2" />
  </g>
  <g id="water_level">
    <rect x="142" y="210" width="440" height="270" fill="#38BDF8" fill-opacity="0.65" />
    <line x1="142" y1="210" x2="582" y2="210" stroke="#E2E8F0" stroke-width="3" />
  </g>
  <g id="gate_leaf">
    <rect x="585" y="150" width="28" height="330" fill="#F59E0B" stroke="#E2E8F0" stroke-width="2" />
  </g>
  <g id="downstream_water">
    <rect x="615" y="370" width="443" height="110" fill="#38BDF8" fill-opacity="0.35" />
  </g>
</svg>"""
    spec2 = {
        "template": "layered_svg",
        "data": {
            "title": "MITER LOCK GATE & CHAMBER FILL",
            "caption": "CROSS-SECTION SCHEMATIC // HYDRAULIC EQUALIZATION",
            "svgMarkup": lock_svg,
            "tracks": [
                {
                    "targetId": "gate_leaf",
                    "property": "translateY",
                    "from": -110,
                    "to": 0,
                    "startPct": 0.05,
                    "endPct": 0.45,
                    "easing": "cubicOut",
                },
                {
                    "targetId": "water_level",
                    "property": "clipRevealUp",
                    "from": 0.25,
                    "to": 1.0,
                    "startPct": 0.35,
                    "endPct": 0.9,
                    "easing": "cubicInOut",
                },
            ],
        },
    }

    print(f"[2/2] Rendering Level 2 LayeredSvgAnimator -> {clip2}")
    ok2 = render_motion_diagram(
        diagram_spec=spec2,
        output_mp4=clip2,
        duration_sec=3.0,
        canvas_format="landscape",
        fps=30,
        work_dir=smoke_dir,
    )
    if not ok2:
        print("ERROR: Failed to render Level 2 LayeredSvgAnimator clip.")
        return 1

    for p in (clip1, clip2):
        info = probe_clip(p)
        stream = info["streams"][0]
        fmt = info["format"]
        print(
            f"OK {p.name}: {stream['width']}x{stream['height']} @ {stream['r_frame_rate']} "
            f"| frames={stream.get('nb_frames')} | dur={float(fmt['duration']):.2f}s "
            f"| size={p.stat().st_size:,} bytes"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
