"""Unit tests for Patch S10.1 (Remotion Motion Diagram Engine)."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.diagram_planner import generate_diagram_spec, select_diagram_beats
from src.remotion_renderer import validate_and_sanitize_svg
from src.schemas import BriefConfig, VisualBeat, VisualPlan

_SPEC_03 = importlib.util.spec_from_file_location(
    "compose_beats_s10", PROJECT_ROOT / "scripts" / "03_compose_beats.py"
)
assert _SPEC_03 and _SPEC_03.loader
_MOD_03 = importlib.util.module_from_spec(_SPEC_03)
sys.modules["compose_beats_s10"] = _MOD_03
_SPEC_03.loader.exec_module(_MOD_03)


VALID_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 450">
  <g id="chamber_wall">
    <rect x="50" y="50" width="700" height="350" fill="#111827" stroke="#1E293B" />
  </g>
  <g id="water_level">
    <rect x="60" y="200" width="320" height="190" fill="#38BDF8" opacity="0.7" />
  </g>
  <g id="gate_leaf">
    <rect x="390" y="90" width="24" height="300" fill="#F59E0B" />
  </g>
</svg>"""


class TestPatchS10Remotion(unittest.TestCase):
    def test_schema_backward_compatibility(self) -> None:
        brief_path = PROJECT_ROOT / "episodes" / "ep00_smoke_test" / "brief.json"
        if brief_path.exists():
            brief = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))
            self.assertFalse(brief.enable_motion_diagrams)

        minimal = BriefConfig(
            episode_id="ep_test",
            title="Test Episode",
            topic="Engineering locks and canals",
            target_duration_minutes=2.0,
            era_context="1914 industrial",
            search_era_keywords=["canal lock"],
        )
        self.assertFalse(minimal.enable_motion_diagrams)

        beat = VisualBeat(
            beat_index=1,
            start_sec=0.0,
            end_sec=4.0,
            duration_sec=4.0,
            narration_text="Water fills the chamber.",
            asset_type="motion_diagram",
            diagram_spec={
                "template": "metric_counter",
                "data": {"from": 0, "to": 100, "label": "TONS"},
            },
            similarity_score=1.0,
        )
        self.assertEqual(beat.media_type, "motion_diagram")
        self.assertEqual(beat.asset_filename, "motion_diagram")
        self.assertIsNotNone(beat.diagram_spec)

    def test_svg_sanitizer_accepts_valid_svg(self) -> None:
        tracks = [
            {
                "targetId": "water_level",
                "property": "clipRevealUp",
                "from": 0.2,
                "to": 1.0,
                "startPct": 0.0,
                "endPct": 0.8,
            },
            {
                "targetId": "gate_leaf",
                "property": "translateY",
                "from": -60,
                "to": 0,
                "startPct": 0.0,
                "endPct": 0.6,
            },
        ]
        cleaned = validate_and_sanitize_svg(VALID_SVG, tracks)
        self.assertIn("water_level", cleaned)
        self.assertIn("gate_leaf", cleaned)

    def test_svg_sanitizer_rejects_script_and_missing_target(self) -> None:
        bad_script = VALID_SVG.replace("</svg>", "<script>alert(1)</script></svg>")
        with self.assertRaises(ValueError):
            validate_and_sanitize_svg(bad_script, [])

        bad_onload = VALID_SVG.replace("<svg ", '<svg onload="alert(1)" ')
        with self.assertRaises(ValueError):
            validate_and_sanitize_svg(bad_onload, [])

        bad_foreign = VALID_SVG.replace(
            "</svg>", "<foreignObject><div>hi</div></foreignObject></svg>"
        )
        with self.assertRaises(ValueError):
            validate_and_sanitize_svg(bad_foreign, [])

        bad_ext_img = VALID_SVG.replace(
            "</svg>", '<image href="https://evil.example/x.png" /></svg>'
        )
        with self.assertRaises(ValueError):
            validate_and_sanitize_svg(bad_ext_img, [])

        no_viewbox = VALID_SVG.replace(' viewBox="0 0 800 450"', "")
        with self.assertRaises(ValueError):
            validate_and_sanitize_svg(no_viewbox, [])

        with self.assertRaises(ValueError):
            validate_and_sanitize_svg(
                VALID_SVG,
                [
                    {
                        "targetId": "non_existent_layer",
                        "property": "opacity",
                        "from": 0,
                        "to": 1,
                        "startPct": 0,
                        "endPct": 1,
                    }
                ],
            )

    def test_compose_beats_fallback_on_remotion_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            out_mp4 = tmp_dir / "beat_001.mp4"
            task = _MOD_03.BeatRenderTask(
                beat_index=1,
                n_frames=30,
                width=640,
                height=360,
                media_path=tmp_dir / "motion_diagram",
                media_type="motion_diagram",
                camera_motion="none",
                clip_start_sec=0.0,
                badge_png=None,
                lower_third_png=None,
                title_card_png=None,
                stat_callout_png=None,
                stat_start_s=0.0,
                stat_dur_s=0.0,
                color_grade_preset="none",
                out_mp4=out_mp4,
                diagram_spec={
                    "template": "metric_counter",
                    "data": {"from": 0, "to": 100, "label": "TEST"},
                },
                canvas_format="landscape",
                fallback_media_path=None,
                fallback_media_type=None,
            )

            with patch.object(_MOD_03, "render_motion_diagram", return_value=False) as mock_rd:
                idx, fname = _MOD_03._render_worker(task)

            mock_rd.assert_called_once()
            self.assertEqual(idx, 1)
            self.assertEqual(fname, "beat_001.mp4")
            self.assertTrue(out_mp4.exists())
            self.assertGreater(out_mp4.stat().st_size, 1000)

            dur, nb_frames, w, h = _MOD_03._probe_video_info(out_mp4)
            self.assertEqual((w, h), (640, 360))
            self.assertEqual(nb_frames, 30)
            self.assertAlmostEqual(dur, 1.0, delta=0.1)

    def test_select_diagram_beats_ratio_spacing_and_skip_beat1(self) -> None:
        beats = [
            {"beat_index": 1, "duration_sec": 5.0, "narration_text": "13,000 miles reduced to 5,000 miles in 1914."},
            {"beat_index": 2, "duration_sec": 5.0, "narration_text": "The lock gate hydraulic chamber equalized water pressure."},
            {"beat_index": 3, "duration_sec": 5.0, "narration_text": "From 1904 to 1914 excavation progressed across 50 miles."},
            {"beat_index": 4, "duration_sec": 5.0, "narration_text": "Shipping volume dropped from 13,000 miles to 5,000 miles."},
            {"beat_index": 5, "duration_sec": 5.0, "narration_text": "First water enters, then the valve opens, finally ships pass."},
            {"beat_index": 6, "duration_sec": 5.0, "narration_text": "Concrete walls 50 feet thick held back Gatun Lake."},
            {"beat_index": 7, "duration_sec": 5.0, "narration_text": "The turbine converts gravity head compared to older pumps."},
            {"beat_index": 8, "duration_sec": 5.0, "narration_text": "In 1906, 1909, and 1914 major milestones were reached."},
            {"beat_index": 9, "duration_sec": 5.0, "narration_text": "Ships rose 85 feet through three lock steps."},
            {"beat_index": 10, "duration_sec": 5.0, "narration_text": "Global maritime trade shifted permanently."},
        ]
        selected = select_diagram_beats(beats, target_ratio=0.25, upload_target="youtube_main")
        indices = [s["beat_index"] for s in selected]
        self.assertNotIn(1, indices)
        self.assertGreaterEqual(len(indices), 2)
        self.assertLessEqual(len(indices), 3)
        for a, b in zip(indices, indices[1:]):
            self.assertGreaterEqual(b - a, 3)

    def test_generate_diagram_spec_self_healing_retry_on_primitive_and_missing_target(self) -> None:
        bad_primitive_svg = json.dumps(
            {
                "template": "layered_svg",
                "data": {
                    "title": "LOCK",
                    "svgMarkup": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 620"><g id="a"><rect x="10" y="10" width="50" height="50"/></g><g id="b"></g><g id="c"></g></svg>',
                    "tracks": [{"targetId": "missing_id", "property": "opacity", "from": 0, "to": 1, "startPct": 0, "endPct": 1}],
                },
            }
        )
        good_svg = json.dumps(
            {
                "template": "layered_svg",
                "data": {
                    "title": "HYDRAULIC LOCK CHAMBER",
                    "caption": "CROSS-SECTION // GRAVITY EQUALIZATION",
                    "svgMarkup": (
                        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 620">'
                        '<defs><pattern id="hatch" width="12" height="12" patternUnits="userSpaceOnUse"><line x1="0" y1="0" x2="0" y2="12" stroke="#334155" stroke-width="2"/></pattern></defs>'
                        '<g id="walls"><rect x="80" y="450" width="1040" height="90" fill="url(#hatch)" stroke="#94A3B8"/><rect x="80" y="120" width="50" height="330" fill="#1E293B" stroke="#E2E8F0"/><rect x="1070" y="120" width="50" height="330" fill="#1E293B" stroke="#E2E8F0"/></g>'
                        '<g id="water_level"><rect x="132" y="200" width="440" height="250" fill="#38BDF8"/><line x1="132" y1="200" x2="572" y2="200" stroke="#E2E8F0" stroke-width="3"/><text x="160" y="185" fill="#E2E8F0" font-size="20">CHAMBER A</text></g>'
                        '<g id="gate_leaf"><rect x="580" y="130" width="32" height="320" fill="#F59E0B" stroke="#E2E8F0"/><line x1="596" y1="90" x2="596" y2="130" stroke="#94A3B8" stroke-width="2"/><circle cx="596" cy="130" r="6" fill="#F59E0B"/></g>'
                        "</svg>"
                    ),
                    "tracks": [
                        {"targetId": "water_level", "property": "clipRevealUp", "from": 0.2, "to": 1.0, "startPct": 0.2, "endPct": 0.8},
                        {"targetId": "gate_leaf", "property": "translateY", "from": -80, "to": 0, "startPct": 0.0, "endPct": 0.5},
                    ],
                },
            }
        )
        mock_llm = MagicMock()
        mock_llm.generate.side_effect = [bad_primitive_svg, good_svg]

        spec = generate_diagram_spec(
            beat={"beat_index": 2, "narration_text": "Water equalizes through the miter gate."},
            template="layered_svg",
            topic_context="Panama Canal Locks",
            canvas_format="landscape",
            llm_client=mock_llm,
            max_retries=2,
        )
        self.assertIsNotNone(spec)
        self.assertEqual(mock_llm.generate.call_count, 2)
        self.assertEqual(spec["template"], "layered_svg")
        self.assertIn("gate_leaf", spec["data"]["svgMarkup"])

    def test_02_matcher_fallback_asset_and_disabled_backward_compat(self) -> None:
        # Ensure VisualBeat stores fallback_asset when motion_diagram is applied,
        # and BriefConfig defaults keep enable_motion_diagrams=False.
        cfg_default = BriefConfig(
            episode_id="ep_compat",
            title="Compat",
            topic="Canal engineering history",
            target_duration_minutes=2.0,
            era_context="1914",
            search_era_keywords=["canal"],
        )
        self.assertFalse(cfg_default.enable_motion_diagrams)
        self.assertAlmostEqual(cfg_default.motion_diagram_ratio, 0.25)

        beat = VisualBeat(
            beat_index=2,
            start_sec=4.0,
            end_sec=9.0,
            duration_sec=5.0,
            narration_text="Ships dropped 85 feet across three locks.",
            asset_filename="archival_lock.jpg",
            media_type="image",
            similarity_score=0.28,
        )
        beat.fallback_asset = beat.asset_filename
        beat.asset_type = "motion_diagram"
        beat.media_type = "motion_diagram"
        beat.diagram_spec = {"template": "metric_counter", "data": {"from": 0, "to": 85, "label": "FEET"}}

        plan = VisualPlan(episode_id="ep_compat", total_duration_sec=9.0, beats=[beat])
        reloaded = VisualPlan.model_validate_json(plan.model_dump_json())
        self.assertEqual(reloaded.beats[0].fallback_asset, "archival_lock.jpg")
        self.assertEqual(reloaded.beats[0].asset_type, "motion_diagram")

    def test_03_compose_beats_still_qc_reject_regen_then_fallback(self) -> None:
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            fb_img = tmp_dir / "fallback.jpg"
            Image.new("RGB", (640, 360), color=(30, 50, 80)).save(fb_img)
            out_mp4 = tmp_dir / "beat_002.mp4"

            task = _MOD_03.BeatRenderTask(
                beat_index=2,
                n_frames=30,
                width=640,
                height=360,
                media_path=tmp_dir / "motion_diagram",
                media_type="motion_diagram",
                camera_motion="zoom_in",
                clip_start_sec=0.0,
                badge_png=None,
                lower_third_png=None,
                title_card_png=None,
                stat_callout_png=None,
                stat_start_s=0.0,
                stat_dur_s=0.0,
                color_grade_preset="none",
                out_mp4=out_mp4,
                diagram_spec={
                    "template": "layered_svg",
                    "data": {"title": "TEST", "svgMarkup": VALID_SVG, "tracks": []},
                },
                canvas_format="landscape",
                fallback_media_path=fb_img,
                fallback_media_type="image",
                enable_vision_qc=True,
                topic_context="Panama Canal",
                narration_text="Water fills the lock chamber.",
            )

            regen_spec = {
                "template": "layered_svg",
                "data": {"title": "REGEN", "svgMarkup": VALID_SVG, "tracks": []},
            }
            with (
                patch.object(_MOD_03, "render_motion_still", return_value=True) as mock_still,
                patch.object(
                    _MOD_03,
                    "review_diagram_still_with_vision_qc",
                    side_effect=[
                        {"status": "fail", "reason": "Overlapping label"},
                        {"status": "fail", "reason": "Still clipped"},
                    ],
                ) as mock_qc,
                patch.object(_MOD_03, "generate_diagram_spec", return_value=regen_spec) as mock_regen,
                patch.object(_MOD_03, "render_motion_diagram") as mock_vid,
            ):
                idx, _ = _MOD_03._render_worker(task)

            self.assertEqual(idx, 2)
            self.assertEqual(mock_still.call_count, 2)
            self.assertEqual(mock_qc.call_count, 2)
            mock_regen.assert_called_once()
            mock_vid.assert_not_called()
            self.assertTrue(out_mp4.exists())
            dur, nb_frames, w, h = _MOD_03._probe_video_info(out_mp4)
            self.assertEqual((w, h, nb_frames), (640, 360, 30))


if __name__ == "__main__":
    unittest.main()
