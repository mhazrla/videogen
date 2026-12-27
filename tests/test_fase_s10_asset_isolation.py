"""Unit tests for Patch S10.5 (Strict Episode Asset Isolation & Filters)."""

from __future__ import annotations

import importlib.util
import json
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

from src.schemas import AssetMetadata, BriefConfig, ChapterOutline, OutlineData, VisualPlan

def _load_script(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, PROJECT_ROOT / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


MOD_01B = _load_script("s01b_iso", "scripts/01b_filter_assets.py")
MOD_02 = _load_script("s02_iso", "scripts/02_visual_matcher.py")
MOD_03 = _load_script("s03_iso", "scripts/03_compose_beats.py")


def _write_fake_image(vault_media: Path, fname: str, source_name: str, title: str) -> None:
    img_path = vault_media / fname
    Image.new("RGB", (1280, 720), color=(40, 60, 80)).save(img_path)
    meta = AssetMetadata(
        filename=fname,
        media_type="image",
        title=title,
        source_name=source_name,
        creator="Test",
        license="CC BY-SA 4.0",
        url="https://example.org",
        width=1280,
        height=720,
        keywords=["engineering", "canal"],
    )
    (vault_media / f"{Path(fname).stem}.meta.json").write_text(meta.model_dump_json(), encoding="utf-8")


def _write_fake_prelinger_meta(vault_media: Path, fname: str) -> None:
    (vault_media / fname).write_bytes(b"fake_mp4")
    meta = AssetMetadata(
        filename=fname,
        media_type="video",
        title="Panama Canal 1940s",
        source_name="Internet Archive (Prelinger)",
        creator="Prelinger",
        license="Public Domain",
        url="https://archive.org/details/fake",
        width=640,
        height=480,
        duration_sec=35.0,
        keywords=["panama"],
    )
    (vault_media / f"{Path(fname).stem}.meta.json").write_text(meta.model_dump_json(), encoding="utf-8")


def _setup_episode_files(ep_dir: Path, brief: BriefConfig, manifest_assets: list[str] | None) -> None:
    ep_dir.mkdir(parents=True, exist_ok=True)
    work_dir = ep_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    (ep_dir / "brief.json").write_text(brief.model_dump_json(indent=2), encoding="utf-8")
    (ep_dir / "vo.wav").write_bytes(b"RIFFfake")
    (ep_dir / "narasi.srt").write_text(
        "1\n00:00:00,000 --> 00:00:04,000\nThe Victorian aqueduct swings ninety degrees.\n",
        encoding="utf-8",
    )
    outline = OutlineData(
        episode_id=brief.episode_id,
        title=brief.title,
        total_target_words=100,
        chapters=[
            ChapterOutline(
                chapter_number=1,
                title="Chapter 1",
                summary="Victorian aqueduct swing mechanism.",
                target_words=100,
                visual_keywords=["aqueduct", "canal", "bridge"],
            )
        ],
    )
    (ep_dir / "outline.json").write_text(outline.model_dump_json(indent=2), encoding="utf-8")
    if manifest_assets is not None:
        (work_dir / "fetch_manifest.json").write_text(
            json.dumps({"episode_id": brief.episode_id, "assets": manifest_assets}),
            encoding="utf-8",
        )


class _FakeModel:
    def encode_text(self, tokens):
        import torch

        return torch.ones((len(tokens), 512), dtype=torch.float32)


class TestAssetIsolationS105(unittest.TestCase):
    def test_cross_episode_isolation_and_prelinger_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault_media = root / "vault" / "media"
            vault_media.mkdir(parents=True)
            ep_dir = root / "episodes" / "ep02_barton"

            _write_fake_image(vault_media, "ep01_panama.jpg", "Wikimedia Commons", "Panama Canal Gatun Locks")
            _write_fake_image(vault_media, "ep02_barton.jpg", "Wikimedia Commons", "Barton Swing Aqueduct 1894")
            _write_fake_prelinger_meta(vault_media, "archive_old_1947.mp4")

            brief = BriefConfig(
                episode_id="ep02_barton",
                title="Barton Swing Aqueduct",
                topic="Victorian swinging aqueduct over Manchester Ship Canal.",
                target_duration_minutes=5.0,
                era_context="Victorian Britain 1894",
                search_era_keywords=["Barton Swing Aqueduct"],
                sources_enabled=["wikimedia", "wikimedia_video", "pexels"],
                visual_guardrail_mode="off",
                enable_motion_diagrams=False,
            )
            # Manifest includes ep02_barton.jpg and archive_old_1947.mp4, NOT ep01_panama.jpg
            _setup_episode_files(ep_dir, brief, ["ep02_barton.jpg", "archive_old_1947.mp4"])

            def _fake_index(model, preprocess, device, force_reindex=False):
                emb = np.ones((512,), dtype=np.float32) / np.sqrt(512.0)
                items = []
                for fname, mtype in [
                    ("ep01_panama.jpg", "image"),
                    ("ep02_barton.jpg", "image"),
                    ("archive_old_1947.mp4", "video"),
                ]:
                    meta = AssetMetadata.model_validate_json(
                        (vault_media / f"{Path(fname).stem}.meta.json").read_text(encoding="utf-8")
                    )
                    items.append(
                        MOD_02.CandidateItem(
                            filename=fname,
                            media_type=mtype,
                            keyframe_sec=0.0,
                            embedding=emb.copy(),
                            meta=meta,
                        )
                    )
                return items, {"cache_hits": 3, "newly_indexed": 0, "total_vectors": 3}

            def _fake_tokenizer(texts):
                import torch

                return torch.ones((len(texts), 77), dtype=torch.long)

            with (
                patch.object(MOD_02, "VAULT_MEDIA_DIR", vault_media),
                patch.object(MOD_02, "USAGE_HISTORY_PATH", root / "vault" / "usage_history.json"),
                patch.object(MOD_02, "get_audio_duration", return_value=4.0),
                patch.object(MOD_02, "load_clip_model", return_value=(_FakeModel(), None, _fake_tokenizer, "cpu")),
                patch.object(MOD_02, "build_or_load_index", side_effect=_fake_index),
            ):
                MOD_02.run(ep_dir, force=True)

            plan = VisualPlan.model_validate_json((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))
            used = {b.asset_filename for b in plan.beats}
            self.assertEqual(used, {"ep02_barton.jpg"})
            self.assertNotIn("ep01_panama.jpg", used)
            self.assertNotIn("archive_old_1947.mp4", used)

    def test_companion_short_can_access_parent_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            episodes_root = root / "episodes"
            parent_dir = episodes_root / "ep02_main"
            short_dir = episodes_root / "ep02_short01_paradox"
            (parent_dir / "work").mkdir(parents=True)
            (short_dir / "work").mkdir(parents=True)

            (parent_dir / "work" / "fetch_manifest.json").write_text(
                json.dumps({"episode_id": "ep02_main", "assets": ["parent_hero.jpg"]}),
                encoding="utf-8",
            )
            (short_dir / "work" / "fetch_manifest.json").write_text(
                json.dumps({"episode_id": "ep02_short01_paradox", "assets": ["short_extra.jpg"]}),
                encoding="utf-8",
            )
            short_brief = BriefConfig(
                episode_id="ep02_short01_paradox",
                title="Short Paradox",
                topic="Short vertical breakdown of Barton Swing Aqueduct.",
                target_duration_minutes=0.75,
                era_context="Victorian 1894",
                search_era_keywords=["Barton Swing Aqueduct"],
                upload_target="youtube_shorts",
                canvas_format="portrait",
                companion_of="ep02_main",
            )
            allowed = MOD_02.load_episode_manifest_assets(short_dir, short_brief)
            self.assertEqual(allowed, {"parent_hero.jpg", "short_extra.jpg"})

    def test_01b_manifest_isolation_and_museum_filter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault_media = root / "vault" / "media"
            quarantine = root / "vault" / "quarantine"
            vault_media.mkdir(parents=True)
            ep_dir = root / "episodes" / "ep02_barton"
            (ep_dir / "work").mkdir(parents=True)

            _write_fake_image(vault_media, "wikimedia_bulla.jpg", "Wikimedia Commons", "Byzantine lead bulla seal")
            _write_fake_image(vault_media, "wikimedia_aqueduct.jpg", "Wikimedia Commons", "Barton Swing Aqueduct 1894")
            _write_fake_image(vault_media, "wikimedia_other_ep.jpg", "Wikimedia Commons", "Other Episode Coin")

            brief = BriefConfig(
                episode_id="ep02_barton",
                title="Barton Swing Aqueduct",
                topic="Victorian swinging aqueduct engineering.",
                target_duration_minutes=5.0,
                era_context="Victorian 1894",
                search_era_keywords=["Barton Swing Aqueduct"],
                style_preset_id="halal_mega_engineering",
                visual_guardrail_mode="objects_only",
            )
            (ep_dir / "brief.json").write_text(brief.model_dump_json(indent=2), encoding="utf-8")
            (ep_dir / "work" / "fetch_manifest.json").write_text(
                json.dumps({"episode_id": "ep02_barton", "assets": ["wikimedia_bulla.jpg", "wikimedia_aqueduct.jpg"]}),
                encoding="utf-8",
            )

            with (
                patch.object(MOD_01B, "VAULT_MEDIA_DIR", vault_media),
                patch.object(MOD_01B, "VAULT_QUARANTINE_DIR", quarantine),
            ):
                MOD_01B.run(ep_dir, force=True)

            self.assertFalse((vault_media / "wikimedia_bulla.jpg").exists())
            self.assertTrue((quarantine / "wikimedia_bulla.jpg").exists())
            self.assertTrue((vault_media / "wikimedia_aqueduct.jpg").exists())
            # Other episode asset was not in manifest, so 01b left it untouched
            self.assertTrue((vault_media / "wikimedia_other_ep.jpg").exists())

    def test_03_prelinger_anti_leader_card_min_start_10s(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vid_path = root / "archive_1947_test.mp4"
            vid_path.write_bytes(b"mp4")
            out_mp4 = root / "beat_001.mp4"

            task = MOD_03.BeatRenderTask(
                beat_index=1,
                n_frames=90,
                width=1920,
                height=1080,
                media_path=vid_path,
                media_type="video",
                camera_motion="static_hold",
                clip_start_sec=0.0,
                badge_png=None,
                lower_third_png=None,
                title_card_png=None,
                stat_callout_png=None,
                stat_start_s=0.0,
                stat_dur_s=0.0,
                color_grade_preset="none",
                out_mp4=out_mp4,
            )

            captured_cmd: list[str] = []

            def _fake_run(cmd, **kwargs):
                captured_cmd.extend(cmd)
                res = MagicMock()
                res.returncode = 0
                return res

            with (
                patch.object(MOD_03, "_probe_video_info", return_value=(35.0, 1050, 640, 480)),
                patch.object(MOD_03.subprocess, "run", side_effect=_fake_run),
            ):
                MOD_03._render_video_beat(task)

            ss_idx = captured_cmd.index("-ss")
            self.assertGreaterEqual(float(captured_cmd[ss_idx + 1]), 10.0)

    def test_01b_blocks_commercial_and_unrelated_railway_on_canal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault_media = root / "vault" / "media"
            quarantine = root / "vault" / "quarantine"
            vault_media.mkdir(parents=True)
            ep_dir = root / "episodes" / "ep02_barton"
            (ep_dir / "work").mkdir(parents=True)

            _write_fake_image(vault_media, "wikimedia_gardiner.jpg", "Wikimedia Commons", "Gardiner House c.1885")
            _write_fake_image(vault_media, "wikimedia_weiche.jpg", "Wikimedia Commons", "J42 671 Bf Schönefeld, Antrieb Weiche 3a-b")
            _write_fake_image(vault_media, "wikimedia_canal.jpg", "Wikimedia Commons", "Barton Swing Aqueduct 1894")

            brief = BriefConfig(
                episode_id="ep02_barton",
                title="Barton Swing Aqueduct",
                topic="Victorian swinging canal aqueduct engineering.",
                target_duration_minutes=5.0,
                era_context="Victorian 1894",
                search_era_keywords=["Barton Swing Aqueduct"],
                style_preset_id="halal_mega_engineering",
                visual_guardrail_mode="objects_only",
            )
            (ep_dir / "brief.json").write_text(brief.model_dump_json(indent=2), encoding="utf-8")
            (ep_dir / "work" / "fetch_manifest.json").write_text(
                json.dumps(
                    {
                        "episode_id": "ep02_barton",
                        "assets": ["wikimedia_gardiner.jpg", "wikimedia_weiche.jpg", "wikimedia_canal.jpg"],
                    }
                ),
                encoding="utf-8",
            )

            with (
                patch.object(MOD_01B, "VAULT_MEDIA_DIR", vault_media),
                patch.object(MOD_01B, "VAULT_QUARANTINE_DIR", quarantine),
            ):
                MOD_01B.run(ep_dir, force=True)

            self.assertFalse((vault_media / "wikimedia_gardiner.jpg").exists())
            self.assertFalse((vault_media / "wikimedia_weiche.jpg").exists())
            self.assertTrue((vault_media / "wikimedia_canal.jpg").exists())

    def test_02_no_consecutive_same_asset_and_svg_typo_fix(self) -> None:
        from src.remotion_renderer import validate_and_sanitize_svg

        bad_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 620">'
            '<g id="base"><rect x="10" y="10" width="100" height="20" fill="#1E293B"/></g>'
            '<g id="static_labels">'
            '<text x="20" y="60">WATT-SEALED TROUGH</text>'
            '<text x="20" y="90">UTILLOTINE GATE</text>'
            '<text x="20" y="120">SEIZING MECHANISM</text>'
            "</g></svg>"
        )
        cleaned = validate_and_sanitize_svg(bad_svg, [])
        self.assertIn("WATER-SEALED TROUGH", cleaned)
        self.assertIn("GUILLOTINE GATE", cleaned)
        self.assertIn("SEALING MECHANISM", cleaned)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault_media = root / "vault" / "media"
            vault_media.mkdir(parents=True)
            ep_dir = root / "episodes" / "ep02_no_consec"

            _write_fake_image(vault_media, "wikimedia_a.jpg", "Wikimedia Commons", "Barton Aqueduct A")
            _write_fake_image(vault_media, "wikimedia_b.jpg", "Wikimedia Commons", "Barton Aqueduct B")

            brief = BriefConfig(
                episode_id="ep02_no_consec",
                title="Barton Swing Aqueduct",
                topic="Victorian swinging aqueduct over Manchester Ship Canal.",
                target_duration_minutes=5.0,
                era_context="Victorian Britain 1894",
                search_era_keywords=["Barton Swing Aqueduct"],
                sources_enabled=["wikimedia", "wikimedia_video", "pexels"],
                visual_guardrail_mode="off",
                enable_motion_diagrams=False,
            )
            _setup_episode_files(ep_dir, brief, ["wikimedia_a.jpg", "wikimedia_b.jpg"])
            (ep_dir / "narasi.srt").write_text(
                "1\n00:00:00,000 --> 00:00:04,000\nFirst beat.\n\n"
                "2\n00:00:04,000 --> 00:00:08,000\nSecond beat.\n\n"
                "3\n00:00:08,000 --> 00:00:12,000\nThird beat.\n",
                encoding="utf-8",
            )

            def _fake_index(model, preprocess, device, force_reindex=False):
                emb = np.ones((512,), dtype=np.float32) / np.sqrt(512.0)
                items = []
                for fname in ["wikimedia_a.jpg", "wikimedia_b.jpg"]:
                    meta = AssetMetadata.model_validate_json(
                        (vault_media / f"{Path(fname).stem}.meta.json").read_text(encoding="utf-8")
                    )
                    items.append(
                        MOD_02.CandidateItem(
                            filename=fname,
                            media_type="image",
                            keyframe_sec=0.0,
                            embedding=emb.copy(),
                            meta=meta,
                        )
                    )
                return items, {"cache_hits": 2, "newly_indexed": 0, "total_vectors": 2}

            def _fake_tokenizer(texts):
                import torch

                return torch.ones((len(texts), 77), dtype=torch.long)

            with (
                patch.object(MOD_02, "VAULT_MEDIA_DIR", vault_media),
                patch.object(MOD_02, "USAGE_HISTORY_PATH", root / "vault" / "usage_history.json"),
                patch.object(MOD_02, "get_audio_duration", return_value=12.0),
                patch.object(MOD_02, "load_clip_model", return_value=(_FakeModel(), None, _fake_tokenizer, "cpu")),
                patch.object(MOD_02, "build_or_load_index", side_effect=_fake_index),
            ):
                MOD_02.run(ep_dir, force=True)

            plan = VisualPlan.model_validate_json((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))
            self.assertEqual(len(plan.beats), 3)
            for i in range(1, len(plan.beats)):
                self.assertNotEqual(plan.beats[i].asset_filename, plan.beats[i - 1].asset_filename)


if __name__ == "__main__":
    unittest.main()
