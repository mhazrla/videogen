"""Unit and integration tests for Fase S4 (Multi-Canvas Engine, Storyboard, Workflow, Security)."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import server as studio_server
import studio.storyboard as sb_mod
from src.overlay_builder import (
    build_archive_badge,
    build_chapter_lower_third,
    build_subtitle_ass,
    resolve_canvas_size,
)
from studio.storyboard import safe_resolve_under


class TestFaseS4(unittest.TestCase):
    def test_canvas_size_and_portrait_overlays(self) -> None:
        self.assertEqual(resolve_canvas_size("landscape"), (1920, 1080))
        self.assertEqual(resolve_canvas_size("portrait"), (1080, 1920))

        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            badge = build_archive_badge("Wikimedia Commons · Public domain", tdir / "badge.png", canvas_format="portrait")
            lower = build_chapter_lower_third(1, "The 1202 Alarm", tdir / "lower.png", canvas_format="portrait")
            with Image.open(badge) as im:
                self.assertEqual(im.size, (1080, 1920))
            with Image.open(lower) as im:
                self.assertEqual(im.size, (1080, 1920))

            srt_path = PROJECT_ROOT / "episodes" / "ep00_smoke_test" / "narasi.srt"
            ass_path = build_subtitle_ass(srt_path, tdir / "sub.ass", canvas_format="portrait")
            ass_text = ass_path.read_text(encoding="utf-8")
            self.assertIn("PlayResX: 1080", ass_text)
            self.assertIn("PlayResY: 1920", ass_text)
            self.assertIn("Dialogue: 0,", ass_text)

    def test_shorts_beat_segmentation_pacing(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "m02", PROJECT_ROOT / "scripts" / "02_visual_matcher.py"
        )
        m02 = importlib.util.module_from_spec(spec)
        sys.modules["m02"] = m02
        assert spec and spec.loader
        spec.loader.exec_module(m02)

        srt_path = PROJECT_ROOT / "episodes" / "ep00_smoke_test" / "narasi.srt"
        beats = m02.segment_srt_into_beats(
            srt_path, 101.968, min_dur=2.5, clause_dur=3.5, max_dur=4.5
        )
        self.assertGreater(len(beats), 18)
        self.assertAlmostEqual(beats[0][0], 0.0, places=3)
        self.assertAlmostEqual(beats[-1][1], 101.968, places=3)

    def test_path_traversal_protection_and_flask_endpoints(self) -> None:
        with self.assertRaises(ValueError):
            safe_resolve_under(PROJECT_ROOT / "episodes", "../../.env")

        app = studio_server.create_app()
        client = app.test_client()

        r_trav = client.get("/api/media/vault/..%2F..%2F.env")
        self.assertIn(r_trav.status_code, (403, 404))

        r_wf = client.get("/api/workflow/ep00_smoke_test")
        self.assertEqual(r_wf.status_code, 200)
        self.assertTrue(r_wf.get_json()["files"]["final_video"])

        r_sb = client.get("/api/storyboard/ep00_smoke_test")
        self.assertEqual(r_sb.status_code, 200)
        self.assertGreaterEqual(len(r_sb.get_json()["visual_plan"]["beats"]), 10)

        r_assets = client.get("/api/assets")
        self.assertEqual(r_assets.status_code, 200)

    def test_storyboard_swap_asset_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ep_dir = tmp / "episodes" / "ep_tmp"
            ep_dir.mkdir(parents=True)
            shutil.copy(PROJECT_ROOT / "episodes" / "ep00_smoke_test" / "brief.json", ep_dir / "brief.json")
            shutil.copy(PROJECT_ROOT / "episodes" / "ep00_smoke_test" / "visual_plan.json", ep_dir / "visual_plan.json")

            orig_plan = json.loads((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))
            first_asset = orig_plan["beats"][0]["asset_filename"]
            second_asset = orig_plan["beats"][1]["asset_filename"]
            self.assertNotEqual(first_asset, second_asset)

            with patch.object(sb_mod, "_episode_dir", return_value=ep_dir):
                updated = sb_mod.swap_beat_asset("ep_tmp", 1, second_asset, motion_effect="pan_left")
                self.assertEqual(updated["asset_filename"], second_asset)
                self.assertEqual(updated["motion_effect"], "pan_left")


if __name__ == "__main__":
    unittest.main()
