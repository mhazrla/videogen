"""Unit tests for Fase S11 Part 5: CapCut PC Draft Exporter."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
import uuid
import wave
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.capcut_exporter import export_capcut_draft
from src.schemas import BriefConfig, VisualBeat, VisualPlan


def _make_dummy_mp4(path: Path, dur_sec: float = 2.0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x112233:s=640x360:r=30:d={dur_sec}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
        capture_output=True,
    )


def _make_dummy_wav(path: Path, dur_sec: float = 4.0) -> None:
    sr = 48000
    t = np.linspace(0.0, dur_sec, int(dur_sec * sr), endpoint=False, dtype=np.float32)
    pcm = (0.2 * np.sin(2.0 * np.pi * 200.0 * t) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


class TestCapCutExporterS11(unittest.TestCase):
    def test_export_capcut_draft_structure_uuids_and_media_integrity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ep = root / "ep_cc_test"
            work = ep / "work"
            work.mkdir(parents=True)

            brief = BriefConfig(
                episode_id="ep_cc_test",
                title="CapCut Export Test",
                topic="Testing CapCut PC Draft Exporter multi-track integrity.",
                era_context="1894 Victorian Britain",
                search_era_keywords=["canal", "aqueduct"],
                target_duration_minutes=0.1,
                include_end_credits=False,
            )
            (ep / "brief.json").write_text(brief.model_dump_json(indent=2), encoding="utf-8")

            plan = VisualPlan(
                episode_id="ep_cc_test",
                total_duration_sec=4.0,
                beats=[
                    VisualBeat(
                        beat_index=1,
                        start_sec=0.0,
                        end_sec=2.0,
                        duration_sec=2.0,
                        narration_text="First beat text.",
                        chapter_number=1,
                        chapter_title="The Paradox",
                        is_chapter_start=True,
                        asset_filename="img1.jpg",
                        media_type="image",
                        similarity_score=0.25,
                        source_badge_text="Wikimedia Commons",
                    ),
                    VisualBeat(
                        beat_index=2,
                        start_sec=2.0,
                        end_sec=4.0,
                        duration_sec=2.0,
                        narration_text="Second beat diagram.",
                        chapter_number=2,
                        chapter_title="The Fluid Containment",
                        is_chapter_start=True,
                        asset_filename="motion_diagram",
                        media_type="motion_diagram",
                        asset_type="motion_diagram",
                        similarity_score=0.30,
                        is_hero_moment=True,
                    ),
                ],
            )
            (ep / "visual_plan.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")
            (ep / "narasi.srt").write_text(
                "1\n00:00:00,000 --> 00:00:02,000\nThe 235 -foot wrought-iron trough holds 1 ,450 tons.\n\n"
                "2\n00:00:02,000 --> 00:00:04,000\nSecond beat hydraulic diagram.\n",
                encoding="utf-8",
            )
            _make_dummy_wav(ep / "vo.wav", dur_sec=4.0)
            _make_dummy_mp4(work / "beat_001.mp4", dur_sec=2.0)
            _make_dummy_mp4(work / "beat_002.mp4", dur_sec=2.0)

            capcut_root = root / "CapCutProjects"
            capcut_root.mkdir()

            res = export_capcut_draft(ep, copy_to_capcut=True, capcut_projects_root=capcut_root)
            content = json.loads(Path(res["draft_content_json"]).read_text(encoding="utf-8"))
            meta = json.loads(Path(res["draft_meta_info_json"]).read_text(encoding="utf-8"))

            # 1) Microsecond duration & valid UUID v4
            self.assertEqual(content["duration"], 4_000_000)
            self.assertEqual(meta["tm_duration"], 4_000_000)
            uuid.UUID(content["id"])

            # 2) All segment material_ids exist in materials.*
            mat_ids = {
                m["id"]
                for grp in ("videos", "audios", "texts")
                for m in content["materials"][grp]
            }
            for tr in content["tracks"]:
                uuid.UUID(tr["id"])
                for seg in tr["segments"]:
                    uuid.UUID(seg["id"])
                    self.assertIn(seg["material_id"], mat_ids)
                    self.assertGreater(seg["target_timerange"]["duration"], 0)

            # 3) All media files exist physically inside media/
            media_dir = Path(res["media_dir"])
            for grp in ("videos", "audios"):
                for m in content["materials"][grp]:
                    self.assertTrue((media_dir / m["material_name"] if "material_name" in m else media_dir / m["name"]).exists())

            # 4a) Default 16:9 Landscape omits Text 1 (Subtitles) track to keep timeline clean
            self.assertEqual(len([tr for tr in content["tracks"] if tr["name"] == "Text 1 (Subtitles)"]), 0)

            # 4b) Re-export 16:9 with include_subtitles=True & subtitle_mode="keyword"
            res_sub = export_capcut_draft(
                ep,
                copy_to_capcut=False,
                include_subtitles=True,
                subtitle_mode="keyword",
            )
            content = json.loads(Path(res_sub["draft_content_json"]).read_text(encoding="utf-8"))
            self.assertEqual(len([tr for tr in content["tracks"] if tr["name"] == "Text 1 (Subtitles)"]), 1)

            self.assertGreaterEqual(len(content["materials"]["texts"]), 2)
            fonts_dir = media_dir / "fonts"
            self.assertTrue(fonts_dir.exists())
            self.assertGreaterEqual(len(list(fonts_dir.glob("*.ttf"))), 1)

            sub_texts = [t for t in content["materials"]["texts"] if t["type"] == "subtitle"]
            ch_texts = [t for t in content["materials"]["texts"] if t["type"] == "text"]
            self.assertEqual(len(ch_texts), 1)  # Chapter 01 skipped, only Chapter 02 emitted
            ch_parsed = json.loads(ch_texts[0]["content"])
            self.assertTrue(ch_parsed["text"].startswith("02  "))
            self.assertLessEqual(ch_texts[0]["font_size"], 6.5)

            ch_segs = [
                s for tr in content["tracks"] if tr["name"] == "Text 2 (Badges & Chapters)" for s in tr["segments"]
            ]
            self.assertEqual(len(ch_segs), 1)
            self.assertAlmostEqual(ch_segs[0]["clip"]["transform"]["x"], -0.76, places=2)
            self.assertAlmostEqual(ch_segs[0]["clip"]["transform"]["y"], 0.78, places=2)

            amber_found = False
            for tmat in content["materials"]["texts"]:
                parsed = json.loads(tmat["content"])
                plain = parsed["text"]
                self.assertIsInstance(plain, str)
                self.assertFalse(plain.strip().startswith('{"text"'))
                self.assertNotIn("235 -foot", plain)
                self.assertNotIn("1 ,450", plain)
                self.assertTrue(Path(tmat["font_path"]).exists())

                cursor = 0
                for st in parsed["styles"]:
                    self.assertEqual(st["range"][0], cursor)
                    self.assertGreater(st["range"][1], st["range"][0])
                    cursor = st["range"][1]
                    self.assertEqual(st["fill"]["content"]["render_type"], "solid")
                    self.assertTrue(st["useLetterColor"])
                    rgb = st["fill"]["content"]["solid"]["color"]
                    if rgb[0] > 0.90 and rgb[2] < 0.20:
                        amber_found = True
                self.assertEqual(cursor, len(plain))
                self.assertEqual(tmat["base_content"], "")
                self.assertIn(tmat["type"], ("subtitle", "text"))
            self.assertTrue(amber_found)
            self.assertGreaterEqual(len(sub_texts), 2)

            # 5) All 4 audio tracks exist with valid source_timerange and target_timerange
            audio_tracks = [t for t in content["tracks"] if t["type"] == "audio"]
            self.assertEqual(len(audio_tracks), 4)
            for atr in audio_tracks:
                self.assertEqual(len(atr["segments"]), 1)
                self.assertIsNotNone(atr["segments"][0]["source_timerange"])
                self.assertGreater(atr["segments"][0]["target_timerange"]["duration"], 0)

            # 6) Copied to capcut_projects_root
            self.assertIsNotNone(res["copied_to_capcut"])
            self.assertTrue((Path(res["copied_to_capcut"]) / "draft_content.json").exists())

            # 7) Portrait 9:16 default uses Active-Word Karaoke Sync track automatically
            brief_short = BriefConfig(
                episode_id="ep_cc_short",
                title="Short Karaoke Test",
                topic="Testing 9:16 karaoke CapCut export.",
                era_context="1894",
                search_era_keywords=["canal", "aqueduct"],
                target_duration_minutes=0.1,
                canvas_format="portrait",
                upload_target="youtube_shorts",
                include_end_credits=False,
            )
            ep_short = root / "ep_cc_short"
            (ep_short / "work").mkdir(parents=True)
            (ep_short / "brief.json").write_text(brief_short.model_dump_json(indent=2), encoding="utf-8")
            (ep_short / "visual_plan.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")
            (ep_short / "narasi.srt").write_text(
                "1\n00:00:00,000 --> 00:00:02,000\nIron trough swings.\n",
                encoding="utf-8",
            )
            _make_dummy_wav(ep_short / "vo.wav", dur_sec=4.0)
            _make_dummy_mp4(ep_short / "work" / "beat_001.mp4", dur_sec=2.0)
            _make_dummy_mp4(ep_short / "work" / "beat_002.mp4", dur_sec=2.0)

            res_short = export_capcut_draft(ep_short, copy_to_capcut=False)
            c_short = json.loads(Path(res_short["draft_content_json"]).read_text(encoding="utf-8"))
            short_sub_tracks = [tr for tr in c_short["tracks"] if tr["name"] == "Text 1 (Subtitles)"]
            self.assertEqual(len(short_sub_tracks), 1)
            self.assertEqual(len(short_sub_tracks[0]["segments"]), 3)  # 3 active-word frames


if __name__ == "__main__":
    unittest.main()
