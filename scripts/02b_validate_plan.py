"""Stage 02b: Fail-Fast Deterministic Pre-Render Plan Validator."""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.editorial_router import is_editorial_mode
from src.schemas import BriefConfig, VisualPlan
from src.storyboard_preview import generate_storyboard_html
from src.visual_guardrail import check_topic_relevance

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("02b_validate_plan")


def _extract_media_filename(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    return Path(s).name


def validate_episode_plan(episode_dir: Path) -> dict[str, Any]:
    """Run all 6 deterministic pre-render contracts on visual_plan.json."""
    ep_dir = Path(episode_dir).resolve()
    work_dir = ep_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)

    brief = BriefConfig.model_validate_json((ep_dir / "brief.json").read_text(encoding="utf-8"))
    plan = VisualPlan.model_validate_json((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))

    errors: list[str] = []
    warnings: list[str] = []
    beats = plan.beats
    n_beats = len(beats)

    own_media = ep_dir / "work" / "media"
    parent_media = (ep_dir.parent / brief.companion_of / "work" / "media") if brief.companion_of else None
    diag_path = work_dir / "fetch_diagnostics.json"
    fetch_diag = json.loads(diag_path.read_text(encoding="utf-8")) if diag_path.exists() else {"sources": {}}

    editorial_active = is_editorial_mode(brief)
    # 1. Asset Isolation + 2. Zero-Repeat
    media_uses: list[str] = []
    cutaway_uses: list[str] = []
    for b in beats:
        is_diag = b.media_type == "motion_diagram" or b.asset_type == "motion_diagram"
        if editorial_active and (
            b.editorial_asset_path
            or (b.asset_filename or "").startswith("EDITORIAL_PLACEHOLDER:")
            or b.visual_type in ("minimal_hud_stat", "cutaway_pan")
        ):
            if b.visual_type == "cutaway_pan" and b.editorial_asset_path:
                cutaway_uses.append(Path(b.editorial_asset_path).name)
            continue
        ds = b.diagram_spec or {}
        tpl = str(ds.get("template", ""))
        fn = b.asset_filename if (not is_diag or tpl == "annotated_media") else ""
        if tpl == "annotated_media":
            msrc = _extract_media_filename(str((ds.get("data") or {}).get("mediaSrc", "")))
            if msrc and not msrc.startswith("staged/"):
                fn = msrc
        if fn:
            media_uses.append(fn)
            if own_media.exists():
                in_own = (own_media / fn).exists()
                in_parent = bool(parent_media and (parent_media / fn).exists())
                if not (in_own or in_parent):
                    errors.append(
                        f"[Isolation] Beat {b.beat_index:03d} uses '{fn}' which is outside episode work/media/."
                    )

    use_counts = Counter(media_uses)
    max_reuse = max(use_counts.values()) if use_counts else 0
    if brief.strict_unique_scenes and max_reuse > 1:
        dups = {k: v for k, v in use_counts.items() if v > 1}
        errors.append(
            f"[Zero-Repeat] strict_unique_scenes=True violated: max_asset_reuse={max_reuse}, duplicates={dups}"
        )
    elif editorial_active and max_reuse > 2:
        over = {k: v for k, v in use_counts.items() if v > 2}
        errors.append(
            f"[StockReuse] Editorial stock asset reuse > 2 violated: max_asset_reuse={max_reuse}, over={over}"
        )

    # 3. Source Health & Stock Sufficiency
    pexels_diag = (fetch_diag.get("sources") or {}).get("pexels", {})
    if "pexels" in [s.lower() for s in (brief.sources_enabled or [])]:
        for err in pexels_diag.get("http_errors", []):
            if any(code in str(err) for code in ("401", "403", "429", "500", "502", "503")):
                errors.append(f"[SourceHealth] Pexels HTTP error: {err}")
    approved_path = work_dir / "approved_assets.json"
    cutaway_counts = Counter(cutaway_uses)
    max_cutaway_reuse = max(cutaway_counts.values()) if cutaway_counts else 0
    if approved_path.exists():
        try:
            ap_raw = json.loads(approved_path.read_text(encoding="utf-8"))
            ap_cnt = len(ap_raw.get("assets") or ap_raw.get("approved") or [])
        except Exception:
            ap_cnt = 0
        if brief.strict_unique_scenes and max_cutaway_reuse > 1 and ap_cnt >= len(beats):
            c_dups = {k: v for k, v in cutaway_counts.items() if v > 1}
            errors.append(
                f"[Zero-Repeat] strict_unique_scenes=True violated on cutaway_pan: max_cutaway_reuse={max_cutaway_reuse}, duplicates={c_dups}"
            )
        approved_list = json.loads(approved_path.read_text(encoding="utf-8")).get("assets", [])
        if len(set(approved_list)) < len(set(media_uses)):
            errors.append(
                f"[SourceHealth] Approved unique assets ({len(set(approved_list))}) < required media beats ({len(set(media_uses))})."
            )

    # 4. Remotion Distribution (Q1-Q4)
    diag_beats = [b for b in beats if b.media_type == "motion_diagram" or b.asset_type == "motion_diagram"]
    diag_ratio = len(diag_beats) / max(1, n_beats)
    q_ratios: dict[str, float] = {}
    for q_idx in range(4):
        qs = (q_idx * n_beats) // 4
        qe = ((q_idx + 1) * n_beats) // 4
        slice_b = beats[qs:qe]
        d_in_q = sum(1 for b in slice_b if b.media_type == "motion_diagram" or b.asset_type == "motion_diagram")
        q_ratios[f"Q{q_idx + 1}"] = round(d_in_q / max(1, len(slice_b)), 3)

    if editorial_active:
        if diag_beats:
            errors.append(
                f"[EditorialMode] Remotion motion_diagram beats are hard-disabled in scale_mechanics_editorial mode (found {len(diag_beats)})."
            )
    elif brief.enable_motion_diagrams:
        target = float(brief.motion_diagram_ratio)
        if abs(diag_ratio - target) > 0.08:
            errors.append(
                f"[Distribution] Total Remotion ratio {diag_ratio:.2f} outside target {target:.2f} ± 0.08 ({len(diag_beats)}/{n_beats})."
            )
        if n_beats >= 20 and target >= 0.45:
            for qk, qv in q_ratios.items():
                if qv < 0.35:
                    errors.append(
                        f"[Distribution] Quartile {qk} Remotion ratio {qv:.2f} < 0.35 minimum for 55% explainer."
                    )
                elif qv > 0.70:
                    errors.append(
                        f"[Distribution] Quartile {qk} Remotion ratio {qv:.2f} > 0.70 maximum for 55% explainer."
                    )
            # Enforce max 3 consecutive pure Remotion beats (non-annotated_media)
            consec_pure = 0
            for b in beats:
                is_diag = b.media_type == "motion_diagram" or b.asset_type == "motion_diagram"
                tpl = str((b.diagram_spec or {}).get("template", ""))
                if is_diag and tpl != "annotated_media":
                    consec_pure += 1
                    if consec_pure > 3:
                        errors.append(
                            f"[Distribution] >3 consecutive pure Remotion beats ending at Beat {b.beat_index:03d}."
                        )
                        break
                else:
                    consec_pure = 0
        if beats:
            b1 = beats[0]
            b1_tpl = (b1.diagram_spec or {}).get("template", "")
            if (b1.media_type == "motion_diagram" or b1.asset_type == "motion_diagram") and b1_tpl != "annotated_media":
                errors.append("[Distribution] Beat #1 (00:00) cannot be a plain Remotion diagram.")
        for i in range(1, n_beats):
            t_prev = ((beats[i - 1].diagram_spec or {}).get("template") or "") if beats[i - 1].media_type == "motion_diagram" else ""
            t_cur = ((beats[i].diagram_spec or {}).get("template") or "") if beats[i].media_type == "motion_diagram" else ""
            if t_prev == "process_flow" and t_cur == "process_flow":
                errors.append(f"[Distribution] Consecutive process_flow beats at Beat {beats[i-1].beat_index} & {beats[i].beat_index}.")
            if t_prev == "layered_svg" and t_cur == "layered_svg":
                errors.append(f"[Distribution] Consecutive layered_svg beats at Beat {beats[i-1].beat_index} & {beats[i].beat_index}.")

    # 5. Data & Number Integrity + Anti-Static & Callout Spacing
    is_portrait = brief.canvas_format == "portrait" or brief.upload_target == "youtube_shorts"
    max_img_dur = 4.0 if is_portrait else 7.0
    curve_titles: set[str] = set()
    prev_stat_val = ""
    seen_hud_cards: dict[str, int] = {}
    for b in beats:
        nar_low = b.narration_text.lower()
        if (
            brief.strict_unique_scenes
            and b.visual_type == "minimal_hud_stat"
            and b.hud_text
            and str(b.hud_text).strip()
        ):
            hud_norm = str(b.hud_text).strip().upper()
            if hud_norm in seen_hud_cards:
                errors.append(
                    f"[DuplicateHUD] Beat {b.beat_index:03d} duplicates minimal_hud_stat '{hud_norm}' already shown at Beat {seen_hud_cards[hud_norm]:03d}."
                )
            else:
                seen_hud_cards[hud_norm] = b.beat_index
        if (
            b.media_type == "image"
            and b.duration_sec > max_img_dur
            and b.visual_type not in ("cutaway_pan", "minimal_hud_stat", "hero_clip")
        ):
            errors.append(
                f"[AntiStatic] Beat {b.beat_index:03d} plain image duration {b.duration_sec:.2f}s > {max_img_dur:.1f}s limit."
            )
        # Check stat_callout unit hygiene & consecutive duplicate
        if isinstance(b.stat_callout, dict) and b.stat_callout:
            sc_val_raw = str(b.stat_callout.get("value", "")).strip()
            sc_val_up = sc_val_raw.upper()
            if sc_val_up and sc_val_up == prev_stat_val:
                errors.append(
                    f"[StatCallout] Beat {b.beat_index:03d} duplicates consecutive stat_callout '{sc_val_raw}'."
                )
            prev_stat_val = sc_val_up
            sc_val = sc_val_raw.lower()
            sc_lbl = str(b.stat_callout.get("label", "")).upper()
            has_linear_unit = any(u in nar_low for u in ("meter", "meters", "feet", "foot", "tall", "high", "depth")) and "per second" not in nar_low
            if ("METERS" in sc_val or "VERTICAL SCALE" in sc_lbl) and not has_linear_unit and (
                "degree" in nar_low or "m/s" in nar_low or "per second" in nar_low
            ):
                errors.append(
                    f"[UnitIntegrity] Beat {b.beat_index:03d} stat_callout '{sc_val}'/'{sc_lbl}' mislabeled on non-linear unit narration."
                )

        if b.media_type == "motion_diagram" or b.asset_type == "motion_diagram":
            ds = b.diagram_spec or {}
            tpl = str(ds.get("template", "")).strip()
            data = ds.get("data")
            if not tpl or not isinstance(data, dict) or not data:
                errors.append(f"[DiagramData] Beat {b.beat_index:03d} has empty/invalid diagram_spec.")
                continue
            if tpl == "physics_curve":
                ctitle = str(data.get("title", "")).strip().upper()
                if ctitle in curve_titles:
                    errors.append(f"[DiagramData] Duplicate physics_curve title '{ctitle}' at Beat {b.beat_index:03d}.")
                curve_titles.add(ctitle)
            if tpl == "annotated_media":
                import math
                callouts_list = data.get("callouts") or []
                for ci in range(len(callouts_list)):
                    for cj in range(ci + 1, len(callouts_list)):
                        try:
                            dist = math.hypot(
                                float(callouts_list[ci]["x"]) - float(callouts_list[cj]["x"]),
                                float(callouts_list[ci]["y"]) - float(callouts_list[cj]["y"]),
                            )
                            if dist < 0.08 - 1e-6:
                                errors.append(
                                    f"[AnnotatedMedia] Beat {b.beat_index:03d} callouts {ci} & {cj} too close (dist={dist:.3f} < 0.08)."
                                )
                        except (KeyError, TypeError, ValueError):
                            pass
            if tpl == "scale_comparison":
                units_norm = {
                    str(it.get("unit", "")).strip().upper()
                    for it in (data.get("items") or [])
                    if isinstance(it, dict) and str(it.get("unit", "")).strip()
                }
                if len(units_norm) > 1 and any(u in units_norm for u in ("%", "PERCENT")):
                    errors.append(
                        f"[UnitIntegrity] Beat {b.beat_index:03d} scale_comparison mixes incompatible units {sorted(units_norm)}."
                    )
            # Check raw LaTeX leaks & imperial unit consistency
            dump_str = json.dumps(data)
            if re.search(r"\$[^$]*(?:\\propto|\^[0-9]|\\times|\$\$)", dump_str):
                errors.append(f"[LatexHygiene] Beat {b.beat_index:03d} contains raw LaTeX math in diagram_spec.")
            if getattr(brief, "unit_system", "imperial_first") == "imperial_first" and re.search(r"°C\b|\bCelsius\b", dump_str, re.IGNORECASE):
                errors.append(f"[UnitIntegrity] Beat {b.beat_index:03d} uses °C/Celsius when unit_system=='imperial_first'.")
            # Check accidental 0.0 / 0 M truncation when narration mentions non-zero decimals
            has_small_dec = bool(re.search(r"\b0\.[1-9]\d*\b", b.narration_text))
            if has_small_dec and re.search(r"\b0\.0\s*m/s\b|:\s*0\s*M\b", dump_str, re.IGNORECASE):
                errors.append(f"[NumberIntegrity] Beat {b.beat_index:03d} truncated small decimal to 0 in diagram data.")

    # 6. Off-Topic & Quarantine Gate
    topic_ctx = f"{brief.title} {brief.topic} {brief.era_context}"
    for fn in set(media_uses):
        mpath = None
        for base in (own_media, parent_media, PROJECT_ROOT / "vault" / "media"):
            if base is not None and (base / fn).exists():
                mpath = base / fn
                break
        hay = fn
        if mpath is not None:
            meta_p = mpath.with_suffix(".meta.json")
            if meta_p.exists():
                try:
                    m = json.loads(meta_p.read_text(encoding="utf-8"))
                    def _join_meta(val: Any) -> str:
                        if isinstance(val, list):
                            return " ".join(str(x) for x in val if x)
                        return str(val or "")
                    hay = " ".join([
                        fn,
                        str(m.get("title", "")),
                        _join_meta(m.get("tags")),
                        _join_meta(m.get("keywords")),
                        str(m.get("description", "")),
                        str(m.get("source_query", "")),
                    ])
                except Exception:
                    pass
        rel_err = check_topic_relevance(hay, topic_ctx)
        if rel_err:
            errors.append(f"[OffTopic] Asset '{fn}' failed topic relevance gate: {rel_err}")
        hay_low = hay.lower()
        for bad_kw in ("aircraft", "jet engine", "rottingdean", "traditional windmill", "radio city"):
            if bad_kw in hay_low:
                errors.append(f"[OffTopic] Asset '{fn}' contains banned off-topic term '{bad_kw}' in metadata.")
                break

    report = {
        "episode_id": brief.episode_id,
        "passed": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "metrics": {
            "total_beats": n_beats,
            "diagram_beats": len(diag_beats),
            "diagram_ratio": round(diag_ratio, 3),
            "quartile_remotion_ratios": q_ratios,
            "max_asset_reuse": max_reuse,
            "max_cutaway_reuse": max_cutaway_reuse,
            "unique_media_used": len(set(media_uses)),
        },
    }
    (work_dir / "validation_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    html_path = generate_storyboard_html(ep_dir, validation_report=report)
    logger.info("Generated Storyboard HTML -> %s", html_path)
    return report


def run(episode_dir: Path, force: bool = False) -> None:
    report = validate_episode_plan(episode_dir)
    if not report["passed"]:
        for err in report["errors"]:
            logger.error("GATE 02b FAIL: %s", err)
        raise RuntimeError(f"Gate 02b failed with {len(report['errors'])} violation(s); see work/validation_report.json")
    logger.info(
        "GATE 02b PASS: %s (diagrams=%d/%d, max_reuse=%d, quartiles=%s)",
        report["episode_id"],
        report["metrics"]["diagram_beats"],
        report["metrics"]["total_beats"],
        report["metrics"]["max_asset_reuse"],
        report["metrics"]["quartile_remotion_ratios"],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Stage 02b: Fail-Fast Pre-Render Plan Validator.")
    parser.add_argument("--episode", required=True, type=Path, help="Path to episode directory")
    parser.add_argument("--force", action="store_true", help="Re-run validation")
    args = parser.parse_args()
    run(args.episode.resolve(), force=args.force)


if __name__ == "__main__":
    main()
