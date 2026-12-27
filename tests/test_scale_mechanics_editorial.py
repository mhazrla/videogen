"""Unit tests for Scale & Mechanics Editorial Script Package integration."""

from __future__ import annotations

import importlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import studio.briefs as briefs_mod
import studio.config as cfg
from src.schemas import BriefConfig, EditorialScriptPackage, OutlineData

stage_00a = importlib.import_module("scripts.00a_generate_script")


def _sample_editorial_package_dict() -> dict:
    short_beats = [
        {
            "id": "B1",
            "narration": "Why can a 200-ton bridge swing sideways in 90 seconds?",
            "visual_type": "hero_clip",
            "visual_direction": "Close-up of massive iron gear teeth turning under water",
            "on_screen_keyword": "200 TONS",
        },
        {
            "id": "B2",
            "narration": "Most engineers assume giant motors muscle it open.",
            "visual_type": "stock_broll",
            "visual_direction": "Heavy steel rollers under bridge deck",
            "on_screen_keyword": "STEEL ROLLERS",
        },
        {
            "id": "B3",
            "narration": "Instead, trapped river water does the heavy lifting.",
            "visual_type": "cutaway_pan",
            "visual_direction": "Cutaway of pressurized water pipe feeding central pivot",
            "on_screen_keyword": "WATER PRESSURE",
        },
        {
            "id": "B4",
            "narration": "A ring of 64 cast-iron rollers carries the entire load.",
            "visual_type": "minimal_hud_stat",
            "visual_direction": "Dark slate overlay showing 64 rollers",
            "on_screen_keyword": "64 ROLLERS",
        },
        {
            "id": "B5",
            "narration": "Pressurized fluid pushes two pistons like a giant bicycle pump.",
            "visual_type": "cutaway_pan",
            "visual_direction": "Twin pistons sliding inside cast iron cylinders",
            "on_screen_keyword": "TWIN PISTONS",
        },
        {
            "id": "B6",
            "narration": "And the whole water-filled tank rotates cleanly without spilling a drop.",
            "visual_type": "hero_clip",
            "visual_direction": "Wide shot of swing aqueduct rotating smoothly",
            "on_screen_keyword": "ZERO SPILL",
        },
    ]
    short_words = sum(len(b["narration"].split()) for b in short_beats)

    return {
        "fact_sheet": {
            "topic": "How a 1,450-ton iron canal swings sideways",
            "core_paradox": "A water-filled bridge swings open without draining or spilling.",
            "verified_facts": [
                {"id": "F1", "claim": "Moving weight of the water-filled trough", "exact_value": "1,450 tons"},
                {"id": "F2", "claim": "Number of tapered steel rollers at the pivot", "exact_value": "64 rollers"},
                {"id": "F3", "claim": "Total length of the swinging steel aqueduct", "exact_value": "235 feet"},
                {"id": "F4", "claim": "Water depth held inside the steel trough", "exact_value": "6 feet"},
                {"id": "F5", "claim": "Time required to swing the span 90 degrees", "exact_value": "90 seconds"},
                {"id": "F6", "claim": "Width of the Manchester Ship Canal channel", "exact_value": "120 feet"},
                {"id": "F7", "claim": "Year the Barton Swing Aqueduct opened", "exact_value": "1894"},
                {"id": "F8", "claim": "Operating water pressure in the accumulator towers", "exact_value": "700 PSI"},
            ],
            "jargon_translations": [
                {
                    "banned_term": "hydraulic accumulator",
                    "plain_english_replacement": "pressurized water battery",
                    "everyday_analogy": "like a squeezed garden hose waiting behind a nozzle",
                },
                {
                    "banned_term": "cantilever",
                    "plain_english_replacement": "diving-board beam",
                    "everyday_analogy": "a plank bolted at the center and free at both ends",
                },
            ],
        },
        "packaging": {
            "long_title_options": [
                "Why This River Swings Sideways",
                "The 1,450-Ton Rotating Canal",
                "How Water Lifts a Steel Bridge",
            ],
            "thumbnail_concept": {
                "single_scene": "Aerial view of a water-filled iron bridge rotated mid-channel",
                "focal_contrast": "Bright amber water seal against dark steel",
                "overlay_text": "IT SWINGS",
            },
        },
        "long_form": {
            "selected_title": "Why This River Swings Sideways",
            "total_words": 920,
            "estimated_duration_sec": 370,
            "chapters": [
                {
                    "chapter": 1,
                    "title": "The Floating Traffic Jam",
                    "narrative_question": "How do you cross two rivers without stopping ships on either one?",
                },
                {
                    "chapter": 2,
                    "title": "The Water Battery Secret",
                    "narrative_question": "What happens if the pressurized water supply fails mid-swing?",
                },
            ],
            "segments": [
                {
                    "id": "S01",
                    "chapter": 0,
                    "beat_role": "hook",
                    "narration": "Picture a 1,450-ton steel trough packed with water swinging sideways in mid-air above busy ships.",
                    "facts_used": ["F1"],
                    "visual_type": "hero_clip",
                    "visual_direction": "Aerial shot of rotating iron canal trough",
                    "hud_text": "1,450 TONS",
                    "sfx_cue": "mechanical_hum",
                },
                {
                    "id": "S02",
                    "chapter": 0,
                    "beat_role": "payoff_tease",
                    "narration": "That is roughly the weight of 900 family cars spinning smoothly on a single central iron ring.",
                    "facts_used": ["F1", "F2"],
                    "visual_type": "minimal_hud_stat",
                    "visual_direction": "Clean typography showing 900 cars scale",
                    "hud_text": "900 CARS",
                    "sfx_cue": None,
                },
                {
                    "id": "S03",
                    "chapter": 0,
                    "beat_role": "twist",
                    "narration": "Yet it never drains a single gallon of canal water before turning sideways across the channel.",
                    "facts_used": [],
                    "visual_type": "stock_broll",
                    "visual_direction": "Watertight steel gates sealing canal ends",
                    "hud_text": None,
                    "sfx_cue": "heavy_metal_lock",
                },
                {
                    "id": "S04",
                    "chapter": 0,
                    "beat_role": "open_loop",
                    "narration": "To see how this massive bridge avoids snapping in half, watch what happens directly underneath the steel trough.",
                    "facts_used": [],
                    "visual_type": "cutaway_pan",
                    "visual_direction": "Pan down to central island roller ring",
                    "hud_text": None,
                    "sfx_cue": None,
                },
                *[
                    {
                        "id": f"S{i:02d}",
                        "chapter": 1 if i <= 14 else 2,
                        "beat_role": "finale" if i == 24 else ("mechanism" if i <= 14 else "escalation"),
                        "narration": " ".join(
                            [
                                f"Segment {i} investigates",
                                *[
                                    f"{chr(97 + ((i * 7 + k) % 26))}{chr(97 + ((i * 13 + k * 3) % 26))}{chr(97 + ((i * 17 + k * 5) % 26))}{k}"
                                    + ("." if (k + 1) % 12 == 0 else "")
                                    for k in range(38)
                                ],
                                f"outcome_{i}.",
                            ]
                        ),
                        "facts_used": [f"F{((i - 1) % 8) + 1}"],
                        "visual_type": "hero_clip" if i == 24 else ("cutaway_pan" if i in (5, 7, 9, 12, 15, 17, 20) else "stock_broll"),
                        "visual_direction": f"Engineering view {i} of pivot mechanism",
                        "hud_text": "64 ROLLERS" if i == 5 else None,
                        "sfx_cue": None,
                    }
                    for i in range(5, 25)
                ],
            ],
        },
        "companion_short": {
            "title": "Why This River Swings Sideways",
            "total_words": short_words,
            "beats": short_beats,
        },
    }


class TestScaleMechanicsEditorial(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.ep_dir = self.tmp_dir / "episodes"
        self.ep_dir.mkdir(parents=True, exist_ok=True)
        self.p1 = patch.object(cfg, "DATA_DIR", self.tmp_dir / "data")
        self.p2 = patch.object(cfg, "JOBS_PATH", self.tmp_dir / "data" / "jobs.json")
        self.p3 = patch.object(briefs_mod, "_episodes_dir", return_value=self.ep_dir)
        self.p1.start()
        self.p2.start()
        self.p3.start()

    def tearDown(self) -> None:
        self.p3.stop()
        self.p2.stop()
        self.p1.stop()
        self._tmp.cleanup()

    def test_brief_config_accepts_scale_mechanics_editorial_and_preserves_default(self) -> None:
        default_brief = BriefConfig(
            episode_id="ep_default",
            title="Default",
            topic="Historical documentary topic",
            era_context="1960s",
            search_era_keywords=["apollo"],
        )
        self.assertEqual(default_brief.narrative_style, "storytelling_4act")

        editorial_brief = BriefConfig(
            episode_id="ep_editorial",
            title="Editorial",
            topic="How a 1,450-ton iron canal swings sideways",
            era_context="1890s Manchester",
            search_era_keywords=["Barton Swing Aqueduct"],
            narrative_style="scale_mechanics_editorial",
        )
        self.assertEqual(editorial_brief.narrative_style, "scale_mechanics_editorial")

    def test_build_prompt_substitutes_topic_and_angle(self) -> None:
        brief = BriefConfig(
            episode_id="ep_prompt",
            title="Swinging River",
            topic="How a 1,450-ton iron canal swings sideways",
            hook_angle="Two rivers cross without draining a drop",
            era_context="1890s Manchester",
            search_era_keywords=["Barton Swing Aqueduct"],
            narrative_style="scale_mechanics_editorial",
        )
        prompt = stage_00a.build_scale_mechanics_editorial_prompt(brief)
        self.assertNotIn("{{TOPIC}}", prompt)
        self.assertNotIn("{{ANGLE}}", prompt)
        self.assertIn("How a 1,450-ton iron canal swings sideways", prompt)
        self.assertIn("Two rivers cross without draining a drop", prompt)

    def test_validate_editorial_package_flags_violations(self) -> None:
        clean_pkg = EditorialScriptPackage.model_validate(_sample_editorial_package_dict())
        self.assertEqual(stage_00a.validate_editorial_package(clean_pkg), [])

        bad_data = _sample_editorial_package_dict()
        bad_data["long_form"]["segments"][4]["narration"] += " Notice the hydraulic accumulator here."
        for idx in range(4):
            bad_data["long_form"]["segments"][idx]["visual_type"] = "hero_clip"
        bad_data["long_form"]["segments"][0]["narration"] = "In 1894, this massive bridge swung open."
        bad_data["companion_short"]["beats"][0]["narration"] = "Did you know this bridge swings?"
        bad_pkg = EditorialScriptPackage.model_validate(bad_data)

        warnings = stage_00a.validate_editorial_package(bad_pkg)
        joined = "\n".join(warnings)
        self.assertIn("hydraulic accumulator", joined)
        self.assertIn("hero_clip", joined)
        self.assertIn("year or century", joined)
        self.assertIn("banned phrase", joined)

    def test_run_00a_scale_mechanics_main_and_shorts(self) -> None:
        sample_json = json.dumps(_sample_editorial_package_dict())
        fake_llm = MagicMock()
        fake_llm.provider = "mock"
        fake_llm.generate.return_value = sample_json

        main_ep = self.ep_dir / "ep_sm_main"
        main_ep.mkdir(parents=True, exist_ok=True)
        (main_ep / "brief.json").write_text(
            BriefConfig(
                episode_id="ep_sm_main",
                title="Why This River Swings Sideways",
                topic="How a 1,450-ton iron canal swings sideways",
                era_context="1890s Manchester",
                search_era_keywords=["Barton Swing Aqueduct", "Manchester Ship Canal"],
                narrative_style="scale_mechanics_editorial",
                upload_target="youtube_main",
                canvas_format="landscape",
            ).model_dump_json(indent=2),
            encoding="utf-8",
        )

        with patch.object(stage_00a, "LLMClient", return_value=fake_llm):
            stage_00a.run(main_ep, force=True)

        self.assertTrue((main_ep / "editorial_script_package.json").exists())
        self.assertTrue((main_ep / "outline.json").exists())
        self.assertTrue((main_ep / "narasi.txt").exists())
        self.assertTrue((main_ep / "work" / "companion_short_script.json").exists())

        outline = OutlineData.model_validate_json((main_ep / "outline.json").read_text(encoding="utf-8"))
        self.assertEqual(len(outline.chapters), 2)
        self.assertGreaterEqual(len(outline.chapters[0].visual_keywords), 3)
        narasi = (main_ep / "narasi.txt").read_text(encoding="utf-8")
        self.assertIn("1,450-ton steel trough", narasi)
        self.assertIn("\n\n\n", narasi)

        # Now test Shorts mode conversion
        short_ep = self.ep_dir / "ep_sm_short"
        short_ep.mkdir(parents=True, exist_ok=True)
        (short_ep / "brief.json").write_text(
            BriefConfig(
                episode_id="ep_sm_short",
                title="Why This River Swings Sideways",
                topic="How a 1,450-ton iron canal swings sideways",
                era_context="1890s Manchester",
                search_era_keywords=["Barton Swing Aqueduct"],
                narrative_style="scale_mechanics_editorial",
                upload_target="youtube_shorts",
                canvas_format="portrait",
            ).model_dump_json(indent=2),
            encoding="utf-8",
        )

        with patch.object(stage_00a, "LLMClient", return_value=fake_llm):
            stage_00a.run(short_ep, force=True)

        short_outline = OutlineData.model_validate_json((short_ep / "outline.json").read_text(encoding="utf-8"))
        self.assertEqual(len(short_outline.chapters), 1)
        short_narasi = (short_ep / "narasi.txt").read_text(encoding="utf-8")
        self.assertIn("200-ton bridge swing sideways", short_narasi)
        self.assertFalse((short_ep / "work" / "companion_short_script.json").exists())

    def test_preset_and_generate_brief_persistence(self) -> None:
        preset = briefs_mod.get_preset("scale_mechanics_editorial")
        self.assertIsNotNone(preset)
        self.assertEqual(preset["narrative_style"], "scale_mechanics_editorial")

        fake_llm = MagicMock()
        fake_llm.generate.return_value = json.dumps(
            {
                "title": "Why This River Swings Sideways",
                "era_context": "1890s Victorian Canal Engineering",
                "search_era_keywords": ["Barton Swing Aqueduct", "Manchester Ship Canal"],
                "hook_angle": "A 1,450-ton water bridge rotates without spilling a drop.",
            }
        )
        res = briefs_mod.generate_brief(
            topic="How a 1,450-ton iron canal swings sideways",
            episode_id="ep_preset_sm",
            style_preset_id="scale_mechanics_editorial",
            create_episode=True,
            llm_client=fake_llm,
        )
        self.assertEqual(res["brief"]["narrative_style"], "scale_mechanics_editorial")
        saved = BriefConfig.model_validate_json(
            (self.ep_dir / "ep_preset_sm" / "brief.json").read_text(encoding="utf-8")
        )
        self.assertEqual(saved.narrative_style, "scale_mechanics_editorial")


if __name__ == "__main__":
    unittest.main()
