"""Python bridge and SVG sanitizer for the Remotion Motion Diagram Engine."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

logger = logging.getLogger("videogen.remotion_renderer")

ROOT_DIR = Path(__file__).resolve().parent.parent
REMOTION_DIR = ROOT_DIR / "remotion"

SUPPORTED_TEMPLATES = {
    "scale_comparison",
    "metric_counter",
    "timeline_step",
    "process_flow",
    "layered_svg",
}

SUPPORTED_SVG_PROPERTIES = {
    "translateX",
    "translateY",
    "rotate",
    "scale",
    "opacity",
    "strokeDraw",
    "clipRevealUp",
}

FORBIDDEN_SVG_TAGS = {
    "script",
    "foreignobject",
    "iframe",
    "object",
    "embed",
    "applet",
}


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1].lower()
    return tag.lower()


def _is_external_href(val: str) -> bool:
    s = val.strip().lower()
    if not s:
        return False
    if s.startswith("data:image/"):
        return False
    if s.startswith("#"):
        return False
    return (
        s.startswith("http://")
        or s.startswith("https://")
        or s.startswith("//")
        or s.startswith("file:")
        or s.startswith("javascript:")
        or "://" in s
        or "/" in s
        or "\\" in s
    )


def validate_and_sanitize_svg(svg_markup: str, tracks: list[dict[str, Any]]) -> str:
    """Validate and sanitize an SVG string for safe Remotion rendering.

    - Requires valid XML with an <svg> root and non-empty viewBox.
    - Rejects <script>, <foreignObject>, <iframe>, <object>, <embed>, on* handlers,
      javascript: URIs, and external <image>/<feImage> references.
    - Verifies that every track targetId exists in the SVG and uses a supported property.
    """
    if not isinstance(svg_markup, str) or not svg_markup.strip():
        raise ValueError("svgMarkup must be a non-empty SVG string")

    try:
        root = ET.fromstring(svg_markup.strip())
    except ET.ParseError as exc:
        raise ValueError(f"Invalid SVG XML: {exc}") from exc

    if _local_tag(root.tag) != "svg":
        raise ValueError(f"Root element must be <svg>, got <{_local_tag(root.tag)}>")

    view_box = root.attrib.get("viewBox") or root.attrib.get("viewbox")
    if not view_box or not view_box.strip():
        raise ValueError("Root <svg> element must include a non-empty viewBox attribute")

    found_ids: set[str] = set()

    for elem in root.iter():
        tag_name = _local_tag(elem.tag)
        if tag_name in FORBIDDEN_SVG_TAGS:
            raise ValueError(f"Forbidden SVG tag detected: <{tag_name}>")

        for attr_name, attr_val in list(elem.attrib.items()):
            attr_local = _local_tag(attr_name)
            if attr_local.startswith("on"):
                raise ValueError(f"Forbidden event handler attribute detected: {attr_name}")
            if "javascript:" in str(attr_val).lower():
                raise ValueError(f"Forbidden javascript: URI in attribute {attr_name}")

            if tag_name in ("image", "feimage") and attr_local in ("href", "src"):
                if _is_external_href(str(attr_val)):
                    raise ValueError(
                        f"External image reference not allowed in <{tag_name}>: {attr_val}"
                    )

        elem_id = elem.attrib.get("id")
        if elem_id:
            found_ids.add(elem_id)

    for idx, track in enumerate(tracks or []):
        if not isinstance(track, dict):
            raise ValueError(f"Track #{idx} must be a dict")
        target_id = str(track.get("targetId", "")).strip()
        if not target_id:
            raise ValueError(f"Track #{idx} is missing targetId")
        if target_id not in found_ids:
            raise ValueError(f"Track #{idx} targetId '{target_id}' not found in SVG ids")
        prop = str(track.get("property", "")).strip()
        if prop not in SUPPORTED_SVG_PROPERTIES:
            raise ValueError(
                f"Track #{idx} has unsupported property '{prop}'. "
                f"Supported: {sorted(SUPPORTED_SVG_PROPERTIES)}"
            )

    ET.register_namespace("", "http://www.w3.org/2000/svg")
    return ET.tostring(root, encoding="unicode")


def _resolve_remotion_cli() -> list[str]:
    """Return a Windows-safe command prefix to invoke the Remotion CLI."""
    local_cmd = REMOTION_DIR / "node_modules" / ".bin" / "remotion.cmd"
    if local_cmd.exists():
        return [str(local_cmd)]

    local_bin = REMOTION_DIR / "node_modules" / ".bin" / "remotion"
    if local_bin.exists():
        return [str(local_bin)]

    npx_bin = shutil.which("npx.cmd") or shutil.which("npx")
    if npx_bin:
        return [npx_bin, "remotion"]

    raise FileNotFoundError("Could not locate remotion CLI or npx.cmd on PATH")


def render_motion_diagram(
    diagram_spec: dict[str, Any],
    output_mp4: Path,
    duration_sec: float,
    canvas_format: str = "landscape",
    fps: int = 30,
    timeout_sec: int = 180,
    work_dir: Path | None = None,
) -> bool:
    """Render a Remotion motion diagram MP4 clip from diagram_spec.

    Returns True when output_mp4 is created and non-empty, False on validation,
    timeout, or render failure.
    """
    if not isinstance(diagram_spec, dict):
        logger.warning("render_motion_diagram: diagram_spec must be a dict")
        return False

    template = str(diagram_spec.get("template", "")).strip()
    if template not in SUPPORTED_TEMPLATES:
        logger.warning("render_motion_diagram: unsupported template '%s'", template)
        return False

    raw_data = diagram_spec.get("data")
    if not isinstance(raw_data, dict):
        logger.warning("render_motion_diagram: diagram_spec.data must be a dict")
        return False

    data = dict(raw_data)
    if template == "layered_svg":
        try:
            tracks = list(data.get("tracks") or [])
            data["svgMarkup"] = validate_and_sanitize_svg(
                str(data.get("svgMarkup", "")), tracks
            )
        except ValueError as exc:
            logger.warning("SVG sanitization failed: %s", exc)
            return False

    output_mp4 = Path(output_mp4)
    output_mp4.parent.mkdir(parents=True, exist_ok=True)

    props_dir = (Path(work_dir) if work_dir else output_mp4.parent) / "remotion_props"
    props_dir.mkdir(parents=True, exist_ok=True)
    props_file = props_dir / f"props_{uuid.uuid4().hex[:10]}.json"

    props_payload = {
        "template": template,
        "canvasFormat": "portrait" if canvas_format == "portrait" else "landscape",
        "durationSec": float(max(0.5, duration_sec)),
        "fps": int(max(1, fps)),
        "data": data,
    }
    props_file.write_text(json.dumps(props_payload, ensure_ascii=False), encoding="utf-8")

    try:
        cli_prefix = _resolve_remotion_cli()
    except FileNotFoundError as exc:
        logger.warning("Remotion CLI unavailable: %s", exc)
        return False

    cmd = [
        *cli_prefix,
        "render",
        "src/index.ts",
        "MotionDiagram",
        str(output_mp4.resolve()),
        f"--props={props_file.resolve()}",
        "--codec=h264",
        "--pixel-format=yuv420p",
        "--log=error",
    ]

    try:
        res = subprocess.run(
            cmd,
            cwd=str(REMOTION_DIR),
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired:
        logger.warning("Remotion render timed out after %ds for %s", timeout_sec, output_mp4.name)
        return False
    except Exception as exc:
        logger.warning("Remotion render error: %s", exc)
        return False

    if res.returncode != 0:
        err_tail = (res.stderr or res.stdout or "").strip()[-600:]
        logger.warning("Remotion render failed (rc=%d): %s", res.returncode, err_tail)
        return False

    if not output_mp4.exists() or output_mp4.stat().st_size < 1000:
        logger.warning("Remotion render produced missing or empty MP4: %s", output_mp4)
        return False

    return True


def render_motion_still(
    diagram_spec: dict[str, Any],
    output_png: Path,
    frame: int,
    canvas_format: str = "landscape",
    duration_sec: float = 4.0,
    fps: int = 30,
    timeout_sec: int = 120,
    work_dir: Path | None = None,
) -> bool:
    """Render a single still frame PNG from a Remotion motion diagram spec."""
    if not isinstance(diagram_spec, dict):
        return False

    template = str(diagram_spec.get("template", "")).strip()
    if template not in SUPPORTED_TEMPLATES:
        return False

    raw_data = diagram_spec.get("data")
    if not isinstance(raw_data, dict):
        return False

    data = dict(raw_data)
    if template == "layered_svg":
        try:
            tracks = list(data.get("tracks") or [])
            data["svgMarkup"] = validate_and_sanitize_svg(
                str(data.get("svgMarkup", "")), tracks
            )
        except ValueError as exc:
            logger.warning("Still SVG sanitization failed: %s", exc)
            return False

    output_png = Path(output_png)
    output_png.parent.mkdir(parents=True, exist_ok=True)

    props_dir = (Path(work_dir) if work_dir else output_png.parent) / "remotion_props"
    props_dir.mkdir(parents=True, exist_ok=True)
    props_file = props_dir / f"still_props_{uuid.uuid4().hex[:10]}.json"

    props_payload = {
        "template": template,
        "canvasFormat": "portrait" if canvas_format == "portrait" else "landscape",
        "durationSec": float(max(0.5, duration_sec)),
        "fps": int(max(1, fps)),
        "data": data,
    }
    props_file.write_text(json.dumps(props_payload, ensure_ascii=False), encoding="utf-8")

    try:
        cli_prefix = _resolve_remotion_cli()
    except FileNotFoundError as exc:
        logger.warning("Remotion CLI unavailable: %s", exc)
        return False

    cmd = [
        *cli_prefix,
        "still",
        "src/index.ts",
        "MotionDiagram",
        str(output_png.resolve()),
        f"--frame={int(max(0, frame))}",
        f"--props={props_file.resolve()}",
        "--log=error",
    ]

    try:
        res = subprocess.run(
            cmd,
            cwd=str(REMOTION_DIR),
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
    except Exception as exc:
        logger.warning("Remotion still render error: %s", exc)
        return False

    if res.returncode != 0 or not output_png.exists() or output_png.stat().st_size < 500:
        err_tail = (res.stderr or res.stdout or "").strip()[-400:]
        logger.warning("Remotion still render failed: %s", err_tail)
        return False

    return True
