"""Unit tests for Patch S10.6 (Strict Zero-Repeat Scene Engine + Auto-Top-Up)."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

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


MOD_01A = _load_script("s01a_zr", "scripts/01a_fetch_assets.py")
MOD_01B = _load_script("s01b_zr", "scripts/01b_filter_assets.py")
MOD_02 = _load_script("s02_zr", "scripts/02_visual_matcher.py")


def _draw_distinct_image(path: Path, size: tuple[int, int], seed: int) -> None:
    im = Image.new("RGB", size, color=((seed * 37) % 255, (seed * 73) % 255, (seed * 19) % 255))
    draw = ImageDraw.Draw(im)
    for k in range(6):
        x0 = ((seed * 53 + k * 97) % max(10, size[0] - 80))
        y0 = ((seed * 29 + k * 61) % max(10, size[1] - 80))
        draw.rectangle([x0, y0, x0 + 70, y0 + 70], fill=((seed * 91 + k * 40) % 255, 200, 120))
    im.save(path)


def _save_meta(vault_media: Path, fname: str, mtype: str, title: str, dur: float | None = None, w: int = 1280, h: int = 720) -> None:
    meta = AssetMetadata(
        filename=fname,
        media_type=mtype,  # type: ignore[arg-type]
        title=title,
        source_name="Wikimedia Commons",
        creator="Tester",
        license="CC BY-SA 4.0",
        url="https://example.org",
        width=w,
        height=h,
        duration_sec=dur,
        keywords=["barton", "aqueduct", "canal"],
    )
    (vault_media / f"{Path(fname).stem}.meta.json").write_text(meta.model_dump_json(), encoding="utf-8")


class _FakeModel:
    def encode_text(self, tokens):
        import torch

        return torch.ones((len(tokens), 512), dtype=torch.float32)


def _fake_tokenizer(texts):
    import torch

    return torch.ones((len(texts), 77), dtype=torch.long)


class TestZeroRepeatS106(unittest.TestCase):
    def test_schema_defaults_strict_unique_scenes_true(self) -> None:
        b = BriefConfig(
            episode_id="ep_old",
            title="Legacy Brief",
            topic="Victorian aqueduct engineering.",
            target_duration_minutes=5.0,
            era_context="Victorian 1894",
            search_era_keywords=["Barton Swing Aqueduct"],
        )
        self.assertTrue(b.strict_unique_scenes)
        self.assertTrue(b.allow_distinct_video_segments)

    def test_01b_dhash_deduplication_keeps_higher_res(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault_media = root / "vault" / "media"
            quarantine = root / "vault" / "quarantine"
            vault_media.mkdir(parents=True)
            ep_dir = root / "episodes" / "ep02_dup"
            (ep_dir / "work").mkdir(parents=True)

            # Two different filenames with identical visual content (one higher res)
            low_img = vault_media / "wikimedia_dup_low.jpg"
            high_img = vault_media / "wikimedia_dup_high.jpg"
            uniq_img = vault_media / "wikimedia_unique.jpg"
            _draw_distinct_image(high_img, (1600, 900), seed=7)
            Image.open(high_img).resize((960, 540)).save(low_img)
            _draw_distinct_image(uniq_img, (1280, 720), seed=99)

            _save_meta(vault_media, "wikimedia_dup_low.jpg", "image", "Bridge A", w=960, h=540)
            _save_meta(vault_media, "wikimedia_dup_high.jpg", "image", "Bridge A HD", w=1600, h=900)
            _save_meta(vault_media, "wikimedia_unique.jpg", "image", "Bridge B", w=1280, h=720)

            (ep_dir / "work" / "fetch_manifest.json").write_text(
                json.dumps(
                    {
                        "episode_id": "ep02_dup",
                        "assets": ["wikimedia_dup_low.jpg", "wikimedia_dup_high.jpg", "wikimedia_unique.jpg"],
                    }
                ),
                encoding="utf-8",
            )

            with (
                patch.object(MOD_01B, "VAULT_MEDIA_DIR", vault_media),
                patch.object(MOD_01B, "VAULT_QUARANTINE_DIR", quarantine),
            ):
                MOD_01B.run(ep_dir, force=True)

            self.assertFalse(low_img.exists())
            self.assertTrue((quarantine / "wikimedia_dup_low.jpg").exists())
            self.assertTrue(high_img.exists())
            self.assertTrue(uniq_img.exists())

    def test_02_zero_photo_duplicates_and_non_overlapping_video_segments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault_media = root / "vault" / "media"
            vault_media.mkdir(parents=True)
            ep_dir = root / "episodes" / "ep02_zr"
            (ep_dir / "work").mkdir(parents=True)

            # 4 unique photos + 1 long 45s video for 6 beats (4 photos + 2 non-overlapping segments of video)
            assets = ["wikimedia_p1.jpg", "wikimedia_p2.jpg", "wikimedia_p3.jpg", "wikimedia_p4.jpg", "wikivid_long.mp4"]
            for i, p in enumerate(assets[:4], start=1):
                _draw_distinct_image(vault_media / p, (1280, 720), seed=i * 11)
                _save_meta(vault_media, p, "image", f"Barton Photo {i}")
            (vault_media / "wikivid_long.mp4").write_bytes(b"mp4")
            _save_meta(vault_media, "wikivid_long.mp4", "video", "Barton Long Clip", dur=45.0)

            brief = BriefConfig(
                episode_id="ep02_zr",
                title="Barton Swing Aqueduct",
                topic="Victorian aqueduct engineering.",
                target_duration_minutes=1.0,
                era_context="Victorian 1894",
                search_era_keywords=["Barton Swing Aqueduct"],
                sources_enabled=["wikimedia", "wikimedia_video"],
                visual_guardrail_mode="off",
                enable_motion_diagrams=False,
                strict_unique_scenes=True,
                allow_distinct_video_segments=True,
            )
            (ep_dir / "brief.json").write_text(brief.model_dump_json(indent=2), encoding="utf-8")
            (ep_dir / "vo.wav").write_bytes(b"RIFF")
            (ep_dir / "narasi.srt").write_text(
                "\n\n".join(
                    f"{i}\n00:00:{(i-1)*4:02d},000 --> 00:00:{i*4:02d},000\nBeat {i} narration."
                    for i in range(1, 7)
                ),
                encoding="utf-8",
            )
            (ep_dir / "outline.json").write_text(
                OutlineData(
                    episode_id="ep02_zr",
                    title=brief.title,
                    total_target_words=100,
                    chapters=[
                        ChapterOutline(
                            chapter_number=1,
                            title="Ch1",
                            summary="Barton aqueduct mechanism.",
                            target_words=100,
                            visual_keywords=["barton", "aqueduct", "canal"],
                        )
                    ],
                ).model_dump_json(indent=2),
                encoding="utf-8",
            )
            (ep_dir / "work" / "fetch_manifest.json").write_text(
                json.dumps({"episode_id": "ep02_zr", "assets": assets}),
                encoding="utf-8",
            )

            def _fake_index(model, preprocess, device, force_reindex=False):
                emb = np.ones((512,), dtype=np.float32) / np.sqrt(512.0)
                items = []
                for fname in assets:
                    meta = AssetMetadata.model_validate_json(
                        (vault_media / f"{Path(fname).stem}.meta.json").read_text(encoding="utf-8")
                    )
                    items.append(
                        MOD_02.CandidateItem(
                            filename=fname,
                            media_type=meta.media_type,
                            keyframe_sec=0.0,
                            embedding=emb.copy(),
                            meta=meta,
                        )
                    )
                return items, {"cache_hits": 5, "newly_indexed": 0, "total_vectors": 5}

            with (
                patch.object(MOD_02, "VAULT_MEDIA_DIR", vault_media),
                patch.object(MOD_02, "USAGE_HISTORY_PATH", root / "vault" / "usage_history.json"),
                patch.object(MOD_02, "get_audio_duration", return_value=24.0),
                patch.object(MOD_02, "load_clip_model", return_value=(_FakeModel(), None, _fake_tokenizer, "cpu")),
                patch.object(MOD_02, "build_or_load_index", side_effect=_fake_index),
            ):
                MOD_02.run(ep_dir, force=True)

            plan = VisualPlan.model_validate_json((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))
            img_beats = [b.asset_filename for b in plan.beats if b.media_type == "image"]
            self.assertEqual(len(img_beats), len(set(img_beats)))

            vid_beats = [b for b in plan.beats if b.asset_filename == "wikivid_long.mp4"]
            self.assertEqual(len(vid_beats), 2)
            for vb in vid_beats:
                self.assertIsNotNone(vb.trim_start)
                self.assertIsNotNone(vb.trim_end)
            gap = abs(vid_beats[1].trim_start - vid_beats[0].trim_start)  # type: ignore[operator]
            self.assertGreaterEqual(gap, 15.0)

    def test_01a_auto_top_up_triggers_when_round1_insufficient(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault_media = root / "vault" / "media"
            vault_media.mkdir(parents=True)
            ep_dir = root / "episodes" / "ep02_topup"
            ep_dir.mkdir(parents=True)

            brief = BriefConfig(
                episode_id="ep02_topup",
                title="Barton Swing Aqueduct",
                topic="Victorian swinging aqueduct engineering.",
                target_duration_minutes=8.0,
                era_context="Victorian 1894",
                search_era_keywords=["Barton Swing Aqueduct"],
                sources_enabled=["wikimedia", "wikimedia_video"],
                enable_motion_diagrams=True,
                motion_diagram_ratio=0.35,
            )
            (ep_dir / "brief.json").write_text(brief.model_dump_json(indent=2), encoding="utf-8")
            (ep_dir / "outline.json").write_text(
                OutlineData(
                    episode_id="ep02_topup",
                    title=brief.title,
                    total_target_words=1000,
                    chapters=[
                        ChapterOutline(
                            chapter_number=1,
                            title="Ch1",
                            summary="Barton aqueduct.",
                            target_words=1000,
                            visual_keywords=["barton", "aqueduct", "canal"],
                        )
                    ],
                ).model_dump_json(indent=2),
                encoding="utf-8",
            )

            seen_queries: list[str] = []

            def _fake_wm_img(query, out_dir, limit=5, force=False):
                seen_queries.append(query)
                idx = len(seen_queries)
                p = out_dir / f"wikimedia_q{idx}.jpg"
                _draw_distinct_image(p, (1280, 720), seed=idx)
                _save_meta(out_dir, p.name, "image", f"Title {idx}")
                return [p]

            with (
                patch.object(MOD_01A, "VAULT_MEDIA_DIR", vault_media),
                patch.object(MOD_01A, "fetch_wikimedia_images", side_effect=_fake_wm_img),
                patch.object(MOD_01A, "fetch_wikimedia_videos", return_value=[]),
                patch.object(MOD_01A.time, "sleep"),
            ):
                MOD_01A.run(ep_dir, force=True)

            manifest = json.loads((ep_dir / "work" / "fetch_manifest.json").read_text(encoding="utf-8"))
            self.assertGreater(len(seen_queries), 4)
            self.assertIn("swing bridge", seen_queries)
            self.assertGreater(manifest["total"], 10)

    def test_01b_blocks_mangle_wringer_laundry_sink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault_media = Path(tmp) / "vault" / "media"
            vault_media.mkdir(parents=True)
            img = vault_media / "wikimedia_mangle.jpg"
            _draw_distinct_image(img, (1280, 720), seed=12)
            _save_meta(vault_media, img.name, "image", "Antique wooden laundry wringer and mangle")
            term = MOD_01B._has_museum_non_engineering_term(img, is_waterway_topic=True)
            self.assertIsNotNone(term)

    def test_svg_validator_unwraps_transform_and_rejects_offcenter_pivot(self) -> None:
        from src.remotion_renderer import validate_and_sanitize_svg

        # Concentric trough with raw transform attribute should be unwrapped cleanly
        good_svg = (
            '<svg viewBox="0 0 1200 620">'
            '<g id="pivot_ring"><circle cx="600" cy="310" r="60" /></g>'
            '<g id="rotating_trough" transform="translate(600, 310)">'
            '<rect x="-200" y="-40" width="400" height="80" />'
            '</g>'
            '</svg>'
        )
        tracks = [{"targetId": "rotating_trough", "property": "rotate", "from": 0, "to": 90}]
        cleaned = validate_and_sanitize_svg(good_svg, tracks)
        self.assertNotIn('<g id="rotating_trough" transform=', cleaned)
        self.assertIn('<g transform="translate(600, 310)">', cleaned)

        # Off-center trough (> 20px from pivot_ring 600,310) must be rejected
        bad_svg = (
            '<svg viewBox="0 0 1200 620">'
            '<g id="pivot_ring"><circle cx="600" cy="310" r="60" /></g>'
            '<g id="rotating_trough">'
            '<rect x="100" y="100" width="200" height="60" />'
            '</g>'
            '</svg>'
        )
        with self.assertRaises(ValueError):
            validate_and_sanitize_svg(bad_svg, tracks)

    def test_01b_blocks_wikivid_non_civil_and_roman_domains(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault_media = Path(tmp) / "vault" / "media"
            vault_media.mkdir(parents=True)
            for fname, title in [
                ("wikivid_segovia.mp4", "Acueducto de Segovia en 2016.webm"),
                ("wikivid_eso.mp4", "Artist's impression of black hole (ESO 1004c)"),
                ("wikivid_mol.mp4", "An-electrostatic-mechanism-for-Ca2+-molecule"),
                ("wikivid_ruta.mp4", "Itinerari de l'aigua.ogv"),
                ("wikimedia_sr.jpg", "SanRafaelMuseum52"),
            ]:
                p = vault_media / fname
                p.write_bytes(b"dummy")
                _save_meta(vault_media, fname, "video" if fname.endswith(".mp4") else "image", title)
                term = MOD_01B._has_museum_non_engineering_term(p, is_waterway_topic=True, is_roman_topic=False)
                self.assertIsNotNone(term, f"Expected {fname} ({title}) to be blocked")


if __name__ == "__main__":
    unittest.main()
