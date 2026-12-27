"""Unit tests for Fase S11 Part 1 & 2: 3-Layer Audio Mastering, Soft Vignette, & 2.5D Parallax."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.audio_mastering import build_3layer_audio_master
from src.cinematic_polish import ensure_soft_vignette_overlay
from src.overlay_builder import build_archive_badge
from src.parallax_25d import apply_hero_25d_parallax_frame, build_foreground_depth_mask


def _write_test_vo_wav(path: Path, dur_sec: float = 2.5, sr: int = 48000) -> None:
    t = np.linspace(0.0, dur_sec, int(dur_sec * sr), endpoint=False, dtype=np.float32)
    # Speech-like modulated tone
    sig = 0.25 * np.sin(2.0 * np.pi * 220.0 * t) * (0.6 + 0.4 * np.sin(2.0 * np.pi * 3.0 * t))
    pcm = (np.clip(sig, -0.95, 0.95) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


class TestAudioAndPolishS11(unittest.TestCase):
    def test_3layer_audio_master_creates_vo_ambience_and_sfx(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ep = Path(tmp) / "ep_test"
            ep.mkdir(parents=True)
            vo = ep / "vo.wav"
            _write_test_vo_wav(vo, dur_sec=2.6)

            beats = [
                {"beat_index": 1, "start_sec": 0.0, "is_chapter_start": True, "is_hero_moment": False},
                {"beat_index": 2, "start_sec": 1.3, "is_chapter_start": False, "is_hero_moment": True},
            ]
            res = build_3layer_audio_master(
                ep,
                vo,
                duration_sec=2.6,
                beats=beats,
                chapter_timestamps=[0.0],
                force=True,
            )
            self.assertTrue(Path(res["vo_m4a"]).exists())
            self.assertTrue(Path(res["ambience_m4a"]).exists())
            self.assertTrue(Path(res["sfx_transitions_m4a"]).exists())
            self.assertTrue(Path(res["sfx_chapters_m4a"]).exists())
            manifest_p = ep / "work" / "audio" / "sfx_manifest.json"
            self.assertTrue(manifest_p.exists())
            manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
            self.assertEqual(manifest["cos_cues_sec"], [1.3])
            self.assertEqual(manifest["chapter_cues_sec"], [0.0])

    def test_soft_vignette_overlay_and_minimalist_badge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vig_l = ensure_soft_vignette_overlay("landscape", out_path=root / "vig_l.png")
            with Image.open(vig_l) as im:
                self.assertEqual(im.size, (1920, 1080))
                arr = np.array(im)
                # Center must be transparent (alpha=0), corner alpha ~ 51 (18-22%)
                self.assertEqual(int(arr[540, 960, 3]), 0)
                self.assertGreaterEqual(int(arr[0, 0, 3]), 40)
                self.assertLessEqual(int(arr[0, 0, 3]), 65)

            badge_p = build_archive_badge("Wikimedia Commons", root / "badge.png", canvas_format="landscape")
            with Image.open(badge_p) as bim:
                self.assertEqual(bim.size, (1920, 1080))
                barr = np.array(bim)
                # Bottom-right has text pixels; top-right stays completely empty (alpha=0)
                self.assertGreater(int(barr[-80:, -400:, 3].max()), 0)
                self.assertEqual(int(barr[:100, -400:, 3].max()), 0)

    def test_25d_hero_parallax_cpu_separation(self) -> None:
        h, w = 360, 640
        rng = np.random.default_rng(7)
        base = rng.integers(30, 220, size=(h, w, 3), dtype=np.uint8)
        mask = build_foreground_depth_mask(h, w)
        f0 = apply_hero_25d_parallax_frame(base, 0.0, w, h, motion_mode="zoom_in", fg_mask=mask)
        f1 = apply_hero_25d_parallax_frame(base, 1.0, w, h, motion_mode="zoom_in", fg_mask=mask)
        self.assertEqual(f0.shape, (h, w, 3))
        self.assertEqual(f1.shape, (h, w, 3))
        self.assertGreater(float(np.mean(np.abs(f1.astype(np.float32) - f0.astype(np.float32)))), 1.0)


if __name__ == "__main__":
    unittest.main()
