"""Python bridge and SVG sanitizer for the Remotion Motion Diagram Engine."""

from __future__ import annotations

import json
import logging
import math
import os
import re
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
    "annotated_media",
    "split_compare",
    "physics_curve",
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


def _parse_translate(tf_str: str) -> tuple[float, float]:
    m = re.search(r"translate\(\s*([+-]?\d+(?:\.\d+)?)\s*(?:[,\s]\s*([+-]?\d+(?:\.\d+)?))?\s*\)", tf_str or "")
    if not m:
        return 0.0, 0.0
    tx = float(m.group(1))
    ty = float(m.group(2)) if m.group(2) is not None else 0.0
    return tx, ty


def _accum_translate(elem: ET.Element, parent_map: dict[ET.Element, ET.Element]) -> tuple[float, float]:
    tx, ty = 0.0, 0.0
    cur: ET.Element | None = elem
    while cur is not None:
        dx, dy = _parse_translate(cur.attrib.get("transform", ""))
        tx += dx
        ty += dy
        cur = parent_map.get(cur)
    return tx, ty


def _elem_bbox(elem: ET.Element, parent_map: dict[ET.Element, ET.Element]) -> tuple[float, float, float, float] | None:
    xs: list[float] = []
    ys: list[float] = []
    for node in elem.iter():
        tag = _local_tag(node.tag)
        tx, ty = _accum_translate(node, parent_map)
        try:
            if tag == "rect":
                x = float(node.attrib.get("x", 0)) + tx
                y = float(node.attrib.get("y", 0)) + ty
                w = float(node.attrib.get("width", 0))
                h = float(node.attrib.get("height", 0))
                xs.extend([x, x + w])
                ys.extend([y, y + h])
            elif tag == "circle":
                cx = float(node.attrib.get("cx", 0)) + tx
                cy = float(node.attrib.get("cy", 0)) + ty
                r = float(node.attrib.get("r", 0))
                xs.extend([cx - r, cx + r])
                ys.extend([cy - r, cy + r])
            elif tag == "ellipse":
                cx = float(node.attrib.get("cx", 0)) + tx
                cy = float(node.attrib.get("cy", 0)) + ty
                rx = float(node.attrib.get("rx", 0))
                ry = float(node.attrib.get("ry", 0))
                xs.extend([cx - rx, cx + rx])
                ys.extend([cy - ry, cy + ry])
            elif tag == "line":
                xs.extend([float(node.attrib.get("x1", 0)) + tx, float(node.attrib.get("x2", 0)) + tx])
                ys.extend([float(node.attrib.get("y1", 0)) + ty, float(node.attrib.get("y2", 0)) + ty])
        except ValueError:
            continue
    if not xs or not ys:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _find_pivot_circle_center(root: ET.Element, parent_map: dict[ET.Element, ET.Element]) -> tuple[float, float] | None:
    for elem in root.iter():
        eid = (elem.attrib.get("id") or "").lower()
        if any(k in eid for k in ("pivot_ring", "pivot_pier", "pivot", "roller_ring")):
            for sub in elem.iter():
                if _local_tag(sub.tag) == "circle":
                    try:
                        tx, ty = _accum_translate(sub, parent_map)
                        return float(sub.attrib.get("cx", 0)) + tx, float(sub.attrib.get("cy", 0)) + ty
                    except ValueError:
                        continue
    return None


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
    id_to_elem: dict[str, ET.Element] = {}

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
            id_to_elem[elem_id] = elem

        if tag_name in ("text", "tspan"):
            for attr in ("text", "tail"):
                val = getattr(elem, attr, None)
                if isinstance(val, str) and val:
                    fixed = re.sub(r"\bWATT-SEALED\b", "WATER-SEALED", val, flags=re.IGNORECASE)
                    fixed = re.sub(r"\bUTILLOTINE\b", "GUILLOTINE", fixed, flags=re.IGNORECASE)
                    fixed = re.sub(r"\bSEIZING\s+MECHANISM\b", "SEALING MECHANISM", fixed, flags=re.IGNORECASE)
                    setattr(elem, attr, fixed)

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
                f"Track #{idx} uses unsupported property '{prop}'. "
                f"Allowed: {sorted(SUPPORTED_SVG_PROPERTIES)}"
            )
        if prop == "rotate":
            target_elem = id_to_elem[target_id]
            if any(_local_tag(desc.tag) == "text" for desc in target_elem.iter()):
                raise ValueError(
                    f"Track #{idx} applies 'rotate' to '{target_id}' which contains <text>; "
                    "move all <text> labels into a separate static <g id='static_labels'> layer"
                )

    # Build parent map to unwrap raw SVG transform on animated targets & check pivot concentricity
    parent_map: dict[ET.Element, ET.Element] = {
        child: parent for parent in root.iter() for child in parent
    }
    animated_ids = {
        str(t.get("targetId", "")).strip()
        for t in (tracks or [])
        if isinstance(t, dict) and str(t.get("targetId", "")).strip()
    }
    for aid in animated_ids:
        elem = id_to_elem.get(aid)
        if elem is None:
            continue
        elem.attrib.pop("originX", None)
        elem.attrib.pop("originY", None)
        raw_tf = elem.attrib.pop("transform", "").strip()
        if raw_tf and elem in parent_map:
            parent = parent_map[elem]
            children = list(parent)
            pos = children.index(elem)
            wrapper = ET.Element("g", {"transform": raw_tf})
            parent.remove(elem)
            wrapper.append(elem)
            parent.insert(pos, wrapper)
            parent_map[wrapper] = parent
            parent_map[elem] = wrapper

    # Check concentricity (<= 20px) between rotating trough/span/mechanism and pivot_ring
    pivot_xy = _find_pivot_circle_center(root, parent_map)
    if pivot_xy is not None:
        px, py = pivot_xy
        for idx, track in enumerate(tracks or []):
            if not isinstance(track, dict) or str(track.get("property", "")).strip() != "rotate":
                continue
            tid = str(track.get("targetId", "")).strip()
            if not any(k in tid.lower() for k in ("trough", "span", "aqueduct", "bridge", "mechanism", "arm", "beam")):
                continue
            ox, oy = track.get("originX"), track.get("originY")
            if isinstance(ox, (int, float)) and isinstance(oy, (int, float)):
                dist = math.hypot(float(ox) - px, float(oy) - py)
                if dist > 20.0:
                    raise ValueError(
                        f"Track #{idx} rotate origin ({ox}, {oy}) on '{tid}' is {dist:.1f}px from pivot ({px:.1f}, {py:.1f}) (> 20px)"
                    )
            else:
                bbox = _elem_bbox(id_to_elem[tid], parent_map)
                if bbox is not None:
                    cx = (bbox[0] + bbox[2]) / 2.0
                    cy = (bbox[1] + bbox[3]) / 2.0
                    dist = math.hypot(cx - px, cy - py)
                    if dist > 20.0:
                        raise ValueError(
                            f"Rotating '{tid}' geometric center ({cx:.1f}, {cy:.1f}) is {dist:.1f}px from pivot ({px:.1f}, {py:.1f}) (> 20px)"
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


def _stage_annotated_media(data: dict[str, Any]) -> dict[str, Any]:
    """Copy local annotated_media image into remotion/public/staged/ for Chromium staticFile()."""
    out = dict(data)
    raw_src = str(out.get("mediaSrc", "")).strip()
    if not raw_src or raw_src.startswith(("http://", "https://", "data:", "staged/")):
        return out
    src_path = Path(raw_src)
    if not src_path.exists():
        vault_candidate = ROOT_DIR / "vault" / "media" / src_path.name
        if vault_candidate.exists():
            src_path = vault_candidate
    if src_path.exists() and src_path.is_file():
        staged_dir = REMOTION_DIR / "public" / "staged"
        staged_dir.mkdir(parents=True, exist_ok=True)
        dest = staged_dir / src_path.name
        if not dest.exists() or dest.stat().st_size != src_path.stat().st_size:
            shutil.copy2(src_path, dest)
        out["mediaSrc"] = f"staged/{src_path.name}"
    return out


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
    if template == "annotated_media":
        data = _stage_annotated_media(data)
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

    concurrency = os.environ.get("REMOTION_CONCURRENCY", "1").strip() or "1"
    cmd = [
        *cli_prefix,
        "render",
        "src/index.ts",
        "MotionDiagram",
        str(output_mp4.resolve()),
        f"--props={props_file.resolve()}",
        "--codec=h264",
        "--pixel-format=yuv420p",
        f"--concurrency={concurrency}",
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
    if template == "annotated_media":
        data = _stage_annotated_media(data)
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


def prepare_remotion_props(
    diagram_spec: dict[str, Any],
    duration_sec: float,
    canvas_format: str = "landscape",
    fps: int = 30,
) -> dict[str, Any] | None:
    """Validate, stage annotated_media, and sanitize SVG into Remotion inputProps."""
    if not isinstance(diagram_spec, dict):
        return None
    template = str(diagram_spec.get("template", "")).strip()
    if template not in SUPPORTED_TEMPLATES:
        return None
    raw_data = diagram_spec.get("data")
    if not isinstance(raw_data, dict):
        return None
    data = dict(raw_data)
    if template == "annotated_media":
        data = _stage_annotated_media(data)
    if template == "layered_svg":
        try:
            tracks = list(data.get("tracks") or [])
            data["svgMarkup"] = validate_and_sanitize_svg(str(data.get("svgMarkup", "")), tracks)
        except ValueError as exc:
            logger.warning("SVG sanitization failed in batch prep: %s", exc)
            return None
    return {
        "template": template,
        "canvasFormat": "portrait" if canvas_format == "portrait" else "landscape",
        "durationSec": float(max(0.5, duration_sec)),
        "fps": int(max(1, fps)),
        "data": data,
    }


def render_motion_diagrams_batch(
    jobs: list[dict[str, Any]],
    work_dir: Path,
    timeout_sec: int = 1200,
) -> dict[int, bool]:
    """Render multiple Remotion diagram clips in a single bundle + single Chromium browser session.

    Each job dict must contain: beat_index, diagram_spec, output_mp4, duration_sec,
    canvas_format, fps (optional), still_png (optional), still_frame (optional).
    Falls back to per-beat CLI render_motion_diagram() if batch_render.mjs fails.
    """
    results: dict[int, bool] = {}
    if not jobs:
        return results

    prepared_jobs: list[dict[str, Any]] = []
    job_by_idx: dict[int, dict[str, Any]] = {}
    for j in jobs:
        b_idx = int(j["beat_index"])
        job_by_idx[b_idx] = j
        props = prepare_remotion_props(
            j["diagram_spec"],
            duration_sec=float(j["duration_sec"]),
            canvas_format=str(j.get("canvas_format", "landscape")),
            fps=int(j.get("fps", 30)),
        )
        if props is None:
            results[b_idx] = False
            continue
        out_mp4 = Path(j["output_mp4"]).resolve()
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        entry: dict[str, Any] = {
            "beatIndex": b_idx,
            "outMp4": str(out_mp4),
            "props": props,
        }
        if j.get("still_png"):
            entry["stillPng"] = str(Path(j["still_png"]).resolve())
            entry["stillFrame"] = int(j.get("still_frame", max(0, int((props["durationSec"] * props["fps"]) // 2))))
        prepared_jobs.append(entry)

    if not prepared_jobs:
        return results

    batch_script = REMOTION_DIR / "batch_render.mjs"
    node_bin = shutil.which("node.exe") or shutil.which("node")
    batch_ok = False
    if batch_script.exists() and node_bin:
        manifest_dir = Path(work_dir) / "remotion_props"
        manifest_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = manifest_dir / f"batch_manifest_{uuid.uuid4().hex[:8]}.json"
        manifest_path.write_text(json.dumps({"jobs": prepared_jobs}, ensure_ascii=False), encoding="utf-8")

        default_conc = min(4, max(2, (os.cpu_count() or 2) // 2))
        conc = os.environ.get("REMOTION_CONCURRENCY", str(default_conc)).strip() or str(default_conc)
        cmd = [
            node_bin,
            str(batch_script),
            f"--manifest={manifest_path.resolve()}",
            f"--concurrency={conc}",
        ]
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(REMOTION_DIR),
                capture_output=True,
                text=True,
                timeout=timeout_sec,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                last_line = proc.stdout.strip().splitlines()[-1]
                parsed = json.loads(last_line)
                for item in parsed.get("results", []):
                    b_idx = int(item["beatIndex"])
                    out_p = Path(job_by_idx[b_idx]["output_mp4"])
                    ok = bool(item.get("ok")) and out_p.exists() and out_p.stat().st_size >= 1000
                    results[b_idx] = ok
                    if ok:
                        logger.info(
                            "Remotion batch beat %03d rendered in %.2fs",
                            b_idx,
                            float(item.get("durationMs", 0)) / 1000.0,
                        )
                    else:
                        logger.warning("Remotion batch beat %03d failed: %s", b_idx, item.get("error", "empty output"))
                batch_ok = True
            else:
                logger.warning(
                    "Remotion batch_render.mjs failed (rc=%d), falling back to CLI render: %s",
                    proc.returncode,
                    (proc.stderr or proc.stdout or "")[-400:],
                )
        except Exception as exc:
            logger.warning("Remotion batch_render.mjs error (%s); falling back to CLI render.", exc)

    if not batch_ok:
        for entry in prepared_jobs:
            b_idx = int(entry["beatIndex"])
            j = job_by_idx[b_idx]
            if j.get("still_png"):
                render_motion_still(
                    j["diagram_spec"],
                    Path(j["still_png"]),
                    frame=int(j.get("still_frame", 45)),
                    canvas_format=str(j.get("canvas_format", "landscape")),
                    duration_sec=float(j["duration_sec"]),
                    work_dir=work_dir,
                )
            results[b_idx] = render_motion_diagram(
                j["diagram_spec"],
                Path(j["output_mp4"]),
                duration_sec=float(j["duration_sec"]),
                canvas_format=str(j.get("canvas_format", "landscape")),
                work_dir=work_dir,
            )

    return results
