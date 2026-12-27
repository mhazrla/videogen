"""Tests for HUD accent bar positioning, stop-word clamping, speed stat_callout, TTS pronunciation, --script-override, and 2-phase blueprint workflow."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.cinematic_polish import extract_stat_callouts
from src.editorial_router import clamp_hud_text, render_minimal_hud_stat_png
from src.render_blueprint import build_render_blueprint, sync_blueprint_to_visual_plan
from src.schemas import BriefConfig, VisualBeat, VisualPlan
from src.tts_kokoro import apply_tts_pronunciation, load_tts_pronunciation


def _load_00a_module():
    spec = importlib.util.spec_from_file_location("mod_00a_bp", PROJECT_ROOT / "scripts" / "00a_generate_script.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestEditorialBlueprintAndFixes(unittest.TestCase):
    def test_minimal_hud_accent_bar_strictly_below_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for text in ("45 MPH", "FOUR INDEPENDENT MECHANICAL TRAPS"):
                out_png = Path(tmp) / f"hud_{len(text)}.png"
                render_minimal_hud_stat_png(
                    hud_text=text,
                    out_png=out_png,
                    width=1280,
                    height=720,
                )
                arr = np.array(Image.open(out_png).convert("RGB"))
                # Amber accent bar is _ACCENT_AMBER = (217, 119, 6)
                amber_mask = (arr[:, :, 0] > 200) & (arr[:, :, 1] > 105) & (arr[:, :, 1] < 135) & (arr[:, :, 2] < 20)
                white_mask = (arr[:, :, 0] > 210) & (arr[:, :, 1] > 210) & (arr[:, :, 2] > 210)
                self.assertTrue(amber_mask.any(), f"Amber bar not found for {text!r}")
                self.assertTrue(white_mask.any(), f"White text not found for {text!r}")
                amber_top = int(np.where(amber_mask)[0].min())
                text_bottom = int(np.where(white_mask)[0].max())
                self.assertGreaterEqual(
                    amber_top - text_bottom,
                    18,
                    f"Amber bar ({amber_top}) overlapped or too close to text bottom ({text_bottom}) for {text!r}",
                )

    def test_clamp_hud_text_rejects_dangling_stopwords(self) -> None:
        self.assertEqual(clamp_hud_text("ACTING JUST LIKE A", max_words=4), "")
        self.assertEqual(clamp_hud_text("80 FLOORS IN THE", max_words=4), "")
        self.assertEqual(clamp_hud_text("CABLES MADE OF", max_words=4), "")
        self.assertEqual(clamp_hud_text("45 MPH TOP SPEED", max_words=4), "45 MPH TOP SPEED")

    def test_stat_callout_parses_mph_as_speed_not_total_span(self) -> None:
        beats = [
            {
                "beat_index": 1,
                "start_sec": 0.0,
                "duration_sec": 4.5,
                "is_chapter_start": False,
                "narration_text": "Modern express elevators climb at 45 miles per hour without spilling a drop.",
            }
        ]
        callouts = extract_stat_callouts(beats, max_callouts=6)
        self.assertIn(1, callouts)
        self.assertEqual(callouts[1]["value"], "45 MPH")
        self.assertEqual(callouts[1]["label"], "SPEED")

    def test_tts_pronunciation_replaces_elisha_otis_only_for_tts(self) -> None:
        mapping = load_tts_pronunciation()
        self.assertIn("Elisha Otis", mapping)
        spoken = apply_tts_pronunciation("In 1853, Elisha Otis cut the rope.", mapping)
        self.assertEqual(spoken, "In 1853, Ee-lye-shuh Otis cut the rope.")

    def test_script_override_bypasses_llm_and_writes_outputs(self) -> None:
        from tests.test_scale_mechanics_editorial import _sample_editorial_package_dict

        mod_00a = _load_00a_module()
        with tempfile.TemporaryDirectory() as tmp:
            ep_dir = Path(tmp) / "ep_override"
            ep_dir.mkdir(parents=True)
            brief = BriefConfig(
                episode_id="ep_override",
                title="Skyscraper Elevators",
                topic="How skyscraper elevators stay safe",
                era_context="1853-present",
                search_era_keywords=["skyscraper elevator"],
                narrative_style="scale_mechanics_editorial",
                upload_target="youtube_main",
                canvas_format="landscape",
            )
            (ep_dir / "brief.json").write_text(brief.model_dump_json(indent=2), encoding="utf-8")

            override_pkg = _sample_editorial_package_dict()
            expected_long_words = sum(len(s["narration"].split()) for s in override_pkg["long_form"]["segments"])
            expected_short_words = sum(len(b["narration"].split()) for b in override_pkg["companion_short"]["beats"])
            override_pkg["long_form"]["total_words"] = 12345
            override_pkg["companion_short"]["total_words"] = 12345
            override_path = Path(tmp) / "curated.json"
            override_path.write_text(json.dumps(override_pkg, indent=2), encoding="utf-8")

            with patch.object(mod_00a, "LLMClient", side_effect=AssertionError("LLM must not be called")):
                mod_00a.run(ep_dir, force=True, script_override=override_path)

            saved_pkg = json.loads((ep_dir / "editorial_script_package.json").read_text(encoding="utf-8"))
            self.assertEqual(saved_pkg["long_form"]["total_words"], expected_long_words)
            self.assertEqual(saved_pkg["companion_short"]["total_words"], expected_short_words)
            self.assertTrue((ep_dir / "outline.json").exists())
            self.assertTrue((ep_dir / "narasi.txt").exists())
            self.assertTrue((ep_dir / "work" / "companion_short_script.json").exists())

    def test_plan_only_and_render_from_blueprint(self) -> None:
        from studio.pipeline_bridge import run_pipeline_stages

        with tempfile.TemporaryDirectory() as tmp:
            ep_dir = Path(tmp) / "ep_bp_test"
            (ep_dir / "work" / "media").mkdir(parents=True)
            (ep_dir / "assets" / "hero").mkdir(parents=True)
            (ep_dir / "assets" / "sfx").mkdir(parents=True)

            brief = BriefConfig(
                episode_id="ep_bp_test",
                title="Blueprint Test",
                topic="Elevator safety brakes",
                era_context="1853-present",
                search_era_keywords=["elevator brake"],
                narrative_style="scale_mechanics_editorial",
                export_capcut_draft=False,
            )
            (ep_dir / "brief.json").write_text(brief.model_dump_json(indent=2), encoding="utf-8")
            (ep_dir / "work" / "media" / "stock1.mp4").write_bytes(b"fake_mp4")
            (ep_dir / "work" / "media" / "backup1.jpg").write_bytes(b"fake_jpg")

            plan = VisualPlan(
                episode_id="ep_bp_test",
                total_duration_sec=8.0,
                beats=[
                    VisualBeat(
                        beat_index=1,
                        chapter_number=1,
                        start_sec=0.0,
                        end_sec=4.0,
                        duration_sec=4.0,
                        narration_text="Cable snaps in the shaft.",
                        asset_filename="EDITORIAL_PLACEHOLDER:S01",
                        similarity_score=0.9,
                        media_type="video",
                        asset_type="video",
                        segment_id="S01",
                        visual_type="hero_clip",
                        visual_direction="Shaft drop",
                        hud_text="80 FLOORS",
                        sfx_cue="cable_snap",
                        candidate_backups=["backup1.jpg"],
                    ),
                    VisualBeat(
                        beat_index=2,
                        chapter_number=1,
                        start_sec=4.0,
                        end_sec=8.0,
                        duration_sec=4.0,
                        narration_text="Steel jaws clamp onto the rail.",
                        asset_filename="stock1.mp4",
                        similarity_score=0.9,
                        media_type="video",
                        asset_type="video",
                        segment_id="S02",
                        visual_type="stock_broll",
                        visual_direction="Steel rail",
                        hud_text="STEEL JAWS",
                        sfx_cue="heavy_metal_lock",
                        candidate_backups=["backup1.jpg"],
                    ),
                ],
            )
            (ep_dir / "visual_plan.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")

            called_stages: list[str] = []

            class _DummyProc:
                def __init__(self, stage_name: str) -> None:
                    self.stdout = iter([f"mock {stage_name}\n"])

                def wait(self) -> int:
                    return 0

            def _fake_popen(cmd, **kwargs):
                script_name = Path(cmd[1]).name
                called_stages.append(script_name)
                return _DummyProc(script_name)

            # Phase 1: --plan-only stops at 02b and creates work/render_blueprint.json
            with patch("studio.pipeline_bridge.subprocess.Popen", side_effect=_fake_popen):
                res_plan = run_pipeline_stages(episode_dir=ep_dir, plan_only=True)

            self.assertNotIn("03_compose_beats.py", called_stages)
            self.assertNotIn("04_assemble_video.py", called_stages)
            self.assertEqual(res_plan["stopped_after"], "02b")
            bp_path = ep_dir / "work" / "render_blueprint.json"
            self.assertTrue(bp_path.exists())
            self.assertFalse((ep_dir / "final_output.mp4").exists())

            # Simulate user edits: place S01.mp4, remove beat 2 hud_text, change sfx_cue, swap beat 2 to backup1.jpg
            (ep_dir / "assets" / "hero" / "S01.mp4").write_bytes(b"real_hero_mp4")
            bp_data = json.loads(bp_path.read_text(encoding="utf-8"))
            bp_data["beats"][1]["hud_text"] = None
            bp_data["beats"][1]["sfx_cue"] = "ratchet_click"
            bp_data["beats"][1]["fallback_stock_filename"] = "backup1.jpg"
            bp_path.write_text(json.dumps(bp_data, indent=2), encoding="utf-8")

            # Phase 2: --render-from-blueprint syncs edits and runs only 02b -> 04
            called_stages.clear()
            with patch("studio.pipeline_bridge.subprocess.Popen", side_effect=_fake_popen):
                res_render = run_pipeline_stages(episode_dir=ep_dir, render_from_blueprint=True)

            self.assertEqual(
                called_stages,
                ["02b_validate_plan.py", "03_compose_beats.py", "04_assemble_video.py"],
            )
            self.assertEqual(res_render["stopped_after"], "04")

            updated_plan = VisualPlan.model_validate_json((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))
            self.assertEqual(updated_plan.beats[0].asset_filename, "S01.mp4")
            self.assertIsNotNone(updated_plan.beats[0].editorial_asset_path)
            self.assertIsNone(updated_plan.beats[1].hud_text)
            self.assertEqual(updated_plan.beats[1].sfx_cue, "ratchet_click")
            self.assertEqual(updated_plan.beats[1].asset_filename, "backup1.jpg")
            self.assertEqual(updated_plan.beats[1].media_type, "image")

    def test_fetch_sfx_preserves_manual_blueprint_edits(self) -> None:
        from types import SimpleNamespace
        import cli as cli_mod

        with tempfile.TemporaryDirectory() as tmp:
            ep_dir = Path(tmp) / "ep_sfx_keep"
            (ep_dir / "work").mkdir(parents=True)
            (ep_dir / "assets" / "sfx").mkdir(parents=True)
            bp = {
                "episode_id": "ep_sfx_keep",
                "summary": {"total_beats": 1, "ready_beats": 1, "missing_manual_beats": 0, "missing_sfx_count": 1},
                "manual_assets_checklist": {
                    "hero_clips": [],
                    "cutaway_assets": [],
                    "sfx_files": [{"sfx_cue": "cable_snap", "expected_path": "assets/sfx/cable_snap.wav", "timestamps": [0.0], "exists": False}],
                },
                "beats": [
                    {
                        "beat_index": 1,
                        "visual_type": "stock_broll",
                        "camera_motion": "pan_left",
                        "hud_text": None,
                    }
                ],
            }
            bp_path = ep_dir / "work" / "render_blueprint.json"
            bp_path.write_text(json.dumps(bp, indent=2), encoding="utf-8")
            (ep_dir / "assets" / "sfx" / "cable_snap.wav").write_bytes(b"RIFF_SFX")

            with patch("src.sfx_fetcher.fetch_sfx_for_episode", return_value={"downloaded": [], "cached": ["cable_snap"], "failed": [], "credits_path": "c.json"}):
                cli_mod.cmd_fetch_sfx(SimpleNamespace(episode_id=str(ep_dir)))

            after = json.loads(bp_path.read_text(encoding="utf-8"))
            self.assertEqual(after["beats"][0]["visual_type"], "stock_broll")
            self.assertEqual(after["beats"][0]["camera_motion"], "pan_left")
            self.assertIsNone(after["beats"][0]["hud_text"])
            self.assertTrue(after["manual_assets_checklist"]["sfx_files"][0]["exists"])
            self.assertEqual(after["summary"]["missing_sfx_count"], 0)


if __name__ == "__main__":
    unittest.main()
