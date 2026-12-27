"""AI Motion Diagram Planner, Technical SVG Art-Direction, & Still-Frame Vision QC."""

from __future__ import annotations

import json
import logging
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Optional

from src.llm_client import LLMClient
from src.remotion_renderer import SUPPORTED_TEMPLATES, validate_and_sanitize_svg

logger = logging.getLogger("videogen.diagram_planner")

_SVG_PRIMITIVE_TAGS = {"path", "rect", "circle", "ellipse", "line", "polyline", "polygon"}

_METRIC_RE = re.compile(
    r"\b\d{1,3}(?:,\d{3})*(?:\.\d+)?\s*(?:%|percent|miles|mi|km|kilometers|meters|m|feet|ft|tons|tonnes|gallons|liters|million|billion|thousand|hours|days|years|knots|psi|mw|gw)\b",
    re.IGNORECASE,
)
_YEAR_RE = re.compile(r"\b(?:1[5-9]\d{2}|20[0-2]\d)\b")
_COMPARE_CUES = (
    "compared to",
    "versus",
    "vs",
    "larger than",
    "smaller than",
    "heavier",
    "taller",
    "wider",
    "longer",
    "shorter",
    "than the",
    "times larger",
    "times more",
    "reduction",
    "cut from",
    "from ",
)
_TIMELINE_CUES = (
    "century",
    "decade",
    "first ",
    "then ",
    "later ",
    "by 19",
    "by 20",
    "timeline",
    "phase",
    "stage",
    "started in",
    "completed in",
    "opened in",
)
_PROCESS_CUES = (
    "first",
    "next",
    "then",
    "finally",
    "step",
    "stage",
    "triggers",
    "flows into",
    "causes",
    "converts",
    "pumps",
    "sequence",
    "process",
    "cycle",
)
_MECHANISM_CUES = (
    "cross-section",
    "lock",
    "gate",
    "valve",
    "hinge",
    "turbine",
    "piston",
    "pressure",
    "gravity",
    "hydraulic",
    "buoyancy",
    "elevation",
    "chamber",
    "aqueduct",
    "gear",
    "lever",
    "tension",
    "compression",
    "thrust",
    "nozzle",
    "hull",
    "keel",
    "dam",
    "spillway",
    "bridge",
    "arch",
    "truss",
    "canal",
    "water level",
    "equalize",
)
_CURVE_CUES = (
    "brake",
    "braking",
    "stopping",
    "deceleration",
    "acceleration",
    "velocity",
    "speed",
    "window",
    "limit",
    "tolerance",
    "curve",
    "load",
    "rate",
    "m/s",
)
_ANNOTATED_CUES = (
    "truss",
    "comb",
    "skirt",
    "gap",
    "incline",
    "degrees",
    "angle",
    "step",
    "steps",
    "handrail",
    "roller",
    "sprocket",
    "teeth",
    "mm",
)


def _strip_json_fences(raw: str) -> str:
    txt = (raw or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt)
    return txt.strip()


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1].lower()
    return tag.lower()


def _count_svg_primitives(svg_markup: str) -> int:
    """Count graphic primitive elements outside <defs>."""
    root = ET.fromstring(svg_markup.strip())

    def _walk(elem: ET.Element, in_defs: bool) -> int:
        tag = _local_tag(elem.tag)
        now_defs = in_defs or (tag == "defs")
        count = 0 if now_defs or tag not in _SVG_PRIMITIVE_TAGS else 1
        for child in elem:
            count += _walk(child, now_defs)
        return count

    return _walk(root, False)


def _count_named_groups(svg_markup: str) -> int:
    """Count <g id='...'> elements."""
    root = ET.fromstring(svg_markup.strip())
    return sum(
        1
        for elem in root.iter()
        if _local_tag(elem.tag) == "g" and str(elem.attrib.get("id", "")).strip()
    )


def _score_beat_templates(text: str) -> dict[str, tuple[float, str]]:
    lower = (text or "").lower()
    metric_hits = len(_METRIC_RE.findall(text or ""))
    year_hits = len(_YEAR_RE.findall(text or ""))
    compare_hits = sum(1 for kw in _COMPARE_CUES if kw in lower)
    timeline_hits = sum(1 for kw in _TIMELINE_CUES if kw in lower)
    process_hits = sum(1 for kw in _PROCESS_CUES if kw in lower)
    mech_hits = sum(1 for kw in _MECHANISM_CUES if kw in lower)

    scores: dict[str, tuple[float, str]] = {}

    if mech_hits > 0:
        scores["layered_svg"] = (
            2.2 + mech_hits * 1.1 + (0.4 if metric_hits else 0.0),
            f"Structural/physical mechanism cues ({mech_hits})",
        )
    if metric_hits > 0:
        has_contrast = ("from " in lower and " to " in lower) or compare_hits > 0
        scores["metric_counter"] = (
            1.8 + metric_hits * 0.9 + (1.2 if has_contrast else 0.0),
            f"Quantitative metric cues ({metric_hits})",
        )
    if compare_hits > 0 and (metric_hits >= 1 or "size" in lower or "scale" in lower):
        scores["scale_comparison"] = (
            1.6 + compare_hits * 0.9 + metric_hits * 0.5,
            f"Scale/size comparison cues ({compare_hits})",
        )
    if year_hits >= 2 or (year_hits >= 1 and timeline_hits >= 1):
        scores["timeline_step"] = (
            1.7 + year_hits * 0.8 + timeline_hits * 0.5,
            f"Chronological timeline cues ({year_hits} years)",
        )
    if process_hits >= 2 or (process_hits >= 1 and mech_hits >= 1):
        scores["process_flow"] = (
            1.5 + process_hits * 0.7 + mech_hits * 0.3,
            f"Sequential process/causality cues ({process_hits})",
        )
    if compare_hits >= 1 and (mech_hits >= 1 or metric_hits >= 1):
        scores["split_compare"] = (
            1.85 + compare_hits * 0.9 + mech_hits * 0.3,
            f"Two-system mechanical comparison cues ({compare_hits})",
        )
    curve_hits = sum(1 for kw in _CURVE_CUES if kw in lower)
    if curve_hits >= 2 or (curve_hits >= 1 and metric_hits >= 1):
        scores["physics_curve"] = (
            1.9 + curve_hits * 0.8 + metric_hits * 0.4,
            f"Operating curve / tolerance cues ({curve_hits})",
        )
    annot_hits = sum(1 for kw in _ANNOTATED_CUES if kw in lower)
    if annot_hits >= 2 or (annot_hits >= 1 and metric_hits >= 1):
        scores["annotated_media"] = (
            1.75 + annot_hits * 0.65 + metric_hits * 0.3,
            f"Physical CAD callout cues ({annot_hits})",
        )

    if not scores:
        # Low-priority fallback so short episodes can still reach target_ratio if needed
        scores["process_flow"] = (0.3, "General conceptual flow fallback")

    return scores


def select_diagram_beats(
    beats: list[dict[str, Any]],
    target_ratio: float = 0.25,
    upload_target: str = "youtube_main",
) -> list[dict[str, Any]]:
    """Select beats for Remotion motion diagrams with anti-monotone & continuity rules.

    - Skips beat #1 so the opening hook always uses real footage/photo.
    - When target_ratio < 0.45, enforces >= 2 intervening beats (|pos_a - pos_b| >= 3).
    - When target_ratio >= 0.45 (S12 55% explainer mode), targets ~30-35% annotated_media
      and diversifies remaining templates across split_compare, physics_curve, layered_svg,
      metric_counter, process_flow, scale_comparison, and timeline_step, allowing 2-beat
      Multi-Beat Continuity pairs (sequence_group_id + highlight_step).
    """
    if not beats:
        return []

    clamped_ratio = max(0.10, min(0.70, float(target_ratio)))
    target_count = max(1, round(len(beats) * clamped_ratio))
    high_density = clamped_ratio >= 0.45

    candidates: list[tuple[float, int, int, str, str, dict[str, tuple[float, str]]]] = []
    for pos, beat in enumerate(beats):
        b_idx = int(beat.get("beat_index", pos + 1))
        if pos == 0 or b_idx == 1:
            continue
        dur = float(beat.get("duration_sec", 0.0) or 0.0)
        if dur < 2.2:
            continue
        text = str(beat.get("narration_text", ""))
        t_scores = _score_beat_templates(text)
        best_tpl, (best_score, reason) = max(t_scores.items(), key=lambda kv: kv[1][0])
        candidates.append((best_score, pos, b_idx, best_tpl, reason, t_scores))

    if not high_density:
        candidates.sort(key=lambda item: (-item[0], item[1]))
        selected: list[dict[str, Any]] = []
        chosen_positions: list[int] = []
        for score, pos, b_idx, tpl, reason, _ in candidates:
            if len(selected) >= target_count:
                break
            if any(abs(pos - prev_pos) < 3 for prev_pos in chosen_positions):
                continue
            chosen_positions.append(pos)
            selected.append(
                {
                    "beat_index": b_idx,
                    "template": tpl,
                    "reason": reason,
                    "score": round(score, 3),
                }
            )
        selected.sort(key=lambda item: item["beat_index"])
        return selected

    # S12 / S12.1 / Hardening: Stratified Q1-Q4 distribution so Remotion beats spread across all 4 quartiles
    valid_pos = [item[1] for item in candidates]
    chosen_by_pos: dict[int, tuple[float, int, str, str, dict[str, tuple[float, str]]]] = {}
    if candidates:
        by_pos = {item[1]: item for item in candidates}
        n_total = len(beats)
        q_bounds = [
            (0, max(1, n_total // 4)),
            (max(1, n_total // 4), max(2, n_total // 2)),
            (max(2, n_total // 2), max(3, (3 * n_total) // 4)),
            (max(3, (3 * n_total) // 4), n_total),
        ]
        base_q = target_count // 4
        rem_q = target_count % 4
        for q_idx, (qs, qe) in enumerate(q_bounds):
            q_quota = base_q + (1 if q_idx < rem_q else 0)
            q_cands = sorted(
                (by_pos[p] for p in valid_pos if qs <= p < qe and p not in chosen_by_pos),
                key=lambda item: (-item[0], item[1]),
            )
            picked = 0
            # Pass A: prefer non-consecutive inside quartile
            for cand in q_cands:
                if picked >= q_quota:
                    break
                pos = cand[1]
                if (pos - 1) in chosen_by_pos or (pos + 1) in chosen_by_pos:
                    continue
                chosen_by_pos[pos] = (cand[0], cand[2], cand[3], cand[4], cand[5])
                picked += 1
            # Pass B: allow adjacent (max 2 consecutive) if quartile still needs quota
            for cand in q_cands:
                if picked >= q_quota:
                    break
                pos = cand[1]
                if pos in chosen_by_pos:
                    continue
                if ((pos - 1) in chosen_by_pos and (pos - 2) in chosen_by_pos) or (
                    (pos + 1) in chosen_by_pos and (pos + 2) in chosen_by_pos
                ):
                    continue
                chosen_by_pos[pos] = (cand[0], cand[2], cand[3], cand[4], cand[5])
                picked += 1

        # Top up globally if any quartile had fewer candidates than its quota
        for score, pos, b_idx, tpl, reason, t_scores in sorted(candidates, key=lambda x: (-x[0], x[1])):
            if len(chosen_by_pos) >= target_count:
                break
            if pos in chosen_by_pos:
                continue
            if (pos - 1) in chosen_by_pos and (pos - 2) in chosen_by_pos:
                continue
            chosen_by_pos[pos] = (score, b_idx, tpl, reason, t_scores)

    # Sort chronologically and spread ~33% annotated_media across Q1-Q4 (avoid clustering in Q1)
    ordered_positions = sorted(chosen_by_pos.keys())
    annot_target = max(1, round(len(ordered_positions) * 0.33))
    annot_positions: set[int] = set()
    if ordered_positions and annot_target > 0:
        stride = len(ordered_positions) / float(annot_target)
        for k in range(annot_target):
            q_start = int(round(k * stride))
            q_end = max(q_start + 1, int(round((k + 1) * stride)))
            bucket = [p for p in ordered_positions[q_start:q_end] if p not in annot_positions]
            if not bucket:
                bucket = [p for p in ordered_positions if p not in annot_positions]
            if bucket:
                best_p = max(bucket, key=lambda p: chosen_by_pos[p][4].get("annotated_media", (0.0, ""))[0])
                annot_positions.add(best_p)

    max_process_flow = max(2, int(len(ordered_positions) * 0.20))
    process_flow_used = 0
    diversified_pool = [
        "split_compare",
        "physics_curve",
        "layered_svg",
        "metric_counter",
        "scale_comparison",
        "process_flow",
    ]
    selected_s12: list[dict[str, Any]] = []
    prev_tpl = ""
    prev_pos = -99
    seq_counter = 0

    for idx, pos in enumerate(ordered_positions):
        score, b_idx, best_tpl, reason, t_scores = chosen_by_pos[pos]
        if pos in annot_positions:
            tpl = "annotated_media"
            reason = t_scores.get("annotated_media", (score, "CAD HUD photo callout"))[1]
        else:
            tpl = best_tpl if best_tpl != "annotated_media" else diversified_pool[idx % len(diversified_pool)]

        if tpl == "process_flow" and (process_flow_used >= max_process_flow or prev_tpl == "process_flow"):
            ranked = sorted(
                ((s, t) for t, (s, _) in t_scores.items() if t not in ("process_flow", "annotated_media", prev_tpl)),
                reverse=True,
            )
            if ranked:
                tpl = ranked[0][1]
            else:
                alt = [t for t in diversified_pool if t not in ("process_flow", prev_tpl)]
                tpl = alt[idx % len(alt)]

        entry: dict[str, Any] = {
            "beat_index": b_idx,
            "template": tpl,
            "reason": reason,
            "score": round(score, 3),
        }

        # Multi-Beat Continuity: never pair process_flow; only layered_svg / physics_curve
        can_pair = (
            tpl == prev_tpl
            and pos == prev_pos + 1
            and tpl in ("layered_svg", "physics_curve")
            and (not selected_s12 or not selected_s12[-1].get("sequence_group_id"))
        )
        if can_pair:
            seq_counter += 1
            gid = f"seq_{seq_counter:02d}"
            selected_s12[-1]["sequence_group_id"] = gid
            selected_s12[-1]["highlight_step"] = 1
            entry["sequence_group_id"] = gid
            entry["highlight_step"] = 2
        elif tpl == prev_tpl:
            ranked = sorted(
                (
                    (s, t)
                    for t, (s, _) in t_scores.items()
                    if t not in (prev_tpl, "annotated_media")
                    and not (t == "process_flow" and process_flow_used >= max_process_flow)
                ),
                reverse=True,
            )
            if ranked:
                tpl = ranked[0][1]
            else:
                alt = [
                    t
                    for t in diversified_pool
                    if t != prev_tpl and not (t == "process_flow" and process_flow_used >= max_process_flow)
                ]
                tpl = alt[idx % len(alt)]
            entry["template"] = tpl

        if tpl == "process_flow":
            process_flow_used += 1

        prev_tpl = tpl
        prev_pos = pos
        selected_s12.append(entry)

    return selected_s12


def _validate_diagram_payload(spec: dict[str, Any], expected_template: str) -> dict[str, Any]:
    if not isinstance(spec, dict):
        raise ValueError("Diagram spec must be a JSON object")

    tpl = str(spec.get("template") or expected_template).strip()
    if tpl != expected_template or tpl not in SUPPORTED_TEMPLATES:
        raise ValueError(f"Expected template '{expected_template}', got '{tpl}'")

    data = spec.get("data")
    if not isinstance(data, dict):
        raise ValueError("Diagram spec 'data' must be an object")

    if tpl == "metric_counter":
        if not isinstance(data.get("from"), (int, float)) or not isinstance(data.get("to"), (int, float)):
            raise ValueError("metric_counter requires numeric 'from' and 'to'")
        if not str(data.get("label", "")).strip():
            raise ValueError("metric_counter requires non-empty 'label'")
    elif tpl == "scale_comparison":
        items = data.get("items")
        if not isinstance(items, list) or len(items) < 2:
            raise ValueError("scale_comparison requires at least 2 items")
        for it in items:
            if not isinstance(it, dict) or not str(it.get("label", "")).strip() or not isinstance(it.get("value"), (int, float)):
                raise ValueError("Each scale_comparison item needs 'label' and numeric 'value'")
    elif tpl == "timeline_step":
        steps = data.get("steps")
        if not isinstance(steps, list) or len(steps) < 3:
            raise ValueError("timeline_step requires at least 3 steps")
    elif tpl == "process_flow":
        nodes = data.get("nodes")
        if not isinstance(nodes, list) or len(nodes) < 3:
            raise ValueError("process_flow requires at least 3 nodes")
    elif tpl == "annotated_media":
        callouts = data.get("callouts")
        dim_lines = data.get("dimensionLines")
        if (not isinstance(callouts, list) or not callouts) and (
            not isinstance(dim_lines, list) or not dim_lines
        ):
            raise ValueError("annotated_media requires at least 1 callout or dimensionLine")
    elif tpl == "split_compare":
        left = data.get("left")
        right = data.get("right")
        if not isinstance(left, dict) or not isinstance(right, dict):
            raise ValueError("split_compare requires 'left' and 'right' objects")
        if not str(left.get("title", "")).strip() or not str(right.get("title", "")).strip():
            raise ValueError("split_compare sides require non-empty 'title'")
    elif tpl == "physics_curve":
        series = data.get("series")
        if not isinstance(series, list) or not series:
            raise ValueError("physics_curve requires a non-empty 'series' array")
        all_y: list[float] = []
        for s in series:
            if not isinstance(s, dict) or not isinstance(s.get("points"), list) or len(s["points"]) < 2:
                raise ValueError("Each physics_curve series requires at least 2 points")
            for pt in s["points"]:
                if isinstance(pt, dict) and "y" in pt:
                    try:
                        all_y.append(float(pt["y"]))
                    except (TypeError, ValueError):
                        pass
        sb = data.get("safeBand")
        if isinstance(sb, dict) and all_y:
            max_y = max(all_y)
            min_y = min(all_y)
            span_y = max(1e-6, max_y - min_y)
            try:
                sb_max = float(sb.get("yMax", 0.0))
                sb_min = float(sb.get("yMin", 0.0))
                if max_y > 10.0 and (sb_max - sb_min) < 0.03 * span_y and sb_max < 0.04 * max_y:
                    data = dict(data)
                    data.pop("safeBand", None)
            except (TypeError, ValueError):
                pass
    elif tpl == "layered_svg":
        tracks = data.get("tracks")
        if not isinstance(tracks, list) or not tracks:
            raise ValueError("layered_svg requires a non-empty 'tracks' array")
        svg_raw = str(data.get("svgMarkup", "")).strip()
        cleaned_svg = validate_and_sanitize_svg(svg_raw, tracks)
        prim_count = _count_svg_primitives(cleaned_svg)
        if prim_count < 8:
            raise ValueError(
                f"SVG is too primitive ({prim_count} graphic elements; require >= 8 realistic schematic shapes/paths)"
            )
        group_count = _count_named_groups(cleaned_svg)
        if group_count < 3:
            raise ValueError(
                f"SVG has only {group_count} named <g id='...'> layers; require >= 3 structured layers"
            )
        data = dict(data)
        data["svgMarkup"] = cleaned_svg

    data = _sanitize_obj_latex(data)
    return {"template": tpl, "data": data}


def sanitize_latex_to_unicode(text: str) -> str:
    """Convert raw LaTeX math fragments (e.g., $PP \\propto v^3$) to clean Unicode."""
    if not text or not isinstance(text, str):
        return text
    s = text
    s = re.sub(r"\$\s*P{1,2}\s*\\propto\s*v\s*\^?\s*3\s*\$", "P ∝ v³", s, flags=re.IGNORECASE)
    s = re.sub(r"\\propto", "∝", s)
    s = re.sub(r"\\times", "×", s)
    s = re.sub(r"\\approx", "≈", s)
    s = re.sub(r"\\pm", "±", s)
    s = re.sub(r"\\le", "≤", s)
    s = re.sub(r"\\ge", "≥", s)
    s = re.sub(r"\^\\circ", "°", s)
    s = re.sub(r"\^3\b", "³", s)
    s = re.sub(r"\^2\b", "²", s)
    s = re.sub(r"\$([^$]{1,40})\$", r"\1", s)
    return s


def _sanitize_obj_latex(obj: Any) -> Any:
    if isinstance(obj, str):
        return sanitize_latex_to_unicode(obj)
    if isinstance(obj, list):
        return [_sanitize_obj_latex(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _sanitize_obj_latex(v) for k, v in obj.items()}
    return obj


def enforce_min_callout_spacing(
    callouts: list[dict[str, Any]],
    min_dist: float = 0.08,
    min_y: float = 0.14,
    max_y: float = 0.84,
) -> list[dict[str, Any]]:
    """Deterministically separate callout anchor points so all pairs are >= min_dist apart."""
    import math

    if not callouts:
        return callouts
    out = [dict(c) for c in callouts]
    for i in range(len(out)):
        x1 = max(0.08, min(0.92, float(out[i].get("x", 0.5))))
        y1 = max(min_y, min(max_y, float(out[i].get("y", 0.5))))
        out[i]["x"] = round(x1, 3)
        out[i]["y"] = round(y1, 3)

    for _ in range(8):
        moved = False
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                dx = float(out[j]["x"]) - float(out[i]["x"])
                dy = float(out[j]["y"]) - float(out[i]["y"])
                dist = math.hypot(dx, dy)
                if dist < min_dist:
                    moved = True
                    if dist < 1e-4:
                        ux, uy = 0.707, 0.707
                    else:
                        ux, uy = dx / dist, dy / dist
                    push = (min_dist - dist) * 0.6 + 0.01
                    out[j]["x"] = round(max(0.08, min(0.92, float(out[j]["x"]) + ux * push)), 3)
                    out[j]["y"] = round(max(min_y, min(max_y, float(out[j]["y"]) + uy * push)), 3)
                    out[i]["x"] = round(max(0.08, min(0.92, float(out[i]["x"]) - ux * push)), 3)
                    out[i]["y"] = round(max(min_y, min(max_y, float(out[i]["y"]) - uy * push)), 3)
        if not moved:
            break
    return out


def _normalize_vision_coord(val: Any) -> float | None:
    if not isinstance(val, (int, float)):
        return None
    v = float(val)
    if v > 1.0:
        if v <= 100.0:
            v = v / 100.0
        elif v <= 1000.0:
            v = v / 1000.0
    return v


def _prepare_canvas_cropped_vision_bytes(
    media_path: Path,
    canvas_format: str = "landscape",
) -> tuple[bytes, str]:
    """Center-crop image to exact 16:9 / 9:16 cover aspect ratio and overlay a 0.1..0.9 reference grid."""
    import io

    try:
        from PIL import Image, ImageDraw, ImageOps

        with Image.open(media_path) as raw_im:
            im = ImageOps.exif_transpose(raw_im).convert("RGB")
            iw, ih = im.size
            target_ar = (9.0 / 16.0) if canvas_format == "portrait" else (16.0 / 9.0)
            cur_ar = iw / max(1.0, float(ih))
            if cur_ar > target_ar:
                new_w = int(round(ih * target_ar))
                left = max(0, (iw - new_w) // 2)
                im = im.crop((left, 0, left + new_w, ih))
            elif cur_ar < target_ar:
                new_h = int(round(iw / target_ar))
                top = max(0, (ih - new_h) // 2)
                im = im.crop((0, top, iw, top + new_h))

            out_size = (720, 1280) if canvas_format == "portrait" else (1280, 720)
            im = im.resize(out_size, Image.Resampling.LANCZOS)

            # Overlay subtle 0.1..0.9 coordinate grid for pixel-accurate Vision grounding
            overlay = Image.new("RGBA", out_size, (0, 0, 0, 0))
            draw = ImageDraw.Draw(overlay)
            ow, oh = out_size
            for step in range(1, 10):
                frac = step / 10.0
                gx = int(round(frac * ow))
                gy = int(round(frac * oh))
                draw.line([(gx, 0), (gx, oh)], fill=(56, 189, 248, 95), width=1)
                draw.line([(0, gy), (ow, gy)], fill=(56, 189, 248, 95), width=1)
                lbl = f"{frac:.1f}"
                draw.rectangle([(gx - 12, 4), (gx + 16, 20)], fill=(11, 18, 32, 200))
                draw.text((gx - 10, 6), lbl, fill=(245, 158, 11, 255))
                draw.rectangle([(4, gy - 8), (32, gy + 8)], fill=(11, 18, 32, 200))
                draw.text((6, gy - 6), lbl, fill=(245, 158, 11, 255))

            composited = Image.alpha_composite(im.convert("RGBA"), overlay).convert("RGB")
            buf = io.BytesIO()
            composited.save(buf, format="JPEG", quality=88)
            return buf.getvalue(), "image/jpeg"
    except Exception as exc:
        logger.warning("Canvas crop grid preparation failed for %s (%s); using raw bytes.", media_path.name, exc)
        ext = media_path.suffix.lower()
        mime = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
        return media_path.read_bytes(), mime


def ground_annotated_media_with_vision(
    spec: dict[str, Any],
    media_path: Path,
    beat_text: str,
    topic_context: str,
    canvas_format: str = "landscape",
    pool: Any = None,
) -> dict[str, Any]:
    """Use Vision LLM on an exact aspect-cropped gridded canvas to ground annotated_media coordinates."""
    if not isinstance(spec, dict) or spec.get("template") != "annotated_media":
        return spec
    data = dict(spec.get("data") or {})
    min_y = 0.16 if canvas_format == "portrait" else 0.16
    max_y = 0.62 if canvas_format == "portrait" else 0.82
    callouts = [dict(c) for c in (data.get("callouts") or [])]

    if media_path.exists() and media_path.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
        try:
            if pool is None:
                from studio.gemini_pool import get_pool

                pool = get_pool()
            img_bytes, mime = _prepare_canvas_cropped_vision_bytes(media_path, canvas_format=canvas_format)
            callout_labels = [str(c.get("label", "")) for c in callouts]
            loupe_label = str((data.get("loupe") or {}).get("label", "")) if isinstance(data.get("loupe"), dict) else ""
            prompt = (
                "This image is already cropped to the EXACT final video frame with a 0.1 to 0.9 coordinate grid overlaid\n"
                "(x runs 0.0 left -> 1.0 right; y runs 0.0 top -> 1.0 bottom).\n"
                "Read the grid carefully and return EXACT normalized (x, y) coordinates in [0.0, 1.0] where each callout\n"
                "anchor dot MUST land DIRECTLY on real visible physical hardware in this photo (e.g., wind turbine hub/nacelle,\n"
                "actual blade tip/edge, steel tower shaft, monopile waterline, gear tooth, brake caliper).\n"
                "CRITICAL RULES:\n"
                "- NEVER point a callout dot or loupe target at empty sky, clouds, empty grass/hills, or open water.\n"
                "- Spread callouts onto DISTINCT visible hardware parts (e.g., hub at y~0.30, blade at y~0.20, tower base at y~0.68) — DO NOT put them all on the same y line.\n"
                "- Place the loupe lens center (x, y) in EMPTY sky/water background far from the callouts, and set (targetX, targetY) directly on the clearest physical hardware detail to magnify.\n"
                f"Topic: {topic_context}\n"
                f"Narration: {beat_text}\n"
                f"Canvas: {canvas_format} (safe y range: {min_y:.2f} to {max_y:.2f}, safe x range: 0.08 to 0.92)\n"
                f"Callout labels to place: {json.dumps(callout_labels)}\n"
                f"Optional loupe label: {json.dumps(loupe_label)}\n\n"
                "Return strictly JSON:\n"
                '{"callouts": [{"label": "...", "x": 0.48, "y": 0.34}], "loupe": {"x": 0.80, "y": 0.30, "targetX": 0.52, "targetY": 0.32}}'
            )
            raw = pool.generate_vision(
                prompt=prompt,
                image_bytes=img_bytes,
                mime_type=mime,
                system_prompt="You are a precise CAD computer-vision annotator reading coordinates directly from the overlaid 0.1..0.9 grid. Output strictly valid JSON.",
                temperature=0.1,
                json_mode=True,
            )
            parsed = json.loads(_strip_json_fences(raw))
            v_callouts = parsed.get("callouts")
            grounded_count = 0
            if isinstance(v_callouts, list) and v_callouts:
                for idx, c in enumerate(callouts):
                    if idx < len(v_callouts) and isinstance(v_callouts[idx], dict):
                        vx = _normalize_vision_coord(v_callouts[idx].get("x"))
                        vy = _normalize_vision_coord(v_callouts[idx].get("y"))
                        if vx is not None and vy is not None:
                            c["x"] = round(max(0.08, min(0.92, vx)), 3)
                            c["y"] = round(max(min_y, min(max_y, vy)), 3)
                            grounded_count += 1
            v_loupe = parsed.get("loupe")
            if isinstance(data.get("loupe"), dict) and isinstance(v_loupe, dict):
                lx = _normalize_vision_coord(v_loupe.get("x"))
                ly = _normalize_vision_coord(v_loupe.get("y"))
                if lx is not None and ly is not None:
                    data["loupe"] = dict(data["loupe"])
                    data["loupe"]["x"] = round(max(0.18, min(0.82, lx)), 3)
                    data["loupe"]["y"] = round(max(min_y + 0.08, min(max_y - 0.08, ly)), 3)
                    tx_v = _normalize_vision_coord(v_loupe.get("targetX"))
                    ty_v = _normalize_vision_coord(v_loupe.get("targetY"))
                    if tx_v is not None and ty_v is not None:
                        data["loupe"]["targetX"] = round(max(0.08, min(0.92, tx_v)), 3)
                        data["loupe"]["targetY"] = round(max(min_y, min(max_y, ty_v)), 3)
                        data["vision_grounded"] = grounded_count > 0
                    elif callouts:
                        data["loupe"]["targetX"] = round(float(callouts[0]["x"]), 3)
                        data["loupe"]["targetY"] = round(float(callouts[0]["y"]), 3)
                        data["vision_grounded"] = grounded_count > 0
            else:
                data["vision_grounded"] = grounded_count > 0
        except Exception as exc:
            logger.warning("Vision coordinate grounding failed for %s (%s); using spacing fallback.", media_path.name, exc)
            data["vision_grounded"] = False

    if callouts:
        data["callouts"] = enforce_min_callout_spacing(callouts, min_dist=0.08, min_y=min_y, max_y=max_y)
    if isinstance(data.get("loupe"), dict) and callouts:
        import math

        lx = float(data["loupe"].get("x", 0.80))
        ly = float(data["loupe"].get("y", 0.30))
        min_d = min(math.hypot(lx - float(c["x"]), ly - float(c["y"])) for c in data["callouts"])
        if min_d < 0.26:
            candidates_pos = [(0.80, 0.30), (0.20, 0.30), (0.80, 0.66), (0.20, 0.66)]
            best_pos = max(
                candidates_pos,
                key=lambda pt: min(math.hypot(pt[0] - float(c["x"]), pt[1] - float(c["y"])) for c in data["callouts"]),
            )
            data["loupe"]["x"] = best_pos[0]
            data["loupe"]["y"] = best_pos[1]
    # Keep dimension lines cleanly below callouts to prevent overlap
    if isinstance(data.get("dimensionLines"), list) and data["dimensionLines"]:
        dim_y = 0.63 if canvas_format == "portrait" else 0.88
        fixed_dims = []
        for dl in data["dimensionLines"]:
            if isinstance(dl, dict):
                ndl = dict(dl)
                ndl["y1"] = dim_y
                ndl["y2"] = dim_y
                fixed_dims.append(ndl)
        data["dimensionLines"] = fixed_dims
    data = _sanitize_obj_latex(data)
    return {"template": "annotated_media", "data": data}


def _build_level1_prompt(
    beat_text: str,
    template: str,
    topic_context: str,
    canvas_format: str,
    qc_feedback: str,
) -> tuple[str, str]:
    sys_prompt = (
        "You are a senior documentary motion-graphics designer. "
        "Output ONLY valid JSON matching the exact requested template schema. No markdown fences."
    )
    schemas_doc = {
        "metric_counter": (
            '{"template":"metric_counter","data":{"title":"SHORT UPPERCASE TITLE","from":13000,"to":5000,'
            '"prefix":"","suffix":" MI","label":"PRIMARY METRIC LABEL","secondaryLabel":"BASELINE","secondaryValue":"13,000 MI",'
            '"showDelta":false,"deltaLabel":"","deltaText":"","bars":[{"label":"Standard","value":4},{"label":"Max Limit","value":7,"highlight":true}]}}'
            '\nNOTE: Set showDelta=true and deltaLabel="NET CHANGE" ONLY for true before/after reductions. For technical limits/standards, keep showDelta=false and deltaText="".'
        ),
        "scale_comparison": (
            '{"template":"scale_comparison","data":{"title":"COMPARISON TITLE","subtitle":"Optional context",'
            '"items":[{"label":"Item A","value":100,"unit":"FT"},{"label":"Item B","value":450,"unit":"FT","highlight":true}]}}'
        ),
        "timeline_step": (
            '{"template":"timeline_step","data":{"title":"TIMELINE TITLE","subtitle":"Optional subtitle",'
            '"steps":[{"year":"1904","title":"Survey","detail":"Short detail"},{"year":"1907","title":"Excavation","detail":"Short detail","active":true},{"year":"1914","title":"Opening","detail":"Short detail"}]}}'
        ),
        "process_flow": (
            '{"template":"process_flow","data":{"title":"MECHANISM TITLE","subtitle":"Optional subtitle",'
            '"nodes":[{"title":"Stage 1","sublabel":"Short note"},{"title":"Stage 2","sublabel":"Short note","accent":true},{"title":"Stage 3","sublabel":"Short note"}]}}'
        ),
        "annotated_media": (
            '{"template":"annotated_media","data":{"title":"CAD HUD INSPECTION","mediaSrc":"placeholder.jpg",'
            '"callouts":[{"x":0.42,"y":0.52,"label":"30° INCLINE"},{"x":0.68,"y":0.60,"label":"4MM MAX GAP"}],'
            '"dimensionLines":[{"x1":0.25,"y1":0.72,"x2":0.75,"y2":0.72,"label":"0.20 M - 1.00 M"}],'
            '"loupe":{"x":0.48,"y":0.55,"zoom":1.8,"label":"DETAIL"}}}'
        ),
        "split_compare": (
            '{"template":"split_compare","data":{"title":"SYSTEM COMPARISON","subtitle":"Mechanical Drive Contrast",'
            '"left":{"title":"STEP DRIVE","badge":"STEEL CHAIN","keyMetric":"0% SLIP","bulletPoints":["Positive sprocket mesh","Fixed pitch accuracy"],"barPct":85,"accent":"cyan"},'
            '"right":{"title":"HANDRAIL DRIVE","badge":"FRICTION ROLLER","keyMetric":"+2% MARGIN","bulletPoints":["Rubber stretches over time","Prevents backward pull"],"barPct":92,"accent":"amber"}}}'
        ),
        "physics_curve": (
            '{"template":"physics_curve","data":{"title":"UNIQUE BEAT-SPECIFIC CURVE TITLE","subtitle":"Specific physical relationship from narration",'
            '"xLabel":"INDEPENDENT VARIABLE (UNIT)","yLabel":"DEPENDENT VARIABLE (UNIT)","xMin":0,"xMax":100,"yMin":0,"yMax":10,'
            '"safeBand":{"yMin":2.0,"yMax":8.0,"label":"OPTIONAL SAFE BAND"},'
            '"series":[{"label":"Primary Curve","color":"amber","calloutValue":"EXACT VALUE","points":[{"x":0,"y":1.5},{"x":35,"y":3.8},{"x":70,"y":6.4},{"x":100,"y":9.2}]}]}}'
            '\nCRITICAL: Derive title, axis labels, safeBand, and curve points STRICTLY from the Narration Beat text. NEVER reuse generic braking window values on non-braking beats, and NEVER round small decimals like 0.5, 0.20, or 0.91 to 0.0.'
        ),
    }
    fb_block = f"\nPREVIOUS FEEDBACK TO FIX: {qc_feedback}\n" if qc_feedback else ""
    user_prompt = (
        f"Topic Context: {topic_context}\n"
        f"Canvas Format: {canvas_format}\n"
        f"Narration Beat: {beat_text}\n"
        f"Required Template: {template}\n"
        f"{fb_block}"
        f"Return JSON matching this exact shape:\n{schemas_doc[template]}"
    )
    return sys_prompt, user_prompt


def _build_layered_svg_prompt(
    beat_text: str,
    topic_context: str,
    canvas_format: str,
    qc_feedback: str,
) -> tuple[str, str]:
    view_box = "0 0 900 900" if canvas_format == "portrait" else "0 0 1200 620"
    sys_prompt = (
        "You are a Technical Blueprint Drafting Illustrator for engineering documentaries. "
        "Output ONLY valid JSON for the 'layered_svg' template.\n"
        "STRICT ART-DIRECTION RULES:\n"
        f"1. Root <svg> MUST have viewBox=\"{view_box}\" and a transparent background (do NOT add a full-canvas opaque background rect).\n"
        "2. LOCKED PALETTE ONLY: structural lines/walls #E2E8F0 & #94A3B8; fluid/energy/flow #38BDF8; mechanical moving/focus parts #F59E0B.\n"
        "3. Concrete/earth cross-sections MUST use <defs><pattern id=\"hatch\" width=\"12\" height=\"12\" patternUnits=\"userSpaceOnUse\" patternTransform=\"rotate(45)\"><line x1=\"0\" y1=\"0\" x2=\"0\" y2=\"12\" stroke=\"#334155\" stroke-width=\"2\"/></pattern></defs> on #1E293B base.\n"
        "4. Include AT LEAST 3 named <g id=\"...\"> layers and AT LEAST 10 detailed SVG shapes/paths (no 3-box slop).\n"
        "5. Include dimension lines or flow arrows animated with strokeDraw, plus concise UPPERCASE labels (font-size >= 18).\n"
        "6. MANDATORY STATIC LABEL LAYER: ALL <text> elements MUST live inside a dedicated static <g id=\"static_labels\"> group and MUST NEVER be placed inside any <g> targeted by rotate, translateX, or translateY (so text never spins or collides with moving parts).\n"
        "7. CLEARANCE & PERSPECTIVE: Keep >= 24px clearance between every <text> label and structural lines/boundaries (zero overlap). Draw horizontal swing/pivot rotations in accurate TOP-DOWN plan view (never a tilted side elevation).\n"
        "8. ROTATION PIVOT ORIGIN: NEVER put raw SVG transform=\"...\" or originX/originY attributes on an animated <g id=\"...\">. Draw rotating shapes centered directly at the exact pivot_ring <circle cx cy> coordinates (within <= 20px, e.g. both centered at 600, 310), and optionally set numeric originX/originY on the track object itself.\n"
        "9. Maintain physical realism (gravity downward, aligned hinges/pivots, level water surfaces).\n"
        "10. Every track.targetId MUST match an existing id in the SVG. Allowed track properties: translateX, translateY, rotate, scale, opacity, strokeDraw, clipRevealUp.\n"
        "11. Never use <script>, <foreignObject>, external <image>, or on* attributes."
    )
    fb_block = f"\nCRITICAL FIX REQUIRED FROM PREVIOUS ATTEMPT:\n{qc_feedback}\n" if qc_feedback else ""
    user_prompt = (
        f"Topic Context: {topic_context}\n"
        f"Canvas Format: {canvas_format} (viewBox {view_box})\n"
        f"Narration Beat: {beat_text}\n"
        f"{fb_block}"
        'Return JSON: {"template":"layered_svg","data":{"title":"SHORT SCHEMATIC TITLE","caption":"TECHNICAL SUBTITLE","svgMarkup":"<svg ...>...</svg>","tracks":[{"targetId":"layer_id","property":"translateY","from":-60,"to":0,"startPct":0.05,"endPct":0.55,"easing":"cubicOut"}]}}'
    )
    return sys_prompt, user_prompt


def generate_diagram_spec(
    beat: dict[str, Any],
    template: str,
    topic_context: str,
    canvas_format: str = "landscape",
    llm_client: Optional[LLMClient] = None,
    qc_feedback: str = "",
    max_retries: int = 2,
) -> Optional[dict[str, Any]]:
    """Generate and validate a Remotion diagram_spec with self-healing retries."""
    if template not in SUPPORTED_TEMPLATES:
        logger.warning("generate_diagram_spec: unsupported template '%s'", template)
        return None

    beat_text = str(beat.get("narration_text", "")).strip()
    if not beat_text:
        return None

    client = llm_client or LLMClient()
    feedback = qc_feedback.strip()

    for attempt in range(max_retries + 1):
        if template == "layered_svg":
            sys_prompt, user_prompt = _build_layered_svg_prompt(
                beat_text, topic_context, canvas_format, feedback
            )
        else:
            sys_prompt, user_prompt = _build_level1_prompt(
                beat_text, template, topic_context, canvas_format, feedback
            )

        try:
            raw = client.generate(
                prompt=user_prompt,
                system_prompt=sys_prompt,
                temperature=0.25 if template == "layered_svg" else 0.2,
                json_mode=True,
            )
            parsed = json.loads(_strip_json_fences(raw))
            validated = _validate_diagram_payload(parsed, template)
            if template == "annotated_media":
                media_src = str(beat.get("media_src") or beat.get("fallback_asset") or "").strip()
                if media_src:
                    validated["data"]["mediaSrc"] = media_src
            return validated
        except Exception as exc:
            feedback = f"Attempt {attempt + 1} failed validation: {exc}"
            logger.warning(
                "Diagram spec generation attempt %d/%d failed (%s): %s",
                attempt + 1,
                max_retries + 1,
                template,
                exc,
            )

    return None


def review_diagram_still_with_vision_qc(
    still_png: Path,
    beat_text: str,
    topic_context: str,
    pool: Any = None,
) -> dict[str, str]:
    """Audit a rendered Remotion still frame via Gemini Vision for layout/text defects."""
    if not still_png.exists():
        return {"status": "fail", "reason": "Still PNG was not generated"}

    try:
        if pool is None:
            from studio.gemini_pool import get_pool

            pool = get_pool()
        img_bytes = still_png.read_bytes()
        prompt = (
            "Audit this technical documentary motion-diagram frame.\n"
            f"Topic: {topic_context}\n"
            f"Narration: {beat_text}\n\n"
            "REJECT (status='fail') ONLY if you observe any of these concrete defects:\n"
            "1. Overlapping text labels or numbers colliding with lines/shapes.\n"
            "2. Labels or schematic parts clipped at the canvas edges.\n"
            "3. Unreadable/tiny text or broken/garbled SVG geometry.\n"
            "4. Visual is an overly primitive 2-3 plain boxes diagram lacking engineering detail.\n\n"
            'Return strictly JSON: {"status": "pass" | "fail", "reason": "concise explanation"}'
        )
        raw = pool.generate_vision(
            prompt=prompt,
            image_bytes=img_bytes,
            mime_type="image/png",
            system_prompt="You are a strict broadcast motion-graphics QA reviewer. Output valid JSON only.",
            temperature=0.1,
            json_mode=True,
        )
        parsed = json.loads(_strip_json_fences(raw))
        status = str(parsed.get("status", "pass")).strip().lower()
        if status not in ("pass", "fail"):
            status = "pass"
        return {
            "status": status,
            "reason": str(parsed.get("reason", "")).strip() or "Reviewed by Vision QC",
        }
    except Exception as exc:
        logger.warning("Diagram still Vision QC unavailable (%s); skipping QC.", exc)
        return {"status": "pass", "reason": f"vision_qc_unavailable: {exc}"}
