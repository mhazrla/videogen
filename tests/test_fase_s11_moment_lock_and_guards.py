"""Unit tests for Fase S11 Part 3 & 4: Moment-Locking, Local YOLOv8/OCR Guardrails & New Connectors."""

from __future__ import annotations

import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _load_script(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, PROJECT_ROOT / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


MOD_02 = _load_script("s02_ml_test", "scripts/02_visual_matcher.py")
from src.fetchers.extra_sources import fetch_loc, fetch_openverse, ingest_local_custom_clips  # noqa: E402
from src.local_vision_guard import evaluate_asset_local_guardrails  # noqa: E402


class TestMomentLockAndGuardsS11(unittest.TestCase):
    def test_moment_locking_snaps_beat_to_srt_anchor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            srt_p = Path(tmp) / "narasi.srt"
            srt_p.write_text(
                "1\n00:00:00,000 --> 00:00:03,000\nIntroduction to the canal.\n\n"
                "2\n00:00:03,200 --> 00:00:06,800\nThe 1,450 tons iron trough swings on a central pivot.\n",
                encoding="utf-8",
            )
            anchors = MOD_02.extract_anchor_moments(srt_p, topic_context="Barton Swing Aqueduct")
            self.assertGreaterEqual(len(anchors), 1)
            self.assertAlmostEqual(anchors[0]["anchor_start_sec"], 3.2, delta=0.05)

            beats_raw = [
                (0.0, 3.5, "Introduction to the canal."),
                (3.5, 7.0, "The 1,450 tons iron trough swings on a central pivot."),
            ]
            locked, hero_meta = MOD_02.apply_moment_locking(beats_raw, anchors, tolerance_sec=0.15)
            self.assertAlmostEqual(locked[1][0], 3.2, delta=0.15)
            self.assertTrue(hero_meta[2]["is_hero_moment"])

    def test_local_guardrails_rejects_forbidden_ocr_and_person(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            img_p = Path(tmp) / "sample.jpg"
            Image.new("RGB", (640, 360), (40, 60, 80)).save(img_p)

            with patch("src.local_vision_guard.detect_person_in_frame", return_value=(True, "yolov8n_person_area_0.120")):
                res = evaluate_asset_local_guardrails(img_p, "image", check_person=True, check_ocr=False)
                self.assertFalse(res["passed"])
                self.assertTrue(res["person_detected"])

            with patch("src.local_vision_guard.detect_person_in_frame", return_value=(False, "")), patch(
                "src.local_vision_guard.detect_overlay_text_or_watermark",
                return_value=(True, ["Prelinger Archives Presents"]),
            ):
                res2 = evaluate_asset_local_guardrails(img_p, "image", check_person=True, check_ocr=True)
                self.assertFalse(res2["passed"])
                self.assertTrue(res2["ocr_rejected"])

    def test_ingest_local_custom_clips_and_openverse_loc_connectors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ep_dir = root / "ep_custom"
            custom_dir = ep_dir / "custom_clips"
            vault_dir = root / "vault"
            custom_dir.mkdir(parents=True)
            vault_dir.mkdir(parents=True)

            Image.new("RGB", (1280, 720), (80, 90, 100)).save(custom_dir / "hero_blueprint.jpg")
            imported = ingest_local_custom_clips(ep_dir, vault_dir)
            self.assertEqual(len(imported), 1)
            self.assertTrue(imported[0].with_suffix(".meta.json").exists())

            # Mock Openverse & LOC HTTP responses with real JPEG bytes (> 8KB)
            buf = io.BytesIO()
            rng = np.random.default_rng(1)
            arr = rng.integers(0, 255, size=(400, 600, 3), dtype=np.uint8)
            Image.fromarray(arr).save(buf, format="JPEG", quality=95)
            jpeg_bytes = buf.getvalue()

            def _fake_get(url, **kwargs):
                m = MagicMock()
                m.status_code = 200
                if "api.openverse.org" in url:
                    m.json.return_value = {
                        "results": [
                            {
                                "id": "ov123",
                                "url": "https://example.org/img.jpg",
                                "title": "Canal Lock",
                                "license": "cc0",
                                "creator": "Archive",
                            }
                        ]
                    }
                elif "loc.gov" in url:
                    m.json.return_value = {
                        "results": [
                            {
                                "id": "loc456",
                                "title": "Historic Aqueduct",
                                "image_url": ["https://example.org/loc.jpg"],
                                "contributor": ["LOC"],
                            }
                        ]
                    }
                else:
                    m.iter_content.return_value = [jpeg_bytes]
                return m

            with patch("src.fetchers.extra_sources.requests.get", side_effect=_fake_get):
                ov_paths = fetch_openverse("canal", vault_dir, limit=1)
                loc_paths = fetch_loc("aqueduct", vault_dir, limit=1)
                self.assertEqual(len(ov_paths), 1)
                self.assertEqual(len(loc_paths), 1)
                self.assertTrue(ov_paths[0].with_suffix(".meta.json").exists())
                self.assertTrue(loc_paths[0].with_suffix(".meta.json").exists())


if __name__ == "__main__":
    unittest.main()
