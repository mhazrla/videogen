"""Unit tests for global rejected_assets, hero sequential offset, SFX dedup, Auto-SFX, Prompt Pack CLI, and Thumbnail Composer."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import cli as cli_mod
from src.editorial_prompt_pack import build_editorial_prompt_pack, ingest_editorial_assets
from src.render_blueprint import build_render_blueprint
from src.schemas import AssetMetadata, BriefConfig, VisualBeat, VisualPlan
from src.sfx_fetcher import fetch_sfx_for_episode
from src.thumbnail_composer import compose_thumbnail
from src.vision_qc import run_vision_qc_and_autoswap


def _load_mod(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, PROJECT_ROOT / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestEditorialPromptPackAndSfx(unittest.TestCase):
    def test_global_rejected_assets_blocks_off_topic_and_swaps_clean(self) -> None:
        mod_02 = _load_mod("mod_02_rej", "scripts/02_visual_matcher.py")
        with tempfile.TemporaryDirectory() as tmp:
            ep_dir = Path(tmp) / "ep_rej"
            media_dir = ep_dir / "work" / "media"
            media_dir.mkdir(parents=True)

            for fn in ("bad_escalator.jpg", "clean_elevator.jpg", "clean_cable.jpg"):
                Image.new("RGB", (640, 360), (40, 50, 60)).save(media_dir / fn)
                meta = AssetMetadata(
                    filename=fn,
                    title=fn,
                    url=f"https://example.com/{fn}",
                    source_name="Wikimedia",
                    license="Public Domain",
                    media_type="image",
                    width=640,
                    height=360,
                )
                (media_dir / f"{Path(fn).stem}.meta.json").write_text(meta.model_dump_json(indent=2), encoding="utf-8")

            brief = BriefConfig(
                episode_id="ep_rej",
                title="Skyscraper Elevators",
                topic="Skyscraper elevator safety brakes",
                era_context="1853-present",
                search_era_keywords=["elevator"],
                enable_vision_qc=True,
                strict_unique_scenes=True,
            )
            plan = VisualPlan(
                episode_id="ep_rej",
                total_duration_sec=8.0,
                beats=[
                    VisualBeat(
                        beat_index=1,
                        chapter_number=1,
                        start_sec=0.0,
                        end_sec=4.0,
                        duration_sec=4.0,
                        narration_text="Elevator shaft",
                        asset_filename="bad_escalator.jpg",
                        similarity_score=0.9,
                        media_type="image",
                        asset_type="image",
                        candidate_backups=["bad_escalator.jpg", "clean_elevator.jpg"],
                    ),
                    VisualBeat(
                        beat_index=2,
                        chapter_number=1,
                        start_sec=4.0,
                        end_sec=8.0,
                        duration_sec=4.0,
                        narration_text="Steel cable",
                        asset_filename="bad_escalator.jpg",
                        similarity_score=0.85,
                        media_type="image",
                        asset_type="image",
                        candidate_backups=["bad_escalator.jpg", "clean_cable.jpg"],
                    ),
                ],
            )

            def _fake_vision_caller(prompt: str, img_bytes: bytes) -> str:
                return json.dumps(
                    [
                        {"beat_index": 1, "status": "fail", "issue_type": "off_topic", "reason": "escalator shown"},
                        {"beat_index": 2, "status": "fail", "issue_type": "off_topic", "reason": "escalator shown"},
                    ]
                )

            res = run_vision_qc_and_autoswap(plan, brief, media_dir, ep_dir, vision_caller=_fake_vision_caller)
            self.assertIn("bad_escalator.jpg", res["rejected_assets"])
            self.assertNotIn("bad_escalator.jpg", {b.asset_filename for b in plan.beats})

            # Also verify apply_rejected_assets_sweep cleans any remaining rejected asset + backups
            plan.beats[1].asset_filename = "bad_escalator.jpg"
            plan.beats[1].candidate_backups = ["bad_escalator.jpg", "clean_cable.jpg"]
            cands = [
                mod_02.CandidateItem(
                    filename="clean_cable.jpg",
                    media_type="image",
                    meta=AssetMetadata(
                        filename="clean_cable.jpg",
                        title="clean_cable.jpg",
                        url="https://example.com/clean_cable.jpg",
                        source_name="Wikimedia",
                        license="Public Domain",
                        media_type="image",
                        width=640,
                        height=360,
                    ),
                    keyframe_sec=0.0,
                    embedding=None,
                )
            ]
            swapped = mod_02.apply_rejected_assets_sweep(plan, {"bad_escalator.jpg"}, cands)
            self.assertEqual(swapped, 1)
            self.assertEqual(plan.beats[1].asset_filename, "clean_cable.jpg")
            self.assertNotIn("bad_escalator.jpg", plan.beats[1].candidate_backups)

    def test_multi_beat_hero_clip_sequential_trim_offset(self) -> None:
        mod_03 = _load_mod("mod_03_hero", "scripts/03_compose_beats.py")
        with tempfile.TemporaryDirectory() as tmp:
            hero_mp4 = Path(tmp) / "S01.mp4"
            hero_mp4.write_bytes(b"mp4")
            offsets: dict[str, float] = {}
            b1 = SimpleNamespace(visual_type="hero_clip", media_type="video", duration_sec=3.58, trim_start=None, clip_start_sec=0.0)
            b2 = SimpleNamespace(visual_type="hero_clip", media_type="video", duration_sec=4.72, trim_start=None, clip_start_sec=0.0)
            b3 = SimpleNamespace(visual_type="hero_clip", media_type="video", duration_sec=2.0, trim_start=None, clip_start_sec=0.0)

            self.assertAlmostEqual(mod_03.compute_beat_clip_start_sec(b1, hero_mp4, offsets), 0.0, places=2)
            self.assertAlmostEqual(mod_03.compute_beat_clip_start_sec(b2, hero_mp4, offsets), 3.58, places=2)
            self.assertAlmostEqual(mod_03.compute_beat_clip_start_sec(b3, hero_mp4, offsets), 8.30, places=2)

    def test_sfx_dedup_in_blueprint_and_auto_sfx_fetcher_freesound_and_wikimedia(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ep_dir = Path(tmp) / "ep_sfx"
            global_sfx = Path(tmp) / "global_sfx"
            (ep_dir / "work").mkdir(parents=True)
            global_sfx.mkdir(parents=True)

            brief = BriefConfig(
                episode_id="ep_sfx",
                title="SFX Test",
                topic="Elevators",
                era_context="1853-present",
                search_era_keywords=["elevator"],
            )
            (ep_dir / "brief.json").write_text(brief.model_dump_json(indent=2), encoding="utf-8")
            plan = VisualPlan(
                episode_id="ep_sfx",
                total_duration_sec=8.0,
                beats=[
                    VisualBeat(
                        beat_index=1,
                        chapter_number=1,
                        start_sec=0.0,
                        end_sec=4.0,
                        duration_sec=4.0,
                        narration_text="First part of S01",
                        asset_filename="a.jpg",
                        similarity_score=0.9,
                        media_type="image",
                        asset_type="image",
                        segment_id="S01",
                        sfx_cue="cable_snap",
                    ),
                    VisualBeat(
                        beat_index=2,
                        chapter_number=1,
                        start_sec=4.0,
                        end_sec=8.0,
                        duration_sec=4.0,
                        narration_text="Second part of S01",
                        asset_filename="b.jpg",
                        similarity_score=0.9,
                        media_type="image",
                        asset_type="image",
                        segment_id="S01",
                        sfx_cue="cable_snap",
                    ),
                    VisualBeat(
                        beat_index=3,
                        chapter_number=1,
                        start_sec=8.0,
                        end_sec=11.0,
                        duration_sec=3.0,
                        narration_text="Arrival bell",
                        asset_filename="c.jpg",
                        similarity_score=0.9,
                        media_type="image",
                        asset_type="image",
                        segment_id="S02",
                        sfx_cue="elevator_ding",
                    ),
                ],
            )
            (ep_dir / "visual_plan.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")

            bp_path = build_render_blueprint(ep_dir)
            bp_data = json.loads(bp_path.read_text(encoding="utf-8"))
            self.assertEqual(bp_data["beats"][0]["sfx_cue"], "cable_snap")
            self.assertIsNone(bp_data["beats"][1]["sfx_cue"])
            cable_entry = [s for s in bp_data["manual_assets_checklist"]["sfx_files"] if s["sfx_cue"] == "cable_snap"][0]
            self.assertEqual(cable_entry["timestamps"], [0.0])

            # Pre-cache elevator_ding so it is skipped
            (global_sfx / "elevator_ding.wav").write_bytes(b"RIFF_CACHED")

            def _fake_convert(src: Path, out_wav: Path) -> None:
                out_wav.parent.mkdir(parents=True, exist_ok=True)
                out_wav.write_bytes(b"RIFF_MOCK_WAV")

            # 1) Freesound path when key present
            def _fake_get_fs(url, **kwargs):
                m = MagicMock(status_code=200)
                if "freesound.org/apiv2/search" in url:
                    m.json.return_value = {
                        "results": [
                            {
                                "id": 101,
                                "name": "Snap",
                                "license": "https://creativecommons.org/publicdomain/zero/1.0/",
                                "username": "u1",
                                "previews": {"preview-hq-mp3": "https://freesound.org/dl/101.mp3"},
                            }
                        ]
                    }
                else:
                    m.content = b"mp3bytes"
                return m

            with patch("src.sfx_fetcher._load_freesound_key", return_value="fake_fs_key"), patch(
                "src.sfx_fetcher.requests.get", side_effect=_fake_get_fs
            ), patch("src.sfx_fetcher._convert_to_wav_48k", side_effect=_fake_convert):
                res_fs = fetch_sfx_for_episode(ep_dir, global_sfx_dir=global_sfx)

            self.assertEqual(res_fs["cached"], ["elevator_ding"])
            self.assertEqual(res_fs["downloaded"], ["cable_snap"])
            self.assertTrue((global_sfx / "cable_snap.wav").exists())

            # 2) Wikimedia fallback when no Freesound key
            (global_sfx / "cable_snap.wav").unlink()

            def _fake_get_wm(url, **kwargs):
                m = MagicMock(status_code=200)
                params = kwargs.get("params") or {}
                if params.get("list") == "search":
                    m.json.return_value = {"query": {"search": [{"title": "File:Cable_snap.ogg"}]}}
                elif params.get("prop") == "imageinfo":
                    m.json.return_value = {
                        "query": {
                            "pages": {
                                "1": {
                                    "pageid": 1,
                                    "title": "File:Cable_snap.ogg",
                                    "imageinfo": [
                                        {
                                            "url": "https://upload.wikimedia.org/Cable_snap.ogg",
                                            "extmetadata": {"LicenseShortName": {"value": "CC0"}},
                                        }
                                    ],
                                }
                            }
                        }
                    }
                else:
                    m.content = b"oggbytes"
                return m

            with patch("src.sfx_fetcher._load_freesound_key", return_value=""), patch(
                "src.sfx_fetcher.requests.get", side_effect=_fake_get_wm
            ), patch("src.sfx_fetcher._convert_to_wav_48k", side_effect=_fake_convert):
                res_wm = fetch_sfx_for_episode(ep_dir, global_sfx_dir=global_sfx)

            self.assertEqual(res_wm["downloaded"], ["cable_snap"])
            self.assertTrue(Path(res_wm["credits_path"]).exists())

    def test_prompt_pack_cli_and_ingest_asset_and_thumbnail_composer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ep_dir = Path(tmp) / "ep_pack"
            (ep_dir / "work").mkdir(parents=True)
            dl_dir = Path(tmp) / "downloads"
            dl_dir.mkdir(parents=True)

            brief = BriefConfig(
                episode_id="ep_pack",
                title="Why Elevators Never Fall",
                topic="Skyscraper elevator safety brakes",
                era_context="1853-present",
                search_era_keywords=["elevator"],
            )
            (ep_dir / "brief.json").write_text(brief.model_dump_json(indent=2), encoding="utf-8")

            pkg = {
                "packaging": {
                    "thumbnail_concept": {
                        "single_scene": "Elevator car in dark shaft with glowing orange brake",
                        "focal_contrast": "Brushed steel cabin rimmed in safety orange against matte charcoal pit",
                        "thumbnail_text": "STILL SAFE?",
                    }
                },
                "fact_sheet": {
                    "topic": "Skyscraper Elevators",
                    "core_paradox": "Four mechanical traps lock the car without power.",
                    "verified_facts": [{"id": "F1", "claim": "Otis brake year", "exact_value": "1853"}],
                },
                "long_form": {
                    "selected_title": "Why Elevators Never Fall",
                    "segments": [
                        {
                            "segment_id": "S01",
                            "visual_type": "hero_clip",
                            "visual_direction": "Elevator cable snapping in dark shaft..",
                            "narration": "Every cable snaps.",
                        },
                        {
                            "segment_id": "S12",
                            "visual_type": "hero_clip",
                            "visual_direction": "Heavy counterweight plunging down right track..",
                            "narration": "Counterweight plunges.",
                        },
                        {
                            "segment_id": "S02",
                            "visual_type": "cutaway_pan",
                            "visual_direction": "Fast downward pan on upper pulley room and governor wheel",
                            "narration": "Up top sits the governor.",
                        },
                        {
                            "segment_id": "S04",
                            "visual_type": "cutaway_pan",
                            "visual_direction": "Tight zoom on steel wedge jaws clamping guide rails",
                            "narration": "Wedges clamp the rail.",
                        },
                        {
                            "segment_id": "S06",
                            "visual_type": "cutaway_pan",
                            "visual_direction": "Slow pan down to hydraulic oil buffer at bottom pit",
                            "narration": "At the bottom sits the buffer.",
                        },
                    ],
                },
            }
            (ep_dir / "editorial_script_package.json").write_text(json.dumps(pkg), encoding="utf-8")
            bp = {
                "episode_id": "ep_pack",
                "title": "Why Elevators Never Fall",
                "beats": [
                    {"beat_index": 1, "segment_id": "S01", "duration_sec": 3.5},
                    {"beat_index": 2, "segment_id": "S01", "duration_sec": 4.8},
                    {"beat_index": 3, "segment_id": "S12", "duration_sec": 16.2},
                ],
            }
            (ep_dir / "work" / "render_blueprint.json").write_text(json.dumps(bp), encoding="utf-8")

            pack_path = build_editorial_prompt_pack(ep_dir)
            self.assertTrue(pack_path.exists())
            pack = json.loads(pack_path.read_text(encoding="utf-8"))
            self.assertEqual(pack["prompts"]["hero_clips"][0]["target_duration_sec"], 8.3)
            self.assertEqual(pack["prompts"]["hero_clips"][0]["beat_indices"], [1, 2])
            self.assertFalse(pack["prompts"]["master_cutaway"]["exists"])

            mc_prompt = pack["prompts"]["master_cutaway"]["image_prompt"]
            self.assertNotIn("|", mc_prompt)
            self.assertNotIn("..", mc_prompt)
            self.assertNotIn("fast downward pan", mc_prompt.lower())
            self.assertIn("Single continuous vertical orthographic cross-section", mc_prompt)
            self.assertIn("hydraulic oil buffer at bottom pit", mc_prompt.lower())

            for hc in pack["prompts"]["hero_clips"]:
                self.assertNotIn("..", hc["start_frame_prompt"])
                self.assertNotIn("..", hc["motion_prompt"])
            self.assertIn("8-second", pack["prompts"]["hero_clips"][1]["motion_prompt"])

            th_prompt = pack["prompts"]["thumbnail"]["image_prompt"]
            self.assertNotIn("..", th_prompt)
            self.assertNotIn("Why Elevators Never Fall", th_prompt)
            self.assertIn("Brushed steel cabin rimmed in safety orange", th_prompt)

            # Verify CLI prompts flags (--json, --slot, --only-missing)
            buf = io.StringIO()
            with redirect_stdout(buf):
                cli_mod.cmd_prompts(
                    SimpleNamespace(episode_id=str(ep_dir), json=True, slot="", only_missing=False, rebuild=False)
                )
            parsed_cli = json.loads(buf.getvalue())
            self.assertEqual(parsed_cli["episode_id"], "ep_pack")

            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                cli_mod.cmd_prompts(
                    SimpleNamespace(episode_id=str(ep_dir), json=False, slot="S12", only_missing=True, rebuild=False)
                )
            self.assertIn("[MISSING] S12", buf2.getvalue())
            self.assertIn("[WARNING]", buf2.getvalue())

            # Ingest dummy assets including thumbnail_base
            src_cut = dl_dir / "cut.png"
            src_hero = dl_dir / "s01.mp4"
            src_thumb = dl_dir / "thumb.png"
            Image.new("RGB", (900, 1600), (30, 35, 45)).save(src_cut)
            src_hero.write_bytes(b"fake_hero_mp4")
            Image.new("RGB", (1920, 1080), (20, 28, 38)).save(src_thumb)

            ing_res = ingest_editorial_assets(
                ep_dir,
                {
                    "master_cutaway": src_cut,
                    "S01": src_hero,
                    "thumbnail_base": src_thumb,
                },
            )
            self.assertTrue((ep_dir / "assets" / "cutaway" / "master_cutaway.png").exists())
            self.assertTrue((ep_dir / "assets" / "hero" / "S01.mp4").exists())
            self.assertTrue((ep_dir / "assets" / "thumbnail_final.png").exists())
            self.assertIsNotNone(ing_res["thumbnail_final"])

            with Image.open(ep_dir / "assets" / "thumbnail_final.png") as im:
                self.assertEqual(im.size, (1280, 720))

            refreshed = json.loads(pack_path.read_text(encoding="utf-8"))
            self.assertTrue(refreshed["prompts"]["master_cutaway"]["exists"])
            self.assertTrue(refreshed["prompts"]["hero_clips"][0]["exists"])
            self.assertTrue(refreshed["prompts"]["thumbnail"]["exists"])

    def test_thumbnail_composer_renders_1280x720(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "base.png"
            out = Path(tmp) / "final.png"
            Image.new("RGB", (1600, 900), (25, 30, 40)).save(base)
            compose_thumbnail(base, out, "STILL SAFE?", prefer_playwright=False)
            self.assertTrue(out.exists())
            with Image.open(out) as im:
                self.assertEqual(im.size, (1280, 720))


if __name__ == "__main__":
    unittest.main()
