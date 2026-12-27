"""Unit and integration tests for Fase S3 (Brief & Prompt Studio + Multi-Canvas Schema)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import cli
import server as studio_server
import studio.briefs as briefs_mod
import studio.config as cfg
from src.schemas import BriefConfig


class TestFaseS3(unittest.TestCase):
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

    def test_backward_compat_ep00_and_ep01(self) -> None:
        for ep in ("ep00_smoke_test", "ep01_e2e_test"):
            b = BriefConfig.model_validate(
                {
                    "episode_id": ep,
                    "title": f"Legacy {ep}",
                    "topic": "Historical engineering documentary",
                    "target_duration_minutes": 2.0,
                    "era_context": "1960s",
                    "search_era_keywords": ["apollo", "saturn"],
                }
            )
            self.assertEqual(b.canvas_format, "landscape")
            self.assertEqual(b.upload_target, "youtube_main")
            self.assertFalse(b.burn_subtitles)
            self.assertTrue(b.include_end_credits)

    def test_smart_target_resolver_and_override(self) -> None:
        shorts = briefs_mod.resolve_target_defaults("youtube_shorts")
        self.assertEqual(shorts["canvas_format"], "portrait")
        self.assertTrue(shorts["burn_subtitles"])
        self.assertFalse(shorts["include_end_credits"])

        override = briefs_mod.resolve_target_defaults("youtube_shorts", canvas_format="landscape")
        self.assertEqual(override["canvas_format"], "landscape")

    def test_presets_crud(self) -> None:
        presets = briefs_mod.list_presets()
        self.assertGreaterEqual(len(presets), 4)

        custom = briefs_mod.save_custom_preset(
            {
                "name": "Cold War Naval",
                "tone": "tense, factual",
                "upload_target": "youtube_main",
                "canvas_format": "landscape",
            }
        )
        self.assertFalse(custom["builtin"])
        self.assertTrue(any(p["id"] == custom["id"] for p in briefs_mod.list_presets()))
        self.assertTrue(briefs_mod.delete_custom_preset(custom["id"]))

    def test_style_analyzer_brief_and_thumbnails(self) -> None:
        fake_llm = MagicMock()
        fake_llm.generate.return_value = json.dumps(
            {
                "suggested_name": "Investigative Noir",
                "tone": "crisp, factual, urgent",
                "hook_pattern": "Starts with a timestamped crisis",
                "pacing_notes": "Short declarative sentences",
                "custom_system_prompt": "Open with an exact date and anomaly.",
                "forbidden_cliches": ["in the tapestry of"],
            }
        )
        style = briefs_mod.analyze_reference_style(
            "On July 20, 1969, an alarm code flashed inside Eagle's cockpit.", llm_client=fake_llm
        )
        self.assertEqual(style["suggested_name"], "Investigative Noir")

        fake_llm.generate.return_value = json.dumps(
            {
                "title": "The 1202 Alarm That Nearly Aborted Apollo 11",
                "era_context": "1969 NASA Apollo 11 Lunar Module",
                "search_era_keywords": ["Apollo 11 lunar module", "NASA mission control 1969"],
                "hook_angle": "Twenty seconds from touchdown, the computer screamed 1202.",
            }
        )
        res = briefs_mod.generate_brief(
            topic="How the Apollo Guidance Computer survived the 1202 alarm",
            episode_id="ep_test_shorts",
            upload_target="youtube_shorts",
            style_preset_id="shorts_micro_history",
            create_episode=True,
            llm_client=fake_llm,
        )
        brief_file = self.ep_dir / "ep_test_shorts" / "brief.json"
        self.assertTrue(brief_file.exists())
        validated = BriefConfig.model_validate_json(brief_file.read_text(encoding="utf-8"))
        self.assertEqual(validated.canvas_format, "portrait")
        self.assertEqual(validated.upload_target, "youtube_shorts")
        self.assertTrue(validated.burn_subtitles)

        fake_llm.generate.return_value = json.dumps(
            {
                "prompts": [
                    {
                        "variant": 1,
                        "concept": "Cockpit Alarm",
                        "prompt": "1969 NASA lunar module cockpit display glowing 1202, 9:16 vertical",
                        "aspect_ratio": "9:16",
                    }
                ]
            }
        )
        thumbs = briefs_mod.generate_thumbnail_prompts(
            topic=validated.topic, title=validated.title, canvas_format="portrait", llm_client=fake_llm
        )
        self.assertEqual(thumbs["aspect_ratio"], "9:16")
        self.assertEqual(len(thumbs["flow_json"]["prompts"]), 1)

    def test_flask_brief_endpoints_and_cli(self) -> None:
        app = studio_server.create_app()
        client = app.test_client()

        self.assertEqual(client.get("/api/briefs/presets").status_code, 200)
        self.assertEqual(client.get("/api/briefs/voices").status_code, 200)
        self.assertEqual(client.get("/api/briefs/episodes").status_code, 200)

        with patch("studio.briefs.generate_brief", return_value={"brief": {"episode_id": "x", "title": "T", "topic": "Topic", "upload_target": "youtube_shorts", "canvas_format": "portrait", "target_duration_minutes": 0.85}}):
            parser = cli.build_parser()
            args = parser.parse_args(["brief", "--topic", "Apollo 11 1202 Alarm", "--target", "youtube_shorts", "--canvas", "portrait"])
            self.assertEqual(args.func(args), 0)


if __name__ == "__main__":
    unittest.main()
