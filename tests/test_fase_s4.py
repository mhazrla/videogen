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

        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            badge = build_archive_badge("Wikimedia Commons · Public domain", tdir / "badge.png", canvas_format="portrait")
            lower = build_chapter_lower_third(1, "The 1202 Alarm", tdir / "lower.png", canvas_format="portrait")
            with Image.open(badge) as im:
                self.assertEqual(im.size, (1080, 1920))
            with Image.open(lower) as im:
                self.assertEqual(im.size, (1080, 1920))

            srt_path = tdir / "narasi.srt"
            srt_path.write_text(
                "1\n00:00:00,000 --> 00:00:03,000\nApollo 11 guidance computer.\n\n"
                "2\n00:00:03,200 --> 00:00:06,400\nTwelve zero two alarm.\n",
                encoding="utf-8",
            )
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

        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            srt_path = Path(td) / "narasi.srt"
            blocks = []
            for idx in range(30):
                st = idx * 3.3
                en = min(101.9, st + 3.0)
                sh, sm, ss = int(st // 3600), int((st % 3600) // 60), st % 60
                eh, em, es = int(en // 3600), int((en % 3600) // 60), en % 60
                blocks.append(
                    f"{idx + 1}\n"
                    f"{sh:02d}:{sm:02d}:{int(ss):02d},{int((ss % 1)*1000):03d} --> "
                    f"{eh:02d}:{em:02d}:{int(es):02d},{int((es % 1)*1000):03d}\n"
                    f"Sentence number {idx + 1} describing Victorian engineering.\n"
                )
            srt_path.write_text("\n".join(blocks), encoding="utf-8")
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

        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ep_dir = tmp / "episodes" / "ep_fixture_s4"
            ep_dir.mkdir(parents=True)
            fix_dir = PROJECT_ROOT / "tests" / "fixtures" / "sample_short"
            for fname in ("brief.json", "outline.json", "narasi.txt", "vo.wav", "visual_plan.json"):
                shutil.copy(fix_dir / fname, ep_dir / fname)
            (ep_dir / "final_output.mp4").write_bytes(b"fake_mp4")
            with patch.object(cfg, "PROJECT_ROOT", tmp):
                r_wf = client.get("/api/workflow/ep_fixture_s4")
                self.assertEqual(r_wf.status_code, 200)
                self.assertTrue(r_wf.get_json()["files"]["final_video"])

                r_sb = client.get("/api/storyboard/ep_fixture_s4")
                self.assertEqual(r_sb.status_code, 200)
                self.assertGreaterEqual(len(r_sb.get_json()["visual_plan"]["beats"]), 5)

        r_assets = client.get("/api/assets")
        self.assertEqual(r_assets.status_code, 200)

    def test_storyboard_swap_asset_isolated(self) -> None:
        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ep_dir = tmp / "episodes" / "ep_tmp"
            ep_dir.mkdir(parents=True)
            (ep_dir / "brief.json").write_text(
                json.dumps(
                    {
                        "episode_id": "ep_tmp",
                        "title": "Swap Test",
                        "topic": "Canal engineering",
                        "target_duration_minutes": 1.0,
                        "era_context": "1894",
                        "search_era_keywords": ["canal"],
                    }
                ),
                encoding="utf-8",
            )
            (ep_dir / "visual_plan.json").write_text(
                json.dumps(
                    {
                        "episode_id": "ep_tmp",
                        "total_duration_sec": 8.0,
                        "beats": [
                            {
                                "beat_index": 1,
                                "start_sec": 0.0,
                                "end_sec": 4.0,
                                "duration_sec": 4.0,
                                "narration_text": "Beat one.",
                                "asset_filename": "img_a.jpg",
                                "media_type": "image",
                                "similarity_score": 0.25,
                            },
                            {
                                "beat_index": 2,
                                "start_sec": 4.0,
                                "end_sec": 8.0,
                                "duration_sec": 4.0,
                                "narration_text": "Beat two.",
                                "asset_filename": "img_b.jpg",
                                "media_type": "image",
                                "similarity_score": 0.24,
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )

            vault_media = tmp / "vault" / "media"
            vault_media.mkdir(parents=True)
            (vault_media / "img_a.jpg").write_bytes(b"fake")
            (vault_media / "img_b.jpg").write_bytes(b"fake")
            (vault_media / "img_b.meta.json").write_text(
                json.dumps(
                    {
                        "filename": "img_b.jpg",
                        "media_type": "image",
                        "title": "Image B",
                        "source_name": "Wikimedia Commons",
                        "license": "Public Domain",
                        "url": "https://example.org/img_b.jpg",
                    }
                ),
                encoding="utf-8",
            )

            orig_plan = json.loads((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))
            first_asset = orig_plan["beats"][0]["asset_filename"]
            second_asset = orig_plan["beats"][1]["asset_filename"]
            self.assertNotEqual(first_asset, second_asset)

            with patch.object(sb_mod, "_episode_dir", return_value=ep_dir), patch.object(
                sb_mod.cfg, "PROJECT_ROOT", tmp
            ):
                updated = sb_mod.swap_beat_asset("ep_tmp", 1, second_asset, motion_effect="pan_left")
                self.assertEqual(updated["asset_filename"], second_asset)
                self.assertEqual(updated["motion_effect"], "pan_left")


if __name__ == "__main__":
    unittest.main()
