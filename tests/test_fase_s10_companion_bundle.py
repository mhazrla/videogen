"""Unit & integration tests for Patch S10.3 (Auto-Bundle Landscape + Companion Shorts)."""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import cli
import server
import studio.briefs as briefs_mod
from src.companion_planner import create_companion_short_folders, plan_companion_shorts
from src.schemas import BriefConfig
from studio.pipeline_bridge import find_companion_episodes, run_pipeline_stages


def _sample_main_brief(ep_id: str = "ep02_barton_swing_aqueduct") -> BriefConfig:
    return BriefConfig(
        episode_id=ep_id,
        title="Barton Swing Aqueduct: The Rotating Canal",
        topic="How Victorian engineers rotated a 1,450-ton water-filled aqueduct over the Manchester Ship Canal.",
        target_duration_minutes=12.0,
        language="en",
        voice="en-US-AndrewNeural",
        era_context="Victorian Manchester 1894 industrial engineering",
        search_era_keywords=["Barton Swing Aqueduct", "Manchester Ship Canal 1894", "Victorian hydraulic swing bridge"],
        upload_target="youtube_main",
        canvas_format="landscape",
        tts_provider="edge_tts",
        visual_guardrail_mode="objects_only",
        guardrail_sensitivity="strict",
        audio_mode="ambient_sfx",
        color_grade_preset="engineering_slate",
        sources_enabled=["wikimedia", "wikimedia_video", "nasa", "pixabay"],
        enable_fact_grounding=True,
        enable_vision_qc=True,
        enable_motion_diagrams=True,
    )


class TestCompanionBundleS103(unittest.TestCase):
    def test_legacy_brief_backward_compatible(self) -> None:
        raw = {
            "episode_id": "ep00_legacy",
            "title": "Legacy Episode",
            "topic": "Legacy documentary topic for backward compatibility.",
            "target_duration_minutes": 2.0,
            "era_context": "1960s space race",
            "search_era_keywords": ["Apollo 11"],
        }
        cfg = BriefConfig.model_validate(raw)
        self.assertEqual(cfg.auto_companion_shorts, 0)

    def test_plan_companion_shorts_with_mock_llm_and_script_excerpt(self) -> None:
        main_brief = _sample_main_brief()
        mock_llm = MagicMock()
        mock_llm.generate.return_value = json.dumps(
            {
                "shorts": [
                    {
                        "slug": "floating_bridge_paradox",
                        "title": "The Bridge That Carries Ships Over Ships",
                        "topic": "Why the 1,450-ton Barton Swing Aqueduct rotates while still full of canal water.",
                        "hook_angle": "This bridge weighs 1,450 tons and stays full of water while swinging.",
                        "search_era_keywords": ["Barton Swing Aqueduct", "Victorian canal lock"],
                    },
                    {
                        "slug": "rubber_seal_secret",
                        "title": "The Rubber Seal That Holds Back a Canal",
                        "topic": "How tapered rubber-faced gates prevented 800 tons of water from spilling mid-swing.",
                        "hook_angle": "One gap in these gates would flood the ship canal below.",
                        "search_era_keywords": ["canal gate mechanism", "Victorian hydraulics"],
                    },
                ]
            }
        )

        shorts = plan_companion_shorts(
            main_brief=main_brief,
            count=2,
            main_script_text="The trough holds 800 tons of water and pivots on 64 tapered rollers.",
            llm_client=mock_llm,
        )
        self.assertEqual(len(shorts), 2)
        self.assertIn("800 tons of water", mock_llm.generate.call_args.kwargs["prompt"])

        s1, s2 = shorts[0], shorts[1]
        self.assertEqual(s1.episode_id, "ep02_short01_floating_bridge_paradox")
        self.assertEqual(s2.episode_id, "ep02_short02_rubber_seal_secret")
        for s in shorts:
            self.assertEqual(s.upload_target, "youtube_shorts")
            self.assertEqual(s.canvas_format, "portrait")
            self.assertEqual(s.target_duration_minutes, 0.75)
            self.assertTrue(s.burn_subtitles)
            self.assertFalse(s.include_end_credits)
            self.assertEqual(s.portrait_framing, "smart_crop_pan")
            self.assertEqual(s.companion_of, main_brief.episode_id)
            self.assertFalse(s.enable_motion_diagrams)
            # Inherited settings
            self.assertEqual(s.language, main_brief.language)
            self.assertEqual(s.tts_provider, main_brief.tts_provider)
            self.assertEqual(s.voice, main_brief.voice)
            self.assertEqual(s.visual_guardrail_mode, main_brief.visual_guardrail_mode)
            self.assertEqual(s.guardrail_sensitivity, main_brief.guardrail_sensitivity)
            self.assertEqual(s.audio_mode, main_brief.audio_mode)
            self.assertEqual(s.color_grade_preset, main_brief.color_grade_preset)
            self.assertEqual(s.sources_enabled, main_brief.sources_enabled)
            self.assertEqual(s.era_context, main_brief.era_context)
            self.assertTrue(s.enable_fact_grounding)
            self.assertTrue(s.enable_vision_qc)

    def test_plan_companion_shorts_deterministic_fallback(self) -> None:
        main_brief = _sample_main_brief()
        failing_llm = MagicMock()
        failing_llm.generate.side_effect = RuntimeError("Offline test mode")
        shorts = plan_companion_shorts(main_brief=main_brief, count=2, llm_client=failing_llm)
        self.assertEqual(len(shorts), 2)
        self.assertEqual(shorts[0].episode_id, "ep02_short01_core_paradox")
        self.assertEqual(shorts[1].episode_id, "ep02_short02_hidden_detail")
        self.assertEqual(shorts[0].companion_of, main_brief.episode_id)

    def test_create_companion_short_folders_no_overwrite_and_auto_trigger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            episodes_root = Path(tmp) / "episodes"
            main_dir = episodes_root / "ep02_barton_swing_aqueduct"
            main_dir.mkdir(parents=True)
            main_brief = _sample_main_brief()
            (main_dir / "brief.json").write_text(main_brief.model_dump_json(indent=2), encoding="utf-8")

            # Pre-existing companion Short folder that must NOT be overwritten
            existing_short = episodes_root / "ep02_short01_core_paradox"
            existing_short.mkdir(parents=True)
            sentinel = '{"keep": "existing"}'
            (existing_short / "brief.json").write_text(sentinel, encoding="utf-8")

            failing_llm = MagicMock()
            failing_llm.generate.side_effect = RuntimeError("Offline")

            created = create_companion_short_folders(main_dir, count=2, llm_client=failing_llm)
            self.assertEqual([p.name for p in created], ["ep02_short02_hidden_detail"])
            self.assertEqual((existing_short / "brief.json").read_text(encoding="utf-8"), sentinel)
            self.assertTrue((episodes_root / "ep02_short02_hidden_detail" / "brief.json").exists())

            # Test auto_companion_shorts=1 via generate_brief
            mock_llm = MagicMock()
            mock_llm.generate.return_value = json.dumps(
                {
                    "shorts": [
                        {
                            "slug": "auto_hook",
                            "title": "Auto Hook Short",
                            "topic": "Short auto-generated companion topic.",
                            "hook_angle": "Watch this mechanism spin.",
                            "search_era_keywords": ["aqueduct"],
                        }
                    ]
                }
            )
            with patch.object(briefs_mod, "_episodes_dir", return_value=episodes_root), patch.object(
                briefs_mod, "_append_brief_history"
            ):
                res = briefs_mod.generate_brief(
                    topic="How the 1894 Manchester hydraulic aqueduct swings full of water.",
                    episode_id="ep03_manchester_canal",
                    title="Manchester Hydraulic Aqueduct",
                    era_context="1894 Victorian engineering",
                    search_era_keywords=["Manchester canal 1894"],
                    upload_target="youtube_main",
                    auto_companion_shorts=1,
                    create_episode=True,
                    llm_client=mock_llm,
                )
            self.assertEqual(res["brief"]["auto_companion_shorts"], 1)
            self.assertEqual(len(res["companion_episode_dirs"]), 1)
            self.assertTrue(Path(res["companion_episode_dirs"][0], "brief.json").exists())

    def test_include_companions_runs_main_then_companions_sequentially(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            episodes_root = Path(tmp) / "episodes"
            main_dir = episodes_root / "ep02_barton_swing_aqueduct"
            c1_dir = episodes_root / "ep02_short01_alpha"
            c2_dir = episodes_root / "ep02_short02_beta"
            unrelated_dir = episodes_root / "ep99_other"

            main_brief = _sample_main_brief()
            c1_brief = plan_companion_shorts(main_brief, count=1, llm_client=MagicMock(generate=MagicMock(side_effect=RuntimeError("offline"))))[0]
            c1_brief.episode_id = "ep02_short01_alpha"
            c2_brief = c1_brief.model_copy(update={"episode_id": "ep02_short02_beta"})
            other_brief = _sample_main_brief("ep99_other")

            for d, b in [(main_dir, main_brief), (c1_dir, c1_brief), (c2_dir, c2_brief), (unrelated_dir, other_brief)]:
                d.mkdir(parents=True)
                (d / "brief.json").write_text(b.model_dump_json(indent=2), encoding="utf-8")

            found = find_companion_episodes(main_dir)
            self.assertEqual([p.name for p in found], ["ep02_short01_alpha", "ep02_short02_beta"])

            executed: list[tuple[str, str]] = []

            def _fake_popen(cmd, **kwargs):
                script_name = Path(cmd[1]).name
                ep_name = Path(cmd[3]).name
                executed.append((ep_name, script_name))
                proc = MagicMock()
                proc.stdout = iter(["ok\n"])
                proc.wait.return_value = 0
                return proc

            with patch("studio.pipeline_bridge.subprocess.Popen", side_effect=_fake_popen):
                res = run_pipeline_stages(
                    episode_dir=main_dir,
                    start_from="00a",
                    stop_after="00b",
                    include_companions=True,
                )

            self.assertEqual(
                executed,
                [
                    ("ep02_barton_swing_aqueduct", "00a_generate_script.py"),
                    ("ep02_barton_swing_aqueduct", "00b_generate_vo.py"),
                    ("ep02_short01_alpha", "00a_generate_script.py"),
                    ("ep02_short01_alpha", "00b_generate_vo.py"),
                    ("ep02_short02_beta", "00a_generate_script.py"),
                    ("ep02_short02_beta", "00b_generate_vo.py"),
                ],
            )
            self.assertEqual(len(res["companions"]), 2)

            # Verify CLI parser supports --auto-shorts, spawn-shorts, and --include-companions
            parser = cli.build_parser()
            a_brief = parser.parse_args(["brief", "--topic", "Test topic", "--auto-shorts", "2"])
            self.assertEqual(a_brief.auto_shorts, 2)
            a_spawn = parser.parse_args(["spawn-shorts", "--episode", "episodes/ep02", "--count", "2"])
            self.assertEqual(a_spawn.count, 2)
            a_run = parser.parse_args(["run", "--episode", "episodes/ep02", "--include-companions"])
            self.assertTrue(a_run.include_companions)

    def test_flask_spawn_shorts_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ep_dir = root / "episodes" / "ep02_barton_swing_aqueduct"
            ep_dir.mkdir(parents=True)
            (ep_dir / "brief.json").write_text(_sample_main_brief().model_dump_json(indent=2), encoding="utf-8")

            app = server.create_app()
            client = app.test_client()

            with patch.object(server, "STUDIO_ROOT", root), patch(
                "src.companion_planner.LLMClient.generate", side_effect=RuntimeError("offline")
            ):
                resp = client.post(
                    "/api/briefs/episodes/ep02_barton_swing_aqueduct/spawn-shorts",
                    json={"count": 1},
                )
                self.assertEqual(resp.status_code, 202)
                job_id = resp.get_json()["job"]["id"]
                for _ in range(30):
                    j = client.get(f"/api/jobs/{job_id}").get_json()["job"]
                    if j["status"] in ("completed", "failed"):
                        break
                    time.sleep(0.05)
                self.assertEqual(j["status"], "completed")
                self.assertTrue(
                    (root / "episodes" / "ep02_short01_core_paradox" / "brief.json").exists()
                )

    def test_flask_brief_generate_persists_motion_diagrams_and_auto_shorts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            episodes_root = Path(tmp) / "episodes"
            episodes_root.mkdir(parents=True)

            app = server.create_app()
            client = app.test_client()

            payload = {
                "episode_id": "ep04_persistence_check",
                "title": "Persistence Check Episode",
                "topic": "Victorian hydraulic engineering persistence check.",
                "lang": "en",
                "upload_target": "youtube_main",
                "canvas_format": "landscape",
                "target_duration_minutes": 10.0,
                "voice": "en-US-AndrewNeural",
                "era_context": "Victorian 1894 industrial Britain",
                "search_era_keywords": ["Victorian hydraulic bridge"],
                "color_grade": "engineering_slate",
                "enable_motion_diagrams": True,
                "motion_diagram_ratio": 0.35,
                "auto_companion_shorts": 1,
                "create_episode": True,
            }

            with patch.object(briefs_mod, "_episodes_dir", return_value=episodes_root), patch.object(
                briefs_mod, "_append_brief_history"
            ), patch(
                "src.companion_planner.LLMClient.generate", side_effect=RuntimeError("offline")
            ):
                resp = client.post("/api/briefs/generate", json=payload)
                self.assertEqual(resp.status_code, 202)
                job_id = resp.get_json()["job"]["id"]
                for _ in range(40):
                    j = client.get(f"/api/jobs/{job_id}").get_json()["job"]
                    if j["status"] in ("completed", "failed"):
                        break
                    time.sleep(0.05)
                self.assertEqual(j["status"], "completed", msg=j.get("error"))

            brief_file = episodes_root / "ep04_persistence_check" / "brief.json"
            self.assertTrue(brief_file.exists())
            saved = json.loads(brief_file.read_text(encoding="utf-8"))
            self.assertIs(saved["enable_motion_diagrams"], True)
            self.assertEqual(saved["motion_diagram_ratio"], 0.35)
            self.assertEqual(saved["color_grade_preset"], "engineering_slate")
            self.assertEqual(saved["auto_companion_shorts"], 1)
            self.assertIs(saved["auto_select_sources"], True)
            self.assertTrue(
                (episodes_root / "ep04_short01_core_paradox" / "brief.json").exists()
            )

    def test_resolve_sources_for_topic_smart_routing(self) -> None:
        uk_sources = briefs_mod.resolve_sources_for_topic(
            "Barton Swing Aqueduct",
            "How Victorian engineers rotated an iron aqueduct over the Manchester Ship Canal.",
            "Victorian Britain 1894 industrial engineering",
        )
        self.assertEqual(uk_sources, ["wikimedia", "wikimedia_video", "openverse", "loc", "pexels"])

        apollo_sources = briefs_mod.resolve_sources_for_topic(
            "Apollo 11 Guidance Computer",
            "How NASA Saturn V lunar lander avoided an abort during 1969 descent.",
            "1969 NASA space race",
        )
        self.assertIn("nasa", apollo_sources)
        self.assertNotIn("dvids", apollo_sources)

        hoover_sources = briefs_mod.resolve_sources_for_topic(
            "Hoover Dam Concrete Pour",
            "Building the 1936 American concrete arch-gravity dam across Black Canyon.",
            "1936 Great Depression USA engineering",
        )
        self.assertIn("prelinger", hoover_sources)
        self.assertNotIn("nasa", hoover_sources)

        navy_sources = briefs_mod.resolve_sources_for_topic(
            "USS Nimitz Steam Catapults",
            "Inside US Navy aircraft carrier flight deck launch systems.",
            "Modern US naval engineering",
        )
        self.assertIn("dvids", navy_sources)

        for pid in ("halal_mega_engineering", "shorts_mega_engineering"):
            preset = briefs_mod.get_preset(pid)
            self.assertIsNotNone(preset)
            self.assertEqual(preset["sources_enabled"], ["wikimedia", "wikimedia_video", "pexels"])


if __name__ == "__main__":
    unittest.main()
