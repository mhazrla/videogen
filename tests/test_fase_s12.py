"""Unit tests for Fase S12 — 55% Technical Explainer Remotion Engine & Isolation."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.diagram_planner import (
    _validate_diagram_payload,
    select_diagram_beats,
)
from src.remotion_renderer import SUPPORTED_TEMPLATES, _stage_annotated_media
from src.schemas import BriefConfig
from studio.briefs import BUILTIN_PRESETS
from studio.profiles import ChannelProfile


class TestFaseS12(unittest.TestCase):
    def test_supported_templates_include_s12_components(self) -> None:
        self.assertIn("annotated_media", SUPPORTED_TEMPLATES)
        self.assertIn("split_compare", SUPPORTED_TEMPLATES)
        self.assertIn("physics_curve", SUPPORTED_TEMPLATES)

    def test_presets_and_schema_support_55_percent_ratio(self) -> None:
        brief = BriefConfig(
            episode_id="ep_s12_test",
            title="Escalator Engineering",
            topic="Mechanical engineering of escalators",
            target_duration_minutes=7.3,
            era_context="Modern industrial engineering",
            search_era_keywords=["escalator mechanism"],
            enable_motion_diagrams=True,
            motion_diagram_ratio=0.55,
        )
        self.assertAlmostEqual(brief.motion_diagram_ratio, 0.55)

        profile = ChannelProfile(id="p_s12", name="S12 Profile")
        self.assertAlmostEqual(profile.motion_diagram_ratio, 0.55)

        by_id = {p["id"]: p for p in BUILTIN_PRESETS}
        self.assertAlmostEqual(by_id["halal_mega_engineering"]["motion_diagram_ratio"], 0.55)
        self.assertAlmostEqual(by_id["shorts_mega_engineering"]["motion_diagram_ratio"], 0.45)

    def test_select_diagram_beats_55_percent_diversity_and_hook_skip(self) -> None:
        sample_texts = [
            "Every time you step onto an escalator, hidden rails flatten the stairs.",
            "The standard truss incline is 30 degrees with 4mm comb plate gaps.",
            "Chain-driven steps have 0% slip compared to friction rubber handrails running +2% faster.",
            "Emergency braking at 0.5 m/s must stop within a 0.20m to 1.00m window.",
            "Each step carries four steel rollers riding on dual tracks.",
            "As the step reaches the landing, the second track drops to flatten the tread.",
            "First the sensor triggers, then the brake caliper clamps, finally power cuts.",
            "Compared to a 100-foot elevator shaft, an escalator moves 6,000 people per hour.",
            "From 1892 to 1921, early wooden cleats evolved into interlocking metal combs.",
            "Skirt clearances are held under 4mm per side under EN 115-1.",
            "Deceleration cannot exceed 0.91 m/s^2 under ASME A17.1.",
            "A heavy gearbox drives the main sprocket at constant torque.",
        ]
        beats = [
            {"beat_index": i + 1, "duration_sec": 5.0, "narration_text": txt}
            for i, txt in enumerate(sample_texts)
        ]
        selected = select_diagram_beats(beats, target_ratio=0.55, upload_target="youtube_main")
        # Beat #1 must never be chosen as a plain diagram
        self.assertTrue(all(s["beat_index"] != 1 for s in selected))
        self.assertGreaterEqual(len(selected), 6)
        templates = {s["template"] for s in selected}
        self.assertIn("annotated_media", templates)
        self.assertGreaterEqual(len(templates), 3)

        # Anti-monotone check: no >2 consecutive identical templates, and any 2-streak has sequence_group_id
        for i in range(1, len(selected)):
            if selected[i]["template"] == selected[i - 1]["template"]:
                self.assertTrue(selected[i].get("sequence_group_id"))
                self.assertEqual(selected[i].get("highlight_step"), 2)

    def test_validate_s12_diagram_payloads(self) -> None:
        ann = _validate_diagram_payload(
            {
                "template": "annotated_media",
                "data": {
                    "title": "COMB PLATE",
                    "mediaSrc": "sample.jpg",
                    "callouts": [{"x": 0.4, "y": 0.5, "label": "4MM GAP"}],
                },
            },
            "annotated_media",
        )
        self.assertEqual(ann["template"], "annotated_media")

        sc = _validate_diagram_payload(
            {
                "template": "split_compare",
                "data": {
                    "title": "DRIVE COMPARISON",
                    "left": {"title": "STEP CHAIN", "badge": "0% SLIP", "keyMetric": "0.50 m/s", "bulletPoints": ["Metal chain"]},
                    "right": {"title": "HANDRAIL", "badge": "+2% MARGIN", "keyMetric": "0.51 m/s", "bulletPoints": ["Rubber friction"]},
                },
            },
            "split_compare",
        )
        self.assertEqual(sc["template"], "split_compare")

        pc = _validate_diagram_payload(
            {
                "template": "physics_curve",
                "data": {
                    "title": "BRAKE WINDOW",
                    "xLabel": "LOAD %",
                    "yLabel": "DIST (M)",
                    "series": [{"label": "Stop", "points": [{"x": 0, "y": 0.2}, {"x": 100, "y": 1.0}]}],
                },
            },
            "physics_curve",
        )
        self.assertEqual(pc["template"], "physics_curve")

    def test_stage_annotated_media_copies_to_public_staged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "s12_test_escalator.jpg"
            img.write_bytes(b"\xff\xd8\xff\xe0TESTJPEG")
            staged = _stage_annotated_media({"mediaSrc": str(img), "title": "HUD"})
            self.assertEqual(staged["mediaSrc"], "staged/s12_test_escalator.jpg")
            dest = Path("remotion/public/staged/s12_test_escalator.jpg")
            self.assertTrue(dest.exists())
            dest.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
