"""Unit and integration tests for Fase S7 (Halal & Modest Visual/Audio Guardrail)."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import server as studio_server
import studio.briefs as briefs_mod
from src.schemas import AssetMetadata, BriefConfig, VisualBeat, VisualPlan
from src.visual_guardrail import check_metadata_blocklist, evaluate_asset
from studio.packaging import build_compliance_checklist


class TestFaseS7(unittest.TestCase):
    def test_metadata_word_boundary_no_false_positives(self) -> None:
        safe_meta = AssetMetadata(
            filename="safe.jpg",
            media_type="image",
            title="Ancient astronomical manuscript in harbor museum",
            source_name="Wikimedia Commons",
            license="Public Domain",
            url="https://example.com/safe",
            keywords=["manuscript", "harbor", "astronomy"],
        )
        hit, kw = check_metadata_blocklist(safe_meta, "halal_modest")
        self.assertFalse(hit, f"False positive on '{kw}'")

        unsafe_meta = AssetMetadata(
            filename="unsafe.jpg",
            media_type="image",
            title="Woman performing in a jazz bar",
            source_name="Wikimedia Commons",
            license="Public Domain",
            url="https://example.com/unsafe",
        )
        hit2, kw2 = check_metadata_blocklist(unsafe_meta, "halal_modest")
        self.assertTrue(hit2)
        self.assertIn(kw2, ("woman", "jazz", "bar"))

    def test_openclip_contrastive_scoring_standard_vs_strict(self) -> None:
        meta = AssetMetadata(
            filename="x.jpg",
            media_type="image",
            title="Archival scene",
            source_name="Wikimedia Commons",
            license="Public Domain",
            url="https://example.com/x",
        )
        neg_embs = np.array([[1.0, 0.0, 0.0]], dtype=np.float32)
        safe_embs = np.array([[0.0, 1.0, 0.0]], dtype=np.float32)
        neg_prompts = ["a photo of a woman"]

        # Vector with 0.27 similarity to negative prompt, 0.15 to safe anchor
        emb = np.array([0.27, 0.15, 0.95], dtype=np.float32)
        emb = emb / np.linalg.norm(emb)

        dec_strict = evaluate_asset(
            meta, [emb], neg_embs, neg_prompts, safe_embs, mode="halal_modest", sensitivity="strict"
        )
        self.assertTrue(dec_strict.is_blocked)

        # Safe vector strongly aligned with safe anchor
        safe_vec = np.array([0.05, 0.85, 0.52], dtype=np.float32)
        safe_vec = safe_vec / np.linalg.norm(safe_vec)
        dec_safe = evaluate_asset(
            meta, [safe_vec], neg_embs, neg_prompts, safe_embs, mode="halal_modest", sensitivity="strict"
        )
        self.assertFalse(dec_safe.is_blocked)

    def test_audio_mode_voice_only_and_ambient_sfx(self) -> None:
        spec = importlib.util.spec_from_file_location(
            "m04", PROJECT_ROOT / "scripts" / "04_assemble_video.py"
        )
        m04 = importlib.util.module_from_spec(spec)
        sys.modules["m04"] = m04
        assert spec and spec.loader
        spec.loader.exec_module(m04)

        import json
        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bgm_dir = tmp / "bgm"
            amb_dir = tmp / "ambient"
            bgm_dir.mkdir()
            amb_dir.mkdir()
            (bgm_dir / "music.mp3").write_bytes(b"fake bgm")
            (amb_dir / "rain.wav").write_bytes(b"fake rain")

            brief_base = {
                "episode_id": "ep_test",
                "title": "Test",
                "topic": "Engineering test topic",
                "target_duration_minutes": 1.0,
                "era_context": "1960s",
                "search_era_keywords": ["rocket"],
            }
            with patch.object(m04, "ASSETS_BGM_DIR", bgm_dir), patch.object(m04, "ASSETS_AMBIENT_DIR", amb_dir):
                b_voice = BriefConfig(**brief_base, audio_mode="voice_only")
                self.assertIsNone(m04.resolve_background_audio(b_voice))

                b_amb = BriefConfig(**brief_base, audio_mode="ambient_sfx")
                res_amb = m04.resolve_background_audio(b_amb)
                self.assertIsNotNone(res_amb)
                self.assertEqual(res_amb.name, "rain.wav")

                b_bgm = BriefConfig(**brief_base, audio_mode="bgm")
                res_bgm = m04.resolve_background_audio(b_bgm)
                self.assertIsNotNone(res_bgm)
                self.assertEqual(res_bgm.name, "music.mp3")

    def test_presets_compliance_flask_and_backward_compat(self) -> None:
        presets = {p["id"]: p for p in briefs_mod.list_presets()}
        self.assertIn("halal_mega_engineering", presets)
        self.assertIn("halal_islamic_science", presets)
        self.assertIn(presets["halal_mega_engineering"]["audio_mode"], ("voice_only", "ambient_sfx"))
        self.assertEqual(presets["halal_islamic_science"]["visual_guardrail_mode"], "objects_only")

        app = studio_server.create_app()
        client = app.test_client()
        r_assets = client.get("/api/assets")
        self.assertEqual(r_assets.status_code, 200)
        self.assertIn("ambient", r_assets.get_json())

        import json
        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ep_dir = tmp / "episodes" / "ep_fixture_s7"
            ep_dir.mkdir(parents=True)
            (tmp / "vault" / "media").mkdir(parents=True)
            (tmp / "vault" / "media" / "sample_01.jpg").write_bytes(b"img")
            (tmp / "vault" / "media" / "sample_01.meta.json").write_text(
                json.dumps({"filename": "sample_01.jpg", "media_type": "image", "title": "Turbine", "source_name": "Wikimedia", "license": "CC BY-SA", "url": "https://example.org"}),
                encoding="utf-8",
            )
            fix_dir = PROJECT_ROOT / "tests" / "fixtures" / "sample_short"
            for fname in ("brief.json", "visual_plan.json"):
                shutil.copy(fix_dir / fname, ep_dir / fname)
            with patch.object(cfg, "PROJECT_ROOT", tmp):
                r_sb = client.get("/api/storyboard/ep_fixture_s7")
                self.assertEqual(r_sb.status_code, 200)
                self.assertIn("guardrail_blocked", r_sb.get_json()["vault_assets"][0])

        brief = BriefConfig(
            episode_id="ep_g",
            title="G",
            topic="Engineering",
            target_duration_minutes=1.0,
            era_context="1960s",
            search_era_keywords=["rocket"],
            visual_guardrail_mode="halal_modest",
            audio_mode="voice_only",
        )
        plan = VisualPlan(
            episode_id="ep_g",
            total_duration_sec=5.0,
            beats=[
                VisualBeat(
                    beat_index=1,
                    start_sec=0.0,
                    end_sec=5.0,
                    duration_sec=5.0,
                    narration_text="Test",
                    asset_filename="x.jpg",
                    media_type="image",
                    similarity_score=0.3,
                )
            ],
        )
        import json
        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            checks = build_compliance_checklist(Path(td), brief, plan, [])
        self.assertTrue(any("Halal / Modest" in c["item"] and c["status"] == "PASS" for c in checks))

        for ep in ("ep00_smoke_test", "ep01_e2e_test", "ep02_shorts_test", "ep03_gemini_tts_test"):
            b = BriefConfig.model_validate(
                {
                    "episode_id": ep,
                    "title": f"Legacy {ep}",
                    "topic": "Historical engineering documentary",
                    "target_duration_minutes": 2.0,
                    "era_context": "1960s",
                    "search_era_keywords": ["apollo", "nasa"],
                }
            )
            self.assertEqual(b.visual_guardrail_mode, "off")
            self.assertEqual(b.audio_mode, "bgm")


if __name__ == "__main__":
    unittest.main()
