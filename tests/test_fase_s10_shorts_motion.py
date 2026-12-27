"""Unit tests for Patch S10.8: Dynamic Shorts Motion Grammar, Portrait Remotion & Preset."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
from PIL import Image, ImageDraw

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _load_script(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, PROJECT_ROOT / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


MOD_03 = _load_script("s03_shorts_motion", "scripts/03_compose_beats.py")
from studio.briefs import BUILTIN_PRESETS  # noqa: E402


class TestShortsMotionGrammarS108(unittest.TestCase):
    def test_assign_portrait_motion_styles_no_consecutive_repeat_and_pan_cap(self) -> None:
        beats = [
            SimpleNamespace(beat_index=1, media_type="image", asset_type="image", duration_sec=3.2),
            SimpleNamespace(beat_index=2, media_type="image", asset_type="image", duration_sec=3.5),
            SimpleNamespace(beat_index=3, media_type="motion_diagram", asset_type="motion_diagram", duration_sec=4.0),
            SimpleNamespace(beat_index=4, media_type="image", asset_type="image", duration_sec=1.9),  # < 2.4s
            SimpleNamespace(beat_index=5, media_type="video", asset_type="video", duration_sec=3.6),
            SimpleNamespace(beat_index=6, media_type="image", asset_type="image", duration_sec=3.1),
            SimpleNamespace(beat_index=7, media_type="image", asset_type="image", duration_sec=3.4),
            SimpleNamespace(beat_index=8, media_type="image", asset_type="image", duration_sec=2.9),
            SimpleNamespace(beat_index=9, media_type="image", asset_type="image", duration_sec=3.8),
            SimpleNamespace(beat_index=10, media_type="image", asset_type="image", duration_sec=3.2),
            SimpleNamespace(beat_index=11, media_type="image", asset_type="image", duration_sec=3.5),
            SimpleNamespace(beat_index=12, media_type="image", asset_type="image", duration_sec=3.0),
        ]

        styles = MOD_03.assign_portrait_motion_styles(beats, max_pan_ratio=0.25)
        photo_indices = [b.beat_index for b in beats if b.media_type == "image"]
        self.assertEqual(sorted(styles.keys()), photo_indices)

        # No two consecutive photo beats may share the same motion style
        seq = [styles[idx] for idx in photo_indices]
        for a, b in zip(seq, seq[1:]):
            self.assertNotEqual(a, b, f"Consecutive photo beats repeated style {a}: {seq}")

        # pan_horizontal must be <= 30% (in fact <= 25%) of photo beats
        pan_ratio = seq.count("pan_horizontal") / len(seq)
        self.assertLessEqual(pan_ratio, 0.30, f"pan_horizontal ratio too high: {pan_ratio:.2%}")

        # Beat 4 (< 2.4s) must not get snap_punch
        self.assertNotEqual(styles[4], "snap_punch")

        # Must use multiple dynamic styles (not monotonous)
        self.assertGreaterEqual(len(set(seq)), 3, f"Expected >=3 distinct styles, got {seq}")

    def test_all_four_motion_styles_render_fullbleed_1080x1920(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img_path = root / "wide_test.jpg"
            im = Image.new("RGB", (2400, 800), (35, 110, 175))
            draw = ImageDraw.Draw(im)
            for x in range(0, 2400, 100):
                draw.rectangle([x, 0, x + 50, 800], fill=(220, 165, 60))
            for y in range(0, 800, 80):
                draw.line([(0, y), (2400, y)], fill=(15, 35, 85), width=6)
            im.save(img_path, quality=95)

            for idx, style in enumerate(MOD_03.PORTRAIT_MOTION_STYLES, start=1):
                out_mp4 = root / f"beat_{style}.mp4"
                task = MOD_03.BeatRenderTask(
                    beat_index=idx,
                    n_frames=30,
                    width=1080,
                    height=1920,
                    media_path=img_path,
                    media_type="image",
                    camera_motion="ken_burns_in",
                    clip_start_sec=0.0,
                    badge_png=None,
                    lower_third_png=None,
                    title_card_png=None,
                    stat_callout_png=None,
                    stat_start_s=0.0,
                    stat_dur_s=0.0,
                    color_grade_preset="none",
                    out_mp4=out_mp4,
                    prevent_pillarbox=True,
                    portrait_framing="smart_crop_pan",
                    portrait_motion_style=style,
                )
                MOD_03._render_photo_beat(task)
                self.assertTrue(out_mp4.exists(), f"Missing output for {style}")

                cap = cv2.VideoCapture(str(out_mp4))
                self.assertTrue(cap.isOpened())
                self.assertEqual(int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), 1080)
                self.assertEqual(int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)), 1920)
                self.assertEqual(int(cap.get(cv2.CAP_PROP_FRAME_COUNT)), 30)
                ok0, f0 = cap.read()
                cap.set(cv2.CAP_PROP_POS_FRAMES, 29)
                ok29, f29 = cap.read()
                cap.release()
                self.assertTrue(ok0 and ok29)

                for tag, frame in (("first", f0), ("last", f29)):
                    self.assertGreater(float(np.std(frame[:192])), 15.0, f"{style} {tag} top bar")
                    self.assertGreater(float(np.std(frame[-192:])), 15.0, f"{style} {tag} bottom bar")

    def test_shorts_mega_engineering_preset_enables_motion_diagrams(self) -> None:
        preset = next((p for p in BUILTIN_PRESETS if p.get("id") == "shorts_mega_engineering"), None)
        self.assertIsNotNone(preset, "shorts_mega_engineering preset missing")
        assert preset is not None
        self.assertTrue(preset.get("enable_motion_diagrams"))
        self.assertAlmostEqual(float(preset.get("motion_diagram_ratio", 0.0)), 0.45, places=2)


if __name__ == "__main__":
    unittest.main()
