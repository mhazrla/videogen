"""Unit tests for Patch S12.2 (Per-Episode Media Isolation, Subject Gate, CLAHE OCR, Remotion Fixes)."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from src.local_vision_guard import _FORBIDDEN_OCR_RE
from src.visual_guardrail import check_topic_relevance


def _load_01b():
    p = Path(__file__).resolve().parent.parent / "scripts" / "01b_filter_assets.py"
    spec = importlib.util.spec_from_file_location("stage_01b_s122", p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["stage_01b_s122"] = mod
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


class TestPatchS122(unittest.TestCase):
    def test_negative_metadata_and_photobrahm_ocr(self) -> None:
        esc_ctx = "Why Escalator Steps Disappear Flat (EN 115-1 and ASME A17.1)"
        self.assertIsNotNone(check_topic_relevance("Empty Aisles, Empty Shelves as Wal-Mart Closes", esc_ctx))
        self.assertIsNotNone(check_topic_relevance("Tucker 48 (1948) automobile", esc_ctx))
        self.assertIsNotNone(check_topic_relevance("Bradley Swing Bridge, Sankey Canal", esc_ctx))
        self.assertIsNotNone(check_topic_relevance("Fort Furggels - Bunker Pilz", esc_ctx))
        self.assertIsNotNone(_FORBIDDEN_OCR_RE.search("PHOTOBRAHM"))

    def test_per_episode_work_media_isolation_and_approved_assets(self) -> None:
        mod01b = _load_01b()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ep_dir = tmp_path / "episodes" / "ep_isolated"
            ep_media = ep_dir / "work" / "media"
            ep_media.mkdir(parents=True, exist_ok=True)
            vault_media = tmp_path / "vault" / "media"
            vault_media.mkdir(parents=True, exist_ok=True)

            # Put a leaked file in global vault/media that MUST NOT be touched
            leaked_img = vault_media / "wikimedia_leaked_bridge.jpg"
            Image.new("RGB", (1000, 800), (40, 80, 120)).save(leaked_img)

            # Put a valid file in episode's work/media
            own_img = ep_media / "wikimedia_escalator_ok.jpg"
            Image.new("RGB", (1200, 800), (120, 130, 140)).save(own_img)

            (ep_dir / "brief.json").write_text(
                json.dumps(
                    {
                        "episode_id": "ep_isolated",
                        "title": "Escalator Engineering",
                        "topic": "Escalator step geometry",
                        "target_duration_minutes": 5.0,
                        "era_context": "Modern transit engineering",
                        "search_era_keywords": ["escalator"],
                        "enable_vision_qc": False,
                    }
                ),
                encoding="utf-8",
            )

            with patch.object(mod01b, "VAULT_MEDIA_DIR", vault_media):
                with patch.object(mod01b, "VAULT_QUARANTINE_DIR", tmp_path / "vault" / "quarantine"):
                    with patch.object(
                        mod01b,
                        "evaluate_asset_local_guardrails",
                        return_value={"passed": True, "reason": "ok"},
                    ):
                        mod01b.run(ep_dir, force=True)

            approved_path = ep_dir / "work" / "approved_assets.json"
            self.assertTrue(approved_path.exists())
            approved = json.loads(approved_path.read_text(encoding="utf-8"))
            self.assertEqual(approved["assets"], ["wikimedia_escalator_ok.jpg"])
            self.assertNotIn("wikimedia_leaked_bridge.jpg", approved["assets"])

    def test_remotion_metric_counter_and_physics_curve_fixes(self) -> None:
        mc_text = Path("remotion/src/templates/MetricCounter.tsx").read_text(encoding="utf-8")
        self.assertIn("data?.showDelta === true", mc_text)
        pc_text = Path("remotion/src/templates/PhysicsCurve.tsx").read_text(encoding="utf-8")
        self.assertIn("badgeW", pc_text)
        self.assertIn("badgeX", pc_text)


if __name__ == "__main__":
    unittest.main()
