"""Unit tests for --low-cpu mode and documentary storytelling / editorial motion craft upgrades."""

from __future__ import annotations

import copy
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.editorial_router import choose_cutaway_motion, render_cutaway_pan_clip
from src.ffmpeg_utils import (
    _cpu_spec,
    clear_encoder_cache,
    ffmpeg_low_cpu_args,
    inject_ffmpeg_low_cpu_args,
    is_low_cpu_mode,
    subprocess_low_cpu_kwargs,
)
from src.schemas import EditorialScriptPackage
from tests.test_scale_mechanics_editorial import _sample_editorial_package_dict


def _load_mod(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, PROJECT_ROOT / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestLowCpuAndEditorialCraft(unittest.TestCase):
    def test_low_cpu_ffmpeg_helpers_and_cpu_spec(self) -> None:
        clear_encoder_cache()
        with patch.dict(os.environ, {"VIDEOGEN_LOW_CPU": "1"}, clear=False):
            self.assertTrue(is_low_cpu_mode())
            self.assertEqual(
                ffmpeg_low_cpu_args(),
                ["-threads", "2", "-filter_threads", "2", "-filter_complex_threads", "2"],
            )
            injected = inject_ffmpeg_low_cpu_args(["ffmpeg", "-y", "-i", "in.mp4", "out.mp4"])
            self.assertEqual(
                injected[:6],
                ["ffmpeg", "-y", "-threads", "2", "-filter_threads", "2"],
            )
            self.assertIn("-threads", _cpu_spec(draft=False)["encode_args"])
            idx = _cpu_spec(draft=False)["encode_args"].index("-threads")
            self.assertEqual(_cpu_spec(draft=False)["encode_args"][idx + 1], "2")
            sp_kw = subprocess_low_cpu_kwargs()
            if sys.platform == "win32" and hasattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS"):
                self.assertEqual(sp_kw.get("creationflags"), subprocess.BELOW_NORMAL_PRIORITY_CLASS)

        with patch.dict(os.environ, {"VIDEOGEN_LOW_CPU": "0"}, clear=False):
            self.assertFalse(is_low_cpu_mode())
            self.assertEqual(ffmpeg_low_cpu_args(), [])
            idx = _cpu_spec(draft=False)["encode_args"].index("-threads")
            self.assertEqual(_cpu_spec(draft=False)["encode_args"][idx + 1], "0")

    def test_03_resolve_max_workers_respects_low_cpu(self) -> None:
        mod_03 = _load_mod("mod_03_lowcpu", "scripts/03_compose_beats.py")
        env = {k: v for k, v in os.environ.items() if k != "VIDEOGEN_WORKERS"}
        env["VIDEOGEN_LOW_CPU"] = "1"
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(mod_03._resolve_max_workers(), 1)

    def test_choose_cutaway_motion_avoids_consecutive_repeat(self) -> None:
        m1 = choose_cutaway_motion("Top machine room sheave")
        self.assertEqual(m1, "pan_top")
        m2 = choose_cutaway_motion("Top roof pulley", prev_motion=m1)
        self.assertNotEqual(m2, m1)

    def test_tall_cutaway_vertical_pan_renders_clean_mp4_in_low_cpu(self) -> None:
        clear_encoder_cache()
        with tempfile.TemporaryDirectory() as tmp:
            tall_png = Path(tmp) / "master_cutaway.png"
            out_mp4 = Path(tmp) / "cutaway_out.mp4"
            Image.new("RGB", (720, 1280), (24, 30, 42)).save(tall_png)
            with patch.dict(os.environ, {"VIDEOGEN_LOW_CPU": "1"}, clear=False):
                res = render_cutaway_pan_clip(
                    image_path=tall_png,
                    out_mp4=out_mp4,
                    duration_sec=1.0,
                    width=1280,
                    height=720,
                    motion="pan_bottom",
                    fps=30,
                    encoder="cpu",
                    draft=True,
                )
            self.assertTrue(res.exists())
            self.assertGreater(res.stat().st_size, 5000)

    def test_editorial_storytelling_prompt_and_validator_craft_checks(self) -> None:
        mod_00a = _load_mod("mod_00a_craft", "scripts/00a_generate_script.py")
        self.assertIn("Analogy-First Explanations", mod_00a.SCALE_MECHANICS_EDITORIAL_PROMPT_TEMPLATE)
        self.assertIn("Conversational Spoken Rhythm", mod_00a.SCALE_MECHANICS_EDITORIAL_PROMPT_TEMPLATE)

        # Clean baseline stays 100% valid
        base_dict = _sample_editorial_package_dict()
        self.assertEqual(mod_00a.validate_editorial_package(EditorialScriptPackage.model_validate(base_dict)), [])

        # Dense textbook prose (>24 words/sentence) is flagged
        dense_dict = copy.deepcopy(base_dict)
        for seg in dense_dict["long_form"]["segments"]:
            seg["narration"] = (
                "The structural traction elevator system is engineered to utilize multiple redundant "
                "braided steel suspension cables operating continuously across grooved drive sheaves "
                "while maintaining strict vertical alignment along precision machined guide rails "
                "without interruption."
            )
        errs_dense = mod_00a.validate_editorial_package(EditorialScriptPackage.model_validate(dense_dict))
        self.assertTrue(any("average sentence length" in e for e in errs_dense), errs_dense)

        # 5+ consecutive identical visual_type is flagged as visual monotony
        mono_dict = copy.deepcopy(base_dict)
        for seg in mono_dict["long_form"]["segments"][4:9]:
            seg["visual_type"] = "stock_broll"
        errs_mono = mod_00a.validate_editorial_package(EditorialScriptPackage.model_validate(mono_dict))
        self.assertTrue(any("Visual monotony" in e for e in errs_mono), errs_mono)

    def test_02b_rejects_duplicate_master_cutaway_when_pool_sufficient(self) -> None:
        import json as _json
        from src.schemas import BriefConfig, VisualBeat, VisualPlan

        mod_02b = _load_mod("mod_02b_cut", "scripts/02b_validate_plan.py")
        with tempfile.TemporaryDirectory() as tmp:
            ep_dir = Path(tmp) / "ep_cut_dup"
            (ep_dir / "work" / "media").mkdir(parents=True)
            (ep_dir / "assets" / "cutaway").mkdir(parents=True)
            cut_png = ep_dir / "assets" / "cutaway" / "master_cutaway.png"
            Image.new("RGB", (720, 1280), (10, 15, 20)).save(cut_png)
            for idx in range(3):
                Image.new("RGB", (640, 360), (20, 30, 40)).save(ep_dir / "work" / "media" / f"s{idx}.jpg")

            brief = BriefConfig(
                episode_id="ep_cut_dup",
                title="Cutaway Unique Test",
                topic="Elevators",
                era_context="1853-present",
                search_era_keywords=["elevator"],
                narrative_style="scale_mechanics_editorial",
                strict_unique_scenes=True,
            )
            (ep_dir / "brief.json").write_text(brief.model_dump_json(indent=2), encoding="utf-8")
            (ep_dir / "work" / "approved_assets.json").write_text(
                _json.dumps({"episode_id": "ep_cut_dup", "assets": ["s0.jpg", "s1.jpg", "s2.jpg"]}),
                encoding="utf-8",
            )
            plan = VisualPlan(
                episode_id="ep_cut_dup",
                total_duration_sec=8.0,
                beats=[
                    VisualBeat(
                        beat_index=1,
                        chapter_number=1,
                        start_sec=0.0,
                        end_sec=4.0,
                        duration_sec=4.0,
                        narration_text="First cutaway",
                        asset_filename="master_cutaway.png",
                        editorial_asset_path=str(cut_png),
                        similarity_score=0.9,
                        media_type="image",
                        asset_type="image",
                        visual_type="cutaway_pan",
                    ),
                    VisualBeat(
                        beat_index=2,
                        chapter_number=1,
                        start_sec=4.0,
                        end_sec=8.0,
                        duration_sec=4.0,
                        narration_text="Second cutaway",
                        asset_filename="master_cutaway.png",
                        editorial_asset_path=str(cut_png),
                        similarity_score=0.9,
                        media_type="image",
                        asset_type="image",
                        visual_type="cutaway_pan",
                    ),
                ],
            )
            (ep_dir / "visual_plan.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")
            with self.assertRaises(RuntimeError):
                mod_02b.run(ep_dir, force=True)

    def test_extract_editorial_visual_queries_strips_camera_filler(self) -> None:
        from types import SimpleNamespace

        mod_01a = _load_mod("mod_01a_vq", "scripts/01a_fetch_assets.py")
        outline = SimpleNamespace(
            editorial_segments=[
                SimpleNamespace(
                    segment_id="S01",
                    chapter=1,
                    beat_role="mechanism",
                    visual_type="stock_broll",
                    visual_direction="Slow cinematic close-up pan showing braided steel cables and grooved pulley",
                ),
                SimpleNamespace(
                    segment_id="S02",
                    chapter=1,
                    beat_role="mechanism",
                    visual_type="cutaway_pan",
                    visual_direction="Ignored cutaway direction",
                ),
            ]
        )
        queries = mod_01a.extract_editorial_visual_queries(outline)
        self.assertEqual(len(queries), 1)
        self.assertIn("braided", queries[0].lower())
        self.assertIn("cables", queries[0].lower())
        self.assertNotIn("cinematic", queries[0].lower())

    def test_perceptual_dedup_sweep_swaps_near_identical_images(self) -> None:
        import numpy as np
        from src.schemas import AssetMetadata, VisualBeat, VisualPlan

        mod_02 = _load_mod("mod_02_dhash", "scripts/02_visual_matcher.py")
        with tempfile.TemporaryDirectory() as tmp:
            media_dir = Path(tmp)
            # img_a and img_b have identical gradient -> dHash == 0
            grad = np.tile(np.linspace(20, 230, 128, dtype=np.uint8), (96, 1))
            Image.fromarray(grad, mode="L").convert("RGB").save(media_dir / "img_a.jpg")
            Image.fromarray(grad, mode="L").convert("RGB").save(media_dir / "img_b.jpg")
            # img_c has opposite gradient + checkerboard -> distinct dHash
            alt = np.tile(np.linspace(230, 20, 128, dtype=np.uint8), (96, 1))
            alt[::2, ::2] = 255
            Image.fromarray(alt, mode="L").convert("RGB").save(media_dir / "img_c.jpg")

            cands = [
                mod_02.CandidateItem(
                    filename="img_c.jpg",
                    media_type="image",
                    meta=AssetMetadata(
                        filename="img_c.jpg",
                        title="Distinct gear",
                        url="https://example.com/c.jpg",
                        source_name="Wikimedia",
                        license="Public Domain",
                        media_type="image",
                        width=128,
                        height=96,
                    ),
                    keyframe_sec=0.0,
                    embedding=None,
                )
            ]
            plan = VisualPlan(
                episode_id="ep_dh",
                total_duration_sec=8.0,
                beats=[
                    VisualBeat(
                        beat_index=1,
                        chapter_number=1,
                        start_sec=0.0,
                        end_sec=4.0,
                        duration_sec=4.0,
                        narration_text="First",
                        asset_filename="img_a.jpg",
                        similarity_score=0.9,
                        media_type="image",
                        asset_type="image",
                        visual_type="stock_broll",
                    ),
                    VisualBeat(
                        beat_index=2,
                        chapter_number=1,
                        start_sec=4.0,
                        end_sec=8.0,
                        duration_sec=4.0,
                        narration_text="Second",
                        asset_filename="img_b.jpg",
                        similarity_score=0.9,
                        media_type="image",
                        asset_type="image",
                        visual_type="stock_broll",
                    ),
                ],
            )
            swapped = mod_02.apply_perceptual_dedup_sweep(plan, media_dir, cands)
            self.assertEqual(swapped, 1)
            self.assertEqual(plan.beats[1].asset_filename, "img_c.jpg")

    def test_02b_rejects_non_consecutive_duplicate_minimal_hud_stat(self) -> None:
        import json as _json
        from src.schemas import BriefConfig, VisualBeat, VisualPlan

        mod_02b = _load_mod("mod_02b_hud", "scripts/02b_validate_plan.py")
        with tempfile.TemporaryDirectory() as tmp:
            ep_dir = Path(tmp) / "ep_hud_dup"
            (ep_dir / "work" / "media").mkdir(parents=True)
            for idx in range(3):
                Image.new("RGB", (640, 360), (20, 30, 40)).save(ep_dir / "work" / "media" / f"s{idx}.jpg")
            brief = BriefConfig(
                episode_id="ep_hud_dup",
                title="HUD Dup Test",
                topic="Elevators",
                era_context="1853-present",
                search_era_keywords=["elevator"],
                narrative_style="scale_mechanics_editorial",
                strict_unique_scenes=True,
            )
            (ep_dir / "brief.json").write_text(brief.model_dump_json(indent=2), encoding="utf-8")
            (ep_dir / "work" / "approved_assets.json").write_text(
                _json.dumps({"episode_id": "ep_hud_dup", "assets": ["s0.jpg", "s1.jpg", "s2.jpg"]}),
                encoding="utf-8",
            )
            plan = VisualPlan(
                episode_id="ep_hud_dup",
                total_duration_sec=12.0,
                beats=[
                    VisualBeat(
                        beat_index=1,
                        chapter_number=1,
                        start_sec=0.0,
                        end_sec=4.0,
                        duration_sec=4.0,
                        narration_text="First",
                        asset_filename="s0.jpg",
                        similarity_score=0.9,
                        media_type="image",
                        asset_type="image",
                        visual_type="minimal_hud_stat",
                        hud_text="NO POWER LOCK",
                    ),
                    VisualBeat(
                        beat_index=2,
                        chapter_number=1,
                        start_sec=4.0,
                        end_sec=8.0,
                        duration_sec=4.0,
                        narration_text="Middle",
                        asset_filename="s1.jpg",
                        similarity_score=0.9,
                        media_type="image",
                        asset_type="image",
                        visual_type="stock_broll",
                    ),
                    VisualBeat(
                        beat_index=3,
                        chapter_number=1,
                        start_sec=8.0,
                        end_sec=12.0,
                        duration_sec=4.0,
                        narration_text="Repeat HUD",
                        asset_filename="s2.jpg",
                        similarity_score=0.9,
                        media_type="image",
                        asset_type="image",
                        visual_type="minimal_hud_stat",
                        hud_text="NO POWER LOCK",
                    ),
                ],
            )
            (ep_dir / "visual_plan.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")
            with self.assertRaises(RuntimeError):
                mod_02b.run(ep_dir, force=True)

    def test_vision_qc_prompt_includes_visual_direction(self) -> None:
        from src.schemas import BriefConfig, VisualBeat
        from src.vision_qc import evaluate_contact_sheet_with_gemini

        brief = BriefConfig(
            episode_id="ep_vqc_dir",
            title="Skyscraper Elevators",
            topic="Elevator safety brakes",
            era_context="1853-present",
            search_era_keywords=["elevator"],
        )
        beat = VisualBeat(
            beat_index=1,
            chapter_number=1,
            start_sec=0.0,
            end_sec=4.0,
            duration_sec=4.0,
            narration_text="Steel jaws clamp onto the rail.",
            asset_filename="a.jpg",
            similarity_score=0.9,
            media_type="image",
            asset_type="image",
            visual_direction="Macro shot of steel wedge jaws gripping vertical elevator rail",
        )
        captured_prompts: list[str] = []

        def _fake_caller(prompt: str, sheet_bytes: bytes) -> str:
            captured_prompts.append(prompt)
            return '[{"beat_index": 1, "status": "pass", "reason": "ok", "issue_type": "ok"}]'

        evaluate_contact_sheet_with_gemini(b"img", [beat], brief, vision_caller=_fake_caller)
        self.assertEqual(len(captured_prompts), 1)
        self.assertIn("Macro shot of steel wedge jaws", captured_prompts[0])

    def test_render_hook_headline_png_renders_clean_1080x1920(self) -> None:
        from src.overlay_builder import render_hook_headline_png

        with tempfile.TemporaryDirectory() as tmp:
            out_png = Path(tmp) / "hook.png"
            render_hook_headline_png("WHY ELEVATORS FALL UP", out_png, canvas_size=(1080, 1920))
            self.assertTrue(out_png.exists())
            with Image.open(out_png) as im:
                self.assertEqual(im.size, (1080, 1920))
                self.assertEqual(im.mode, "RGBA")


if __name__ == "__main__":
    unittest.main()
