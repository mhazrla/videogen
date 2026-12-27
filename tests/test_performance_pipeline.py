"""Unit tests for Performance Optimization Pass (Stage 03 & Stage 04)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.ffmpeg_utils import (
    clear_encoder_cache,
    detect_best_h264_encoder,
    run_ffmpeg_with_hw_fallback,
)
from src.schemas import VisualBeat, VisualPlan


def _load_module(name: str, rel_path: str):
    p = Path(__file__).resolve().parent.parent / rel_path
    spec = importlib.util.spec_from_file_location(name, p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


MOD_03 = _load_module("perf_stage_03", "scripts/03_compose_beats.py")
MOD_04 = _load_module("perf_stage_04", "scripts/04_assemble_video.py")


class TestPerformancePipeline(unittest.TestCase):
    def setUp(self) -> None:
        clear_encoder_cache()

    def test_detect_best_h264_encoder_caches_and_cpu_fallback(self) -> None:
        cpu = detect_best_h264_encoder(preferred="cpu", draft=False)
        self.assertEqual(cpu["codec"], "libx264")
        self.assertFalse(cpu["is_hardware"])
        self.assertIn("-crf", cpu["encode_args"])

        auto1 = detect_best_h264_encoder(preferred="auto", draft=False)
        self.assertIn(auto1["codec"], ("h264_nvenc", "h264_qsv", "h264_amf", "libx264"))
        # Second call hits cache
        with mock.patch("src.ffmpeg_utils._probe_encoder") as m_probe:
            auto2 = detect_best_h264_encoder(preferred="auto", draft=False)
            m_probe.assert_not_called()
        self.assertEqual(auto1["codec"], auto2["codec"])

        draft_cpu = detect_best_h264_encoder(preferred="cpu", draft=True)
        self.assertIn("ultrafast", draft_cpu["encode_args"])

    def test_run_ffmpeg_with_hw_fallback_retries_cpu(self) -> None:
        hw_spec = {
            "codec": "h264_nvenc",
            "encode_args": ["-c:v", "h264_nvenc", "-preset", "p4"],
            "is_hardware": True,
            "label": "nvenc",
        }
        calls: list[str] = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd[cmd.index("-c:v") + 1])
            if calls[-1] == "h264_nvenc":
                return subprocess.CompletedProcess(cmd, 1, "", "nvenc init error")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch("src.ffmpeg_utils.subprocess.run", side_effect=fake_run):
            run_ffmpeg_with_hw_fallback(lambda e: ["ffmpeg", *e["encode_args"]], hw_spec)

        self.assertEqual(calls, ["h264_nvenc", "libx264"])

    def test_content_hash_cache_hit_and_miss(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            img = tdir / "a.jpg"
            img.write_bytes(b"IMGDATA1")
            b1 = VisualBeat(
                beat_index=1,
                start_sec=0.0,
                end_sec=4.0,
                duration_sec=4.0,
                narration_text="Test beat",
                asset_filename="a.jpg",
                media_type="image",
                similarity_score=0.25,
            )
            h1 = MOD_03.compute_beat_content_hash(b1, img, 1920, 1080, "none", True, True, "lower_third", True, False)
            hp = tdir / "beat_001.hash.json"
            MOD_03._write_beat_hash(hp, 1, h1)
            self.assertTrue(MOD_03._is_hash_cache_hit(hp, h1))

            # Modify duration -> cache miss
            b2 = b1.model_copy(update={"duration_sec": 5.0})
            h2 = MOD_03.compute_beat_content_hash(b2, img, 1920, 1080, "none", True, True, "lower_third", True, False)
            self.assertNotEqual(h1, h2)
            self.assertFalse(MOD_03._is_hash_cache_hit(hp, h2))

    def test_chapter_chunk_ranges_and_parallel_concat(self) -> None:
        beats = []
        for i in range(1, 31):
            beats.append(
                VisualBeat(
                    beat_index=i,
                    start_sec=float(i - 1),
                    end_sec=float(i),
                    duration_sec=1.0,
                    narration_text=f"Beat {i}",
                    asset_filename="a.jpg",
                    media_type="image",
                    similarity_score=0.25,
                    is_chapter_start=(i in (1, 13, 25)),
                    chapter_number=1 if i < 13 else (2 if i < 25 else 3),
                )
            )
        plan = VisualPlan(episode_id="ep_chunk", total_duration_sec=30.0, beats=beats)
        ranges = MOD_04.build_chapter_chunk_ranges(plan, len(beats), max_chunk=16)
        self.assertEqual(ranges, [(0, 12), (12, 24), (24, 30)])

        # Test actual FFmpeg chunked concat with 4 short synthetic clips
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            clips = []
            for idx in range(4):
                cp = tdir / f"c_{idx}.mp4"
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                        "-i", "color=c=0x112233:s=320x180:r=30:d=1.0",
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(cp),
                    ],
                    check=True,
                )
                clips.append(cp)
            small_plan = VisualPlan(episode_id="ep_small", total_duration_sec=4.0, beats=beats[:4])
            out_mp4 = tdir / "video_only.mp4"
            MOD_04._concat_clips_with_xfade(
                clips, small_plan, None, out_mp4, tdir, encoder_spec=detect_best_h264_encoder("cpu", draft=True)
            )
            self.assertTrue(out_mp4.exists())
            self.assertGreater(out_mp4.stat().st_size, 1000)


if __name__ == "__main__":
    unittest.main()
