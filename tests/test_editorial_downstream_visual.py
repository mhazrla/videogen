"""Unit tests for Scale & Mechanics Editorial downstream visual, audio, and CapCut pipeline."""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.audio_mastering import build_3layer_audio_master
from src.capcut_exporter import export_capcut_draft
from src.editorial_router import (
    choose_cutaway_motion,
    clamp_hud_text,
    is_editorial_mode,
    resolve_sfx_cue_file,
    write_manual_assets_manifest,
)
from src.schemas import AssetMetadata, BriefConfig, VisualBeat, VisualPlan

stage_00a = importlib.import_module("scripts.00a_generate_script")
stage_02 = importlib.import_module("scripts.02_visual_matcher")
stage_02b = importlib.import_module("scripts.02b_validate_plan")
stage_03 = importlib.import_module("scripts.03_compose_beats")


def _write_dummy_wav(path: Path, dur_sec: float = 4.0, sr: int = 48000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(sr * dur_sec)
    t = np.linspace(0.0, dur_sec, n, endpoint=False, dtype=np.float32)
    sig = (0.15 * np.sin(2.0 * np.pi * 220.0 * t) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(sig.tobytes())


def _write_dummy_srt(path: Path, lines: list[tuple[str, str, str]]) -> None:
    blocks: list[str] = []
    for idx, (st, en, txt) in enumerate(lines, start=1):
        blocks.append(f"{idx}\n{st} --> {en}\n{txt}\n")
    path.write_text("\n".join(blocks), encoding="utf-8")


def _write_dummy_image_with_meta(media_dir: Path, filename: str, ep_id: str) -> None:
    media_dir.mkdir(parents=True, exist_ok=True)
    img_path = media_dir / filename
    Image.new("RGB", (1280, 720), (32, 48, 72)).save(img_path)
    meta = AssetMetadata(
        filename=filename,
        media_type="image",
        title="Escalator step chain mechanism",
        source_name="Wikimedia Commons",
        license="CC BY-SA 4.0",
        url="https://commons.wikimedia.org/wiki/File:Test.jpg",
        width=1280,
        height=720,
        keywords=["escalator", "step", "chain", "engineering"],
        source_episodes=[ep_id],
    )
    img_path.with_suffix(".meta.json").write_text(meta.model_dump_json(indent=2), encoding="utf-8")


def _probe_video(mp4_path: Path) -> tuple[int, int, float]:
    res = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height:format=duration",
            "-of",
            "json",
            str(mp4_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(res.stdout)
    st = info["streams"][0]
    dur = float(info["format"]["duration"])
    return int(st["width"]), int(st["height"]), dur


class TestEditorialDownstreamVisual(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_00a_self_heal_retries_and_outline_metadata(self) -> None:
        from tests.test_scale_mechanics_editorial import _sample_editorial_package_dict

        bad = _sample_editorial_package_dict()
        bad["long_form"]["segments"][4]["narration"] += " Notice the hydraulic accumulator."
        good = _sample_editorial_package_dict()

        brief = BriefConfig(
            episode_id="ep_ed_retry",
            title="Swinging River",
            topic="How a 1,450-ton iron canal swings sideways",
            era_context="1890s Manchester",
            search_era_keywords=["Barton Swing Aqueduct"],
            narrative_style="scale_mechanics_editorial",
        )

        # Retry succeeds on 2nd attempt after feedback
        fake_llm = MagicMock()
        fake_llm.generate.side_effect = [json.dumps(bad), json.dumps(good)]
        pkg = stage_00a.generate_scale_mechanics_package(fake_llm, brief, max_retries=2)
        self.assertEqual(fake_llm.generate.call_count, 2)
        retry_prompt = fake_llm.generate.call_args_list[1].kwargs["prompt"]
        self.assertIn("CRITICAL REPAIR REQUIRED", retry_prompt)

        outline = stage_00a.editorial_package_to_outline(brief, pkg)
        self.assertTrue(outline.editorial_mode)
        self.assertTrue(outline.disable_remotion_diagrams)
        self.assertGreaterEqual(len(outline.editorial_segments), 6)
        self.assertEqual(outline.editorial_segments[0].segment_id, "S01")
        self.assertEqual(outline.editorial_segments[0].visual_type, "hero_clip")

        # Exhausting max_retries=2 raises ValueError
        fake_llm_fail = MagicMock()
        fake_llm_fail.generate.return_value = json.dumps(bad)
        with self.assertRaises(ValueError):
            stage_00a.generate_scale_mechanics_package(fake_llm_fail, brief, max_retries=2)
        self.assertEqual(fake_llm_fail.generate.call_count, 3)

    def test_remotion_hard_disabled_for_editorial_and_active_for_4act(self) -> None:
        from tests.test_scale_mechanics_editorial import _sample_editorial_package_dict

        ep_ed = self.tmp_dir / "ep_ed_matcher"
        ep_ed.mkdir(parents=True, exist_ok=True)
        brief_ed = BriefConfig(
            episode_id="ep_ed_matcher",
            title="Swinging River",
            topic="How a 1,450-ton iron canal swings sideways",
            era_context="1890s Manchester",
            search_era_keywords=["Barton Swing Aqueduct", "canal", "steel rollers"],
            narrative_style="scale_mechanics_editorial",
            enable_motion_diagrams=True,
            enable_vision_qc=False,
            visual_guardrail_mode="off",
            sources_enabled=["wikimedia"],
        )
        (ep_ed / "brief.json").write_text(brief_ed.model_dump_json(indent=2), encoding="utf-8")

        pkg = stage_00a.EditorialScriptPackage.model_validate(_sample_editorial_package_dict())
        outline_ed = stage_00a.editorial_package_to_outline(brief_ed, pkg)
        (ep_ed / "outline.json").write_text(outline_ed.model_dump_json(indent=2), encoding="utf-8")
        _write_dummy_wav(ep_ed / "vo.wav", dur_sec=13.5)
        _write_dummy_srt(
            ep_ed / "narasi.srt",
            [
                ("00:00:00,000", "00:00:04,500", "Picture a 1,450-ton steel trough packed with water swinging sideways."),
                ("00:00:04,500", "00:00:09,000", "That is roughly the weight of 900 family cars spinning on a single ring."),
                ("00:00:09,000", "00:00:13,500", "Sixty-four tapered steel rollers carry the entire diving-board beam."),
            ],
        )

        media_dir = ep_ed / "work" / "media"
        for i in range(1, 5):
            _write_dummy_image_with_meta(media_dir, f"wikimedia_test_{i}.jpg", "ep_ed_matcher")
        (ep_ed / "work" / "fetch_manifest.json").write_text(
            json.dumps({"episode_id": "ep_ed_matcher", "assets": [f"wikimedia_test_{i}.jpg" for i in range(1, 5)]}),
            encoding="utf-8",
        )
        (ep_ed / "work" / "approved_assets.json").write_text(
            json.dumps({"assets": [f"wikimedia_test_{i}.jpg" for i in range(1, 5)]}),
            encoding="utf-8",
        )

        def _make_fake_index(target_dir: Path, filenames: list[str]):
            def _fake_index(*args, **kwargs):
                emb = np.ones((512,), dtype=np.float32) / np.sqrt(512.0)
                items = []
                for fname in filenames:
                    meta = AssetMetadata.model_validate_json(
                        (target_dir / f"{Path(fname).stem}.meta.json").read_text(encoding="utf-8")
                    )
                    items.append(
                        stage_02.CandidateItem(
                            filename=fname,
                            media_type="image",
                            keyframe_sec=0.0,
                            embedding=emb.copy(),
                            meta=meta,
                        )
                    )
                return items, {"cache_hits": len(items), "newly_indexed": 0, "total_vectors": len(items)}

            return _fake_index

        with (
            patch.dict("os.environ", {"VIDEOGEN_SKIP_CLIP": "1"}),
            patch.object(stage_02, "VAULT_MEDIA_DIR", media_dir),
            patch.object(stage_02, "USAGE_HISTORY_PATH", self.tmp_dir / "usage_history.json"),
            patch.object(stage_02, "CLIP_CACHE_PATH", self.tmp_dir / "clip_cache.npz"),
            patch.object(
                stage_02,
                "build_or_load_index",
                side_effect=_make_fake_index(media_dir, [f"wikimedia_test_{i}.jpg" for i in range(1, 5)]),
            ),
            patch.object(stage_02, "select_diagram_beats") as mock_select_diag,
            patch.object(stage_02, "generate_diagram_spec") as mock_gen_spec,
        ):
            stage_02.run(ep_ed, force=True)

        mock_select_diag.assert_not_called()
        mock_gen_spec.assert_not_called()

        plan = VisualPlan.model_validate_json((ep_ed / "visual_plan.json").read_text(encoding="utf-8"))
        self.assertTrue(all(b.media_type != "motion_diagram" for b in plan.beats))

        # Manual assets manifest must be populated for missing hero_clip & cutaway_pan slots
        manifest_path = ep_ed / "work" / "manual_assets_manifest.json"
        self.assertTrue(manifest_path.exists())
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(manifest.get("missing_visuals", [])), 1)
        first_missing = manifest["missing_visuals"][0]
        self.assertIn("segment_id", first_missing)
        self.assertIn("expected_path", first_missing)
        self.assertIn("target_duration_sec", first_missing)

        # Gate 02b must pass on editorial plan
        val_res = stage_02b.validate_episode_plan(ep_ed)
        self.assertTrue(val_res["passed"], f"02b errors: {val_res['errors']}")

        # Contrast: storytelling_4act still calls select_diagram_beats when enable_motion_diagrams=True
        ep_4act = self.tmp_dir / "ep_4act_matcher"
        ep_4act.mkdir(parents=True, exist_ok=True)
        brief_4act = brief_ed.model_copy(
            update={"episode_id": "ep_4act_matcher", "narrative_style": "storytelling_4act", "enable_motion_diagrams": True}
        )
        (ep_4act / "brief.json").write_text(brief_4act.model_dump_json(indent=2), encoding="utf-8")
        outline_4act = outline_ed.model_copy(update={"episode_id": "ep_4act_matcher", "editorial_mode": False, "disable_remotion_diagrams": False, "editorial_segments": []})
        (ep_4act / "outline.json").write_text(outline_4act.model_dump_json(indent=2), encoding="utf-8")
        _write_dummy_wav(ep_4act / "vo.wav", dur_sec=9.0)
        _write_dummy_srt(
            ep_4act / "narasi.srt",
            [
                ("00:00:00,000", "00:00:04,500", "Picture a 1,450-ton steel trough packed with water swinging sideways."),
                ("00:00:04,500", "00:00:09,000", "That is roughly the weight of 900 family cars spinning on a single ring."),
            ],
        )
        m4 = ep_4act / "work" / "media"
        for i in range(1, 4):
            _write_dummy_image_with_meta(m4, f"wikimedia_4act_{i}.jpg", "ep_4act_matcher")
        (ep_4act / "work" / "fetch_manifest.json").write_text(
            json.dumps({"episode_id": "ep_4act_matcher", "assets": [f"wikimedia_4act_{i}.jpg" for i in range(1, 4)]}),
            encoding="utf-8",
        )
        (ep_4act / "work" / "approved_assets.json").write_text(
            json.dumps({"assets": [f"wikimedia_4act_{i}.jpg" for i in range(1, 4)]}),
            encoding="utf-8",
        )
        with (
            patch.dict("os.environ", {"VIDEOGEN_SKIP_CLIP": "1"}),
            patch.object(stage_02, "VAULT_MEDIA_DIR", m4),
            patch.object(stage_02, "USAGE_HISTORY_PATH", self.tmp_dir / "usage_history_2.json"),
            patch.object(stage_02, "CLIP_CACHE_PATH", self.tmp_dir / "clip_cache_2.npz"),
            patch.object(
                stage_02,
                "build_or_load_index",
                side_effect=_make_fake_index(m4, [f"wikimedia_4act_{i}.jpg" for i in range(1, 4)]),
            ),
            patch.object(stage_02, "select_diagram_beats", return_value=[]) as mock_4act_sel,
        ):
            stage_02.run(ep_4act, force=True)
        self.assertGreaterEqual(mock_4act_sel.call_count, 1)

    def test_cutaway_pan_and_minimal_hud_stat_render_without_remotion(self) -> None:
        self.assertEqual(clamp_hud_text("  power is completely off right now  ", 4), "POWER IS COMPLETELY OFF")
        self.assertEqual(choose_cutaway_motion("Pan up to the top roof truss"), "pan_top")
        self.assertEqual(choose_cutaway_motion("Inspect the bottom pit gear"), "pan_bottom")
        self.assertEqual(choose_cutaway_motion("Tight zoom on the roller"), "zoom_in")

        ep = self.tmp_dir / "ep_cutaway_hud"
        (ep / "assets" / "cutaway").mkdir(parents=True, exist_ok=True)
        master_png = ep / "assets" / "cutaway" / "master_cutaway.png"
        Image.new("RGB", (1920, 1080), (40, 60, 90)).save(master_png)

        brief = BriefConfig(
            episode_id="ep_cutaway_hud",
            title="Cutaway HUD Test",
            topic="How an escalator step chain works internally",
            era_context="Modern transit",
            search_era_keywords=["escalator"],
            narrative_style="scale_mechanics_editorial",
            canvas_format="landscape",
            enable_motion_diagrams=True,
            export_capcut_draft=True,
        )
        (ep / "brief.json").write_text(brief.model_dump_json(indent=2), encoding="utf-8")

        plan = VisualPlan(
            episode_id="ep_cutaway_hud",
            total_duration_sec=4.0,
            beats=[
                VisualBeat(
                    beat_index=1,
                    start_sec=0.0,
                    end_sec=2.0,
                    duration_sec=2.0,
                    narration_text="Look at the top comb plate.",
                    chapter_number=1,
                    chapter_title="Top",
                    asset_filename="master_cutaway.png",
                    media_type="image",
                    similarity_score=0.5,
                    segment_id="S01",
                    visual_type="cutaway_pan",
                    visual_direction="Pan toward top comb plate",
                    camera_motion="pan_top",
                    editorial_asset_path=str(master_png),
                ),
                VisualBeat(
                    beat_index=2,
                    start_sec=2.0,
                    end_sec=4.0,
                    duration_sec=2.0,
                    narration_text="Power drops to zero immediately.",
                    chapter_number=1,
                    chapter_title="Top",
                    asset_filename="EDITORIAL_PLACEHOLDER:S02",
                    media_type="image",
                    similarity_score=0.5,
                    segment_id="S02",
                    visual_type="minimal_hud_stat",
                    visual_direction="Dark slate card",
                    hud_text="POWER OFF NOW EXTRA WORDS",
                ),
            ],
        )
        (ep / "visual_plan.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")

        with (
            patch.object(stage_03, "render_motion_diagram") as mock_remotion,
            patch.object(stage_03, "render_motion_diagrams_batch") as mock_remotion_batch,
        ):
            stage_03.run(ep, force=True, encoder="cpu", draft=True)

        mock_remotion.assert_not_called()
        mock_remotion_batch.assert_not_called()

        b1_mp4 = ep / "work" / "draft_beats" / "beat_001.mp4"
        b2_mp4 = ep / "work" / "draft_beats" / "beat_002.mp4"
        self.assertTrue(b1_mp4.exists())
        self.assertTrue(b2_mp4.exists())
        w1, h1, d1 = _probe_video(b1_mp4)
        w2, h2, d2 = _probe_video(b2_mp4)
        self.assertEqual((w1, h1), (1280, 720))
        self.assertEqual((w2, h2), (1280, 720))
        self.assertAlmostEqual(d1, 2.0, delta=0.15)
        self.assertAlmostEqual(d2, 2.0, delta=0.15)

    def test_editorial_sfx_cues_and_capcut_tracks(self) -> None:
        ep = self.tmp_dir / "ep_sfx_capcut"
        (ep / "assets" / "sfx").mkdir(parents=True, exist_ok=True)
        (ep / "work").mkdir(parents=True, exist_ok=True)

        sfx_file = ep / "assets" / "sfx" / "mechanical_rumble.wav"
        _write_dummy_wav(sfx_file, dur_sec=0.5)
        found = resolve_sfx_cue_file("low_mechanical_rumble", [ep / "assets" / "sfx"])
        self.assertEqual(found, sfx_file)

        vo_wav = ep / "vo.wav"
        _write_dummy_wav(vo_wav, dur_sec=4.0)
        _write_dummy_srt(
            ep / "narasi.srt",
            [
                ("00:00:00,000", "00:00:02,000", "A 1,450-ton steel trough swings."),
                ("00:00:02,000", "00:00:04,000", "Two pistons rotate the span."),
            ],
        )

        brief = BriefConfig(
            episode_id="ep_sfx_capcut",
            title="CapCut Editorial",
            topic="How a 1,450-ton iron canal swings sideways",
            era_context="1890s",
            search_era_keywords=["aqueduct"],
            narrative_style="scale_mechanics_editorial",
            canvas_format="landscape",
            upload_target="youtube_main",
        )
        (ep / "brief.json").write_text(brief.model_dump_json(indent=2), encoding="utf-8")

        plan = VisualPlan(
            episode_id="ep_sfx_capcut",
            total_duration_sec=4.0,
            beats=[
                VisualBeat(
                    beat_index=1,
                    start_sec=0.0,
                    end_sec=2.0,
                    duration_sec=2.0,
                    narration_text="A 1,450-ton steel trough swings.",
                    chapter_number=1,
                    chapter_title="Swing",
                    asset_filename="EDITORIAL_PLACEHOLDER:S01",
                    media_type="image",
                    similarity_score=0.5,
                    segment_id="S01",
                    visual_type="hero_clip",
                    hud_text="1,450 TONS",
                    sfx_cue="low_mechanical_rumble",
                ),
                VisualBeat(
                    beat_index=2,
                    start_sec=2.0,
                    end_sec=4.0,
                    duration_sec=2.0,
                    narration_text="Two pistons rotate the span.",
                    chapter_number=1,
                    chapter_title="Swing",
                    asset_filename="EDITORIAL_PLACEHOLDER:S02",
                    media_type="image",
                    similarity_score=0.5,
                    segment_id="S02",
                    visual_type="minimal_hud_stat",
                    hud_text="TWIN PISTONS",
                    sfx_cue="missing_hydraulic_hiss",
                ),
            ],
        )
        (ep / "visual_plan.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")

        # Create dummy beat MP4 clips for CapCut exporter
        for idx in (1, 2):
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=0x0F1115:s=1920x1080:r=30:d=2.0",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-pix_fmt",
                    "yuv420p",
                    "-an",
                    str(ep / "work" / f"beat_{idx:03d}.mp4"),
                ],
                capture_output=True,
                check=True,
            )

        res = export_capcut_draft(ep)
        draft_content = json.loads((Path(res["draft_dir"]) / "draft_content.json").read_text(encoding="utf-8"))
        track_names = [t["name"] for t in draft_content["tracks"]]
        self.assertIn("Video 1 (Main)", track_names)
        self.assertIn("Text 2 (Editorial HUD)", track_names)
        self.assertIn("SFX Editorial Cues", track_names)
        # 16:9 clean policy: no burned/draft subtitle track by default
        self.assertNotIn("Text 1 (Subtitles)", track_names)

        # Missing SFX cue must be recorded in manual_assets_manifest.json
        manifest = json.loads((ep / "work" / "manual_assets_manifest.json").read_text(encoding="utf-8"))
        missing_cues = [m["sfx_cue"] for m in manifest.get("missing_sfx", [])]
        self.assertIn("missing_hydraulic_hiss", missing_cues)
        self.assertNotIn("low_mechanical_rumble", missing_cues)

    def test_00a_rejects_underwritten_claimed_total_words_and_overwrites_counts(self) -> None:
        from tests.test_scale_mechanics_editorial import _sample_editorial_package_dict

        underwritten = _sample_editorial_package_dict()
        # Claim 965 words in metadata, but actually put only ~366 words across segments
        underwritten["long_form"]["total_words"] = 965
        underwritten["long_form"]["segments"] = underwritten["long_form"]["segments"][:11]
        for idx, s in enumerate(underwritten["long_form"]["segments"]):
            if idx >= 4:
                s["narration"] = "Short segment with far too few words to hit nine hundred total words."
        pkg_bad = stage_00a.EditorialScriptPackage.model_validate(underwritten)
        errs = stage_00a.validate_editorial_package(pkg_bad)
        self.assertTrue(any("outside 850-1150 range" in e for e in errs), errs)

        # Valid package overwrites total_words & estimated_duration_sec with actual count
        valid_d = _sample_editorial_package_dict()
        valid_d["long_form"]["total_words"] = 12345
        valid_d["companion_short"]["total_words"] = 999
        brief = BriefConfig(
            episode_id="ep_actual_words",
            title="Swinging River",
            topic="How a 1,450-ton iron canal swings sideways",
            era_context="1890s Manchester",
            search_era_keywords=["Barton Swing Aqueduct"],
            narrative_style="scale_mechanics_editorial",
        )
        fake_llm = MagicMock()
        fake_llm.generate.return_value = json.dumps(valid_d)
        pkg_ok = stage_00a.generate_scale_mechanics_package(fake_llm, brief, max_retries=0)
        actual_lf = sum(len(s.narration.split()) for s in pkg_ok.long_form.segments)
        actual_cs = sum(len(b.narration.split()) for b in pkg_ok.companion_short.beats)
        self.assertEqual(pkg_ok.long_form.total_words, actual_lf)
        self.assertEqual(pkg_ok.companion_short.total_words, actual_cs)
        self.assertEqual(pkg_ok.long_form.estimated_duration_sec, max(1, round(actual_lf / 2.45)))

    def test_sfx_cue_enum_validation_and_anti_double_trigger(self) -> None:
        from tests.test_scale_mechanics_editorial import _sample_editorial_package_dict
        from src.audio_mastering import build_editorial_sfx_track

        bad_sfx = _sample_editorial_package_dict()
        bad_sfx["long_form"]["segments"][4]["sfx_cue"] = "Loud metallic snap."
        errs = stage_00a.validate_editorial_package(stage_00a.EditorialScriptPackage.model_validate(bad_sfx))
        self.assertTrue(any("invalid sfx_cue" in e for e in errs), errs)

        too_many = _sample_editorial_package_dict()
        for idx in range(13):
            too_many["long_form"]["segments"][idx]["sfx_cue"] = "ratchet_click"
        errs_many = stage_00a.validate_editorial_package(stage_00a.EditorialScriptPackage.model_validate(too_many))
        self.assertTrue(any("max 12" in e for e in errs_many), errs_many)

        # Anti double-trigger: segment S01 split into 2 beats must trigger cable_snap ONLY ONCE
        ep = self.tmp_dir / "ep_sfx_dedup"
        (ep / "assets" / "sfx").mkdir(parents=True, exist_ok=True)
        _write_dummy_wav(ep / "assets" / "sfx" / "cable_snap.wav", dur_sec=0.4)
        beats = [
            {"beat_index": 1, "segment_id": "S01", "start_sec": 0.0, "sfx_cue": "cable_snap"},
            {"beat_index": 2, "segment_id": "S01", "start_sec": 3.2, "sfx_cue": "cable_snap"},
            {"beat_index": 3, "segment_id": "S02", "start_sec": 6.0, "sfx_cue": "bass_drop"},
            {"beat_index": 4, "segment_id": "S02", "start_sec": 9.0, "sfx_cue": "bass_drop"},
        ]
        res = build_editorial_sfx_track(ep, duration_sec=12.0, beats=beats, force=True)
        self.assertEqual(len(res["placed_cues"]), 1)
        self.assertEqual(res["placed_cues"][0]["start_sec"], 0.0)
        self.assertEqual(len(res["missing_sfx"]), 1)
        self.assertEqual(res["missing_sfx"][0]["expected_path"], "assets/sfx/bass_drop.wav")

    def test_manifest_dedup_missing_visuals_and_missing_sfx(self) -> None:
        ep = self.tmp_dir / "ep_manifest_dedup"
        mpath = write_manual_assets_manifest(
            ep,
            missing_visuals=[
                {
                    "segment_id": "S09",
                    "visual_type": "cutaway_pan",
                    "narration": "First half of S09.",
                    "visual_direction": "Close-up of spring arms",
                    "target_duration_sec": 3.5,
                    "expected_path": "assets/cutaway/master_cutaway.png",
                },
                {
                    "segment_id": "S09",
                    "visual_type": "cutaway_pan",
                    "narration": "Second half of S09.",
                    "visual_direction": "Close-up of spring arms",
                    "target_duration_sec": 3.5,
                    "expected_path": "assets/cutaway/master_cutaway.png",
                },
            ],
            missing_sfx=[
                {"segment_id": "S03", "sfx_cue": "bass_drop", "start_sec": 8.0},
                {"segment_id": "S07", "sfx_cue": "bass_drop", "start_sec": 28.5},
            ],
        )
        data = json.loads(mpath.read_text(encoding="utf-8"))
        self.assertEqual(len(data["missing_visuals"]), 1)
        self.assertEqual(data["missing_visuals"][0]["target_duration_sec"], 7.0)
        self.assertEqual(data["missing_visuals"][0]["narration"], "First half of S09. Second half of S09.")
        self.assertEqual(len(data["missing_sfx"]), 1)
        self.assertEqual(data["missing_sfx"][0]["expected_path"], "assets/sfx/bass_drop.wav")
        self.assertEqual(data["missing_sfx"][0]["segment_ids"], ["S03", "S07"])
        self.assertEqual(data["missing_sfx"][0]["timestamps"], [8.0, 28.5])

    def test_00a_rejects_fewer_than_8_facts_7gram_repeat_and_post_finale_segment(self) -> None:
        from tests.test_scale_mechanics_editorial import _sample_editorial_package_dict

        # 1) < 8 verified_facts
        d_facts = _sample_editorial_package_dict()
        d_facts["fact_sheet"]["verified_facts"] = d_facts["fact_sheet"]["verified_facts"][:4]
        errs_facts = stage_00a.validate_editorial_package(stage_00a.EditorialScriptPackage.model_validate(d_facts))
        self.assertTrue(any("minimum 8 unique facts" in e for e in errs_facts), errs_facts)

        # 2) Repeated 7-word phrase across segments
        d_rep = _sample_editorial_package_dict()
        d_rep["long_form"]["segments"][6]["narration"] += " Heavy iron jaws clamp onto vertical steel guide rails."
        d_rep["long_form"]["segments"][12]["narration"] += " Heavy iron jaws clamp onto vertical steel guide rails."
        errs_rep = stage_00a.validate_editorial_package(stage_00a.EditorialScriptPackage.model_validate(d_rep))
        self.assertTrue(any("Repeated 7-word phrase" in e for e in errs_rep), errs_rep)

        # 3) Segment appearing after finale
        d_fin = _sample_editorial_package_dict()
        d_fin["long_form"]["segments"][10]["beat_role"] = "finale"
        errs_fin = stage_00a.validate_editorial_package(stage_00a.EditorialScriptPackage.model_validate(d_fin))
        self.assertTrue(any("after finale" in e for e in errs_fin), errs_fin)

    def test_monotonic_segment_alignment_never_jumps_backward(self) -> None:
        from src.editorial_router import align_beats_to_editorial_segments_monotonic
        from src.schemas import OutlineSegmentMeta

        segs = [
            OutlineSegmentMeta(
                segment_id=f"S{i:02d}",
                chapter=1,
                beat_role="mechanism",
                visual_type="stock_broll",
                narration=f"Segment {i} discusses unique mechanism alpha_{i} beta_{i} gamma_{i} delta_{i}.",
            )
            for i in range(1, 11)
        ]
        # Even if a later beat accidentally shares words with S02, alignment MUST remain monotonic
        beats = [
            VisualBeat(
                beat_index=k + 1,
                start_sec=k * 3.0,
                end_sec=(k + 1) * 3.0,
                duration_sec=3.0,
                narration_text=(
                    "Segment 2 discusses unique mechanism alpha_2 beta_2 gamma_2."
                    if k == 7
                    else f"Beat {k+1} mechanism alpha_{min(10, k+1)}."
                ),
                asset_filename="test.jpg",
                media_type="image",
                similarity_score=0.5,
            )
            for k in range(12)
        ]
        mapped = align_beats_to_editorial_segments_monotonic(beats, segs)
        indices = [int(m.segment_id[1:]) for m in mapped]
        self.assertEqual(len(indices), len(beats))
        for a, b in zip(indices, indices[1:]):
            self.assertLessEqual(a, b, f"Non-monotonic jump detected: {indices}")

    def test_02b_rejects_stock_reuse_over_2_in_editorial_mode(self) -> None:
        ep = self.tmp_dir / "ep_reuse_cap"
        ep.mkdir(parents=True, exist_ok=True)
        brief = BriefConfig(
            episode_id="ep_reuse_cap",
            title="Reuse Cap Test",
            topic="Skyscraper elevator mechanisms",
            era_context="Modern high-rise",
            search_era_keywords=["elevator"],
            narrative_style="scale_mechanics_editorial",
            strict_unique_scenes=False,
        )
        (ep / "brief.json").write_text(brief.model_dump_json(indent=2), encoding="utf-8")
        beats = [
            VisualBeat(
                beat_index=i,
                start_sec=(i - 1) * 3.0,
                end_sec=i * 3.0,
                duration_sec=3.0,
                narration_text=f"Beat {i} narration.",
                asset_filename="pixabay_2304.mp4",
                media_type="video",
                visual_type="stock_broll",
                similarity_score=0.3,
            )
            for i in range(1, 5)
        ]
        plan = VisualPlan(episode_id="ep_reuse_cap", total_duration_sec=12.0, beats=beats)
        (ep / "visual_plan.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")

        with self.assertRaises(RuntimeError) as ctx:
            stage_02b.run(ep, force=True)
        self.assertIn("validation_report.json", str(ctx.exception))
        report = json.loads((ep / "work" / "validation_report.json").read_text(encoding="utf-8"))
        self.assertTrue(any("[StockReuse]" in e for e in report["errors"]), report["errors"])


if __name__ == "__main__":
    unittest.main()
