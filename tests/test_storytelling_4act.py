"""Unit tests for 4-Act US Storytelling long-form format & non-regression."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.diagram_planner import select_diagram_beats
from src.schemas import BriefConfig, ChapterOutline, OutlineData, VisualBeat, VisualPlan
from studio.profiles import ChannelProfile


def _load_script_module(rel_path: str, name: str):
    spec = importlib.util.spec_from_file_location(name, PROJECT_ROOT / rel_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gen_script = _load_script_module("scripts/00a_generate_script.py", "script_00a")
validate_plan = _load_script_module("scripts/02b_validate_plan.py", "script_02b")


class TestStorytelling4Act(unittest.TestCase):
    def test_profile_and_brief_defaults_for_us_longform(self) -> None:
        prof = ChannelProfile(id="us_doc", name="US Engineering")
        self.assertEqual(prof.narrative_style, "storytelling_4act")
        self.assertEqual(prof.target_audience, "US")
        self.assertEqual(prof.unit_system, "imperial_first")
        self.assertEqual(prof.target_duration_sec, 840)
        self.assertEqual(prof.tts_voice, "blend:am_michael:0.70,am_fenrir:0.30")
        self.assertAlmostEqual(prof.tts_speed, 0.96, places=2)

        brief = BriefConfig(
            episode_id="ep_hoover_14m",
            title="How Hoover Dam Survived Its Greatest Design Flaw",
            topic="Concrete thermal curing and arch-gravity dam engineering at Hoover Dam",
            era_context="1930s Boulder Canyon US Bureau of Reclamation",
            search_era_keywords=["hoover dam construction 1934", "boulder dam spillway"],
        )
        self.assertEqual(brief.canvas_format, "landscape")
        self.assertEqual(brief.narrative_style, "storytelling_4act")
        self.assertEqual(brief.target_audience, "US")
        self.assertEqual(brief.unit_system, "imperial_first")
        self.assertEqual(brief.target_duration_sec, 840)
        self.assertAlmostEqual(brief.target_duration_minutes, 14.0, places=2)
        self.assertEqual(brief.tts_voice, "blend:am_michael:0.70,am_fenrir:0.30")
        self.assertAlmostEqual(brief.tts_speed, 0.96, places=2)

    def test_00a_prompt_builder_4act_imperial_and_shorts_isolation(self) -> None:
        landscape_brief = BriefConfig(
            episode_id="ep_bridge",
            title="Why This Bridge Twisted Apart",
            topic="Aerodynamic flutter and suspension bridge deck stiffness",
            era_context="1940s Pacific Northwest engineering",
            search_era_keywords=["suspension bridge wind", "steel truss deck"],
        )
        prompt, total_words, num_chapters = gen_script.build_outline_prompt(landscape_brief)
        self.assertGreaterEqual(total_words, 1900)
        self.assertLessEqual(total_words, 2250)
        self.assertIn(num_chapters, (4, 5))
        self.assertIn("4-ACT STORYTELLING STRUCTURE", prompt)
        self.assertIn("IMPERIAL FIRST", prompt)
        self.assertIn("Open Loop", prompt)
        self.assertIn("Empire State Building", prompt)

        sys_prompt = gen_script.build_narration_system_prompt(landscape_brief)
        self.assertIn("Welcome back", sys_prompt)
        self.assertIn("In this video we will explore", sys_prompt)
        self.assertIn("Have you ever wondered", sys_prompt)
        self.assertIn("IMPERIAL FIRST", sys_prompt)

        ch1 = ChapterOutline(
            chapter_number=1,
            title="The Collapse",
            summary="Deck oscillation hits 42 mph.",
            target_words=300,
            visual_keywords=["bridge deck 1940", "steel cable", "wind tunnel"],
        )
        ch1_prompt = gen_script.build_chapter_narration_prompt(landscape_brief, ch1, "None", 5)
        self.assertIn("ACT 1", ch1_prompt)
        self.assertIn("OPEN LOOP", ch1_prompt)

        # Companion Shorts MUST stay compact (40-55s, 1 chapter)
        shorts_brief = BriefConfig(
            episode_id="ep_bridge_short",
            title="The 42 MPH Bridge Paradox",
            topic="Why a mild 42 mph wind tore apart a 2,800-foot bridge",
            era_context="1940s US engineering",
            search_era_keywords=["suspension bridge"],
            canvas_format="portrait",
            upload_target="youtube_shorts",
            target_duration_minutes=0.85,
            companion_of="ep_bridge",
        )
        self.assertFalse(gen_script.is_storytelling_4act(shorts_brief))
        s_prompt, s_words, s_chapters = gen_script.build_outline_prompt(shorts_brief)
        self.assertEqual(s_chapters, 1)
        self.assertLessEqual(s_words, 125)
        self.assertGreaterEqual(s_words, 95)
        self.assertIn("YOUTUBE SHORTS MODE", s_prompt)

    def test_00a_auto_expansion_pass_for_short_longform_draft(self) -> None:
        brief = BriefConfig(
            episode_id="ep_expand_test",
            title="Inside the Panama Canal Locks",
            topic="Gravity-fed lock chambers and miter gate hydraulics",
            era_context="1914 Panama Canal engineering",
            search_era_keywords=["panama canal locks", "miter gate"],
            target_duration_sec=840,
        )
        outline = OutlineData(
            episode_id=brief.episode_id,
            title=brief.title,
            total_target_words=2000,
            chapters=[
                ChapterOutline(
                    chapter_number=i,
                    title=f"Act {i}",
                    summary=f"Engineering phase {i} summary.",
                    target_words=400,
                    visual_keywords=["canal lock", "steel gate", "water chamber"],
                )
                for i in range(1, 6)
            ],
        )
        short_chunk = " ".join(["word"] * 200)  # 5 * 200 = 1000 words (< 1750)
        expanded_chunk = " ".join(["expanded"] * 420)  # 5 * 420 = 2100 words
        mock_llm = MagicMock()
        mock_llm.generate.side_effect = [short_chunk] * 5 + [expanded_chunk] * 5

        result = gen_script.generate_chapters_narration(mock_llm, brief, outline)
        self.assertEqual(mock_llm.generate.call_count, 10)
        self.assertGreaterEqual(len(result.split()), 1900)

    def test_02_and_02b_handle_115_beats_without_hard_cap(self) -> None:
        n_beats = 115
        raw_beats = [
            {
                "beat_index": i,
                "start_sec": (i - 1) * 6.0,
                "end_sec": i * 6.0,
                "duration_sec": 6.0,
                "narration_text": f"Step {i} pushes 4,500 PSI across 120 feet of steel versus 2,200 PSI.",
            }
            for i in range(1, n_beats + 1)
        ]
        selected = select_diagram_beats(raw_beats, target_ratio=0.55, upload_target="youtube_main")
        self.assertGreaterEqual(len(selected), 58)
        self.assertLessEqual(len(selected), 68)
        sel_map = {int(s["beat_index"]): s for s in selected}
        self.assertNotIn(1, sel_map)

        with tempfile.TemporaryDirectory() as tmp:
            ep_dir = Path(tmp) / "episodes" / "ep_14m_scale"
            media_dir = ep_dir / "work" / "media"
            media_dir.mkdir(parents=True, exist_ok=True)
            brief = BriefConfig(
                episode_id="ep_14m_scale",
                title="Hoover Dam Engineering",
                topic="Hoover Dam concrete cooling pipes and arch-gravity mechanics",
                era_context="1930s Hoover Dam",
                search_era_keywords=["hoover dam"],
                enable_motion_diagrams=True,
                motion_diagram_ratio=0.55,
                strict_unique_scenes=True,
            )
            (ep_dir / "brief.json").write_text(brief.model_dump_json(indent=2), encoding="utf-8")

            beats: list[VisualBeat] = []
            approved_assets: list[str] = []
            asset_counter = 1
            for rb in raw_beats:
                b_idx = rb["beat_index"]
                sel = sel_map.get(b_idx)
                if sel is not None:
                    tpl = sel["template"]
                    if tpl == "physics_curve":
                        tpl = "metric_counter"  # avoid duplicate physics_curve title in synthetic loop
                    if tpl == "annotated_media":
                        fname = f"hoover_asset_{asset_counter:03d}.jpg"
                        asset_counter += 1
                        (media_dir / fname).write_bytes(b"img")
                        approved_assets.append(fname)
                        spec = {"template": "annotated_media", "data": {"mediaSrc": fname, "label": "Hoover Dam"}}
                    else:
                        fname = "motion_diagram"
                        spec = {"template": tpl, "data": {"title": f"Step {b_idx}", "value": "4,500 PSI"}}
                    beats.append(
                        VisualBeat(
                            beat_index=b_idx,
                            start_sec=rb["start_sec"],
                            end_sec=rb["end_sec"],
                            duration_sec=rb["duration_sec"],
                            narration_text=rb["narration_text"],
                            asset_filename=fname,
                            media_type="motion_diagram",
                            asset_type="motion_diagram",
                            diagram_spec=spec,
                            similarity_score=0.9,
                        )
                    )
                else:
                    fname = f"hoover_asset_{asset_counter:03d}.jpg"
                    asset_counter += 1
                    (media_dir / fname).write_bytes(b"img")
                    approved_assets.append(fname)
                    beats.append(
                        VisualBeat(
                            beat_index=b_idx,
                            start_sec=rb["start_sec"],
                            end_sec=rb["end_sec"],
                            duration_sec=rb["duration_sec"],
                            narration_text=rb["narration_text"],
                            asset_filename=fname,
                            media_type="image",
                            similarity_score=0.85,
                        )
                    )

            (ep_dir / "work" / "approved_assets.json").write_text(
                json.dumps({"assets": approved_assets}), encoding="utf-8"
            )
            plan = VisualPlan(
                episode_id=brief.episode_id,
                total_duration_sec=n_beats * 6.0,
                beats=beats,
            )
            (ep_dir / "visual_plan.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")

            report = validate_plan.validate_episode_plan(ep_dir)
            self.assertTrue(report["passed"], f"02b failed: {report['errors']}")
            self.assertEqual(report["metrics"]["total_beats"], 115)
            for qk, qv in report["metrics"]["quartile_remotion_ratios"].items():
                self.assertGreaterEqual(qv, 0.35, f"{qk} below 0.35: {qv}")


if __name__ == "__main__":
    unittest.main()
