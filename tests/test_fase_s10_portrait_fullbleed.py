"""Unit tests for Patch S10.7: Hard 100% Full-Bleed 9:16 Portrait Framing & Subtitle Hygiene."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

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


MOD_03 = _load_script("s03_fb", "scripts/03_compose_beats.py")
MOD_00C = _load_script("s00c_hyg", "scripts/00c_generate_srt.py")


class TestPortraitFullBleedS107(unittest.TestCase):
    def test_super_wide_3_to_1_image_has_zero_letterbox_bars_in_portrait(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img_path = root / "wide_3_to_1.jpg"
            # 2400x800 (3:1) image with high-contrast vertical & horizontal detail edge-to-edge
            im = Image.new("RGB", (2400, 800), (40, 120, 180))
            draw = ImageDraw.Draw(im)
            for x in range(0, 2400, 120):
                draw.rectangle([x, 0, x + 60, 800], fill=(210, 160, 70))
            for y in range(0, 800, 80):
                draw.line([(0, y), (2400, y)], fill=(20, 40, 90), width=6)
            im.save(img_path, quality=95)

            # 1) _prepare_photo_canvas must be 1080x1920 with non-uniform content in top 10% and bottom 10%
            canvas = MOD_03._prepare_photo_canvas(
                img_path,
                1080,
                1920,
                apply_default_vignette=False,
                prevent_pillarbox=True,
                portrait_framing="smart_crop_pan",
            )
            self.assertEqual(canvas.shape, (1920, 1080, 3))
            top_10 = canvas[:192, :, :]
            bot_10 = canvas[-192:, :, :]
            self.assertGreater(float(np.std(top_10)), 15.0, "Top 10% looks like a uniform letterbox bar")
            self.assertGreater(float(np.std(bot_10)), 15.0, "Bottom 10% looks like a uniform letterbox bar")

            # 2) Full _render_photo_beat produces 1080x1920 video with full-bleed first & last frames
            out_mp4 = root / "beat_wide.mp4"
            task = MOD_03.BeatRenderTask(
                beat_index=1,
                n_frames=30,
                width=1080,
                height=1920,
                media_path=img_path,
                media_type="image",
                camera_motion="pan_right",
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
            )
            MOD_03._render_photo_beat(task)
            self.assertTrue(out_mp4.exists())

            cap = cv2.VideoCapture(str(out_mp4))
            try:
                ok, frame0 = cap.read()
                self.assertTrue(ok and frame0 is not None)
                self.assertEqual(frame0.shape, (1920, 1080, 3))
                self.assertGreater(float(np.std(frame0[:192, :, :])), 12.0)
                self.assertGreater(float(np.std(frame0[-192:, :, :])), 12.0)
            finally:
                cap.release()

    def test_subtitle_hygiene_sanitizes_spacing_and_wrought_iron(self) -> None:
        raw = "Built from rod -iron in the 19th -century , holding 1 ,450 tons ."
        cleaned = MOD_00C.sanitize_subtitle_text(raw)
        self.assertIn("wrought-iron", cleaned)
        self.assertIn("19th-century,", cleaned)
        self.assertIn("1,450", cleaned)
        self.assertNotIn(" ,", cleaned)
        self.assertNotIn(" .", cleaned)
        self.assertNotIn(" -", cleaned)


if __name__ == "__main__":
    unittest.main()
