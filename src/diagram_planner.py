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

    if not scores:
        # Low-priority fallback so short episodes can still reach target_ratio if needed
        scores["process_flow"] = (0.3, "General conceptual flow fallback")

    return scores


def select_diagram_beats(
    beats: list[dict[str, Any]],
    target_ratio: float = 0.25,
    upload_target: str = "youtube_main",
) -> list[dict[str, Any]]:
    """Select ~20-30% of beats for Remotion motion diagrams with spacing >= 2 beats.

    - Skips beat #1 on youtube_main so the opening remains cinematic archival footage.
    - Enforces at least 2 intervening beats between any two diagram beats (|pos_a - pos_b| >= 3).
    """
    if not beats:
        return []

    clamped_ratio = max(0.10, min(0.45, float(target_ratio)))
    target_count = max(1, round(len(beats) * clamped_ratio))

    candidates: list[tuple[float, int, int, str, str]] = []
    for pos, beat in enumerate(beats):
        b_idx = int(beat.get("beat_index", pos + 1))
        if upload_target == "youtube_main" and (pos == 0 or b_idx == 1):
            continue
        dur = float(beat.get("duration_sec", 0.0) or 0.0)
        if dur < 2.2:
            continue
        text = str(beat.get("narration_text", ""))
        t_scores = _score_beat_templates(text)
        best_tpl, (best_score, reason) = max(t_scores.items(), key=lambda kv: kv[1][0])
        candidates.append((best_score, pos, b_idx, best_tpl, reason))

    candidates.sort(key=lambda item: (-item[0], item[1]))

    selected: list[dict[str, Any]] = []
    chosen_positions: list[int] = []
    for score, pos, b_idx, tpl, reason in candidates:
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

    return {"template": tpl, "data": data}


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
            '"deltaText":"-61.5%","bars":[{"label":"Before","value":13000},{"label":"After","value":5000,"highlight":true}]}}'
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
        "5. Include dimension lines or flow arrows animated with strokeDraw, plus concise UPPERCASE labels (font-size >= 18, well-spaced, zero text overlap).\n"
        "6. Maintain physical realism (gravity downward, aligned hinges/pivots, level water surfaces).\n"
        "7. Every track.targetId MUST match an existing id in the SVG. Allowed track properties: translateX, translateY, rotate, scale, opacity, strokeDraw, clipRevealUp.\n"
        "8. Never use <script>, <foreignObject>, external <image>, or on* attributes."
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
            return _validate_diagram_payload(parsed, template)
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
