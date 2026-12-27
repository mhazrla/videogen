"""Unit tests for Bundled Font Manager, Smart Subtitle Styler, and ASS Burn-in."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.font_manager import get_subtitle_font, get_subtitle_font_posix
from src.overlay_builder import build_subtitle_ass
from src.schemas import BriefConfig
from src.subtitle_styler import (
    build_capcut_richtext_spans,
    build_karaoke_chunks,
    compute_highlight_spans,
    format_ass_highlighted_text,
    load_or_estimate_word_timestamps,
    sanitize_subtitle_text,
    wrap_subtitle_lines,
)


class TestSubtitleStylerAndFonts(unittest.TestCase):
    def test_sanitize_subtitle_text_fixes_spacing_bugs(self) -> None:
        self.assertEqual(sanitize_subtitle_text("A 235 -foot wrought -iron trough"), "A 235-foot wrought-iron trough")
        self.assertEqual(sanitize_subtitle_text("It weighs 1 ,450 tons ."), "It weighs 1,450 tons.")
        self.assertEqual(sanitize_subtitle_text("19th -century canal 's edge"), "19th-century canal's edge")

    def test_wrap_subtitle_lines_respects_orientation_limits(self) -> None:
        long_text = "The 235-foot wrought-iron trough holds 800 tons of water above the river."
        wrapped_land = wrap_subtitle_lines(long_text, "landscape")
        lines_land = wrapped_land.split("\n")
        self.assertLessEqual(len(lines_land), 2)
        for ln in lines_land:
            self.assertLessEqual(len(ln), 42)

        short_portrait = "The 235-foot trough holds 800 tons."
        wrapped_port = wrap_subtitle_lines(short_portrait, "portrait")
        lines_port = wrapped_port.split("\n")
        self.assertLessEqual(len(lines_port), 2)

    def test_highlight_spans_contiguous_non_overlapping_and_accented(self) -> None:
        txt = "The 235-foot wrought-iron trough holds 800 tons."
        spans = compute_highlight_spans(txt)
        self.assertGreaterEqual(len(spans), 2)

        # Verify contiguous [0, len(txt)] with zero gaps/overlaps
        cursor = 0
        reconstructed = ""
        accent_texts: list[str] = []
        for sp in spans:
            self.assertEqual(sp["start"], cursor)
            self.assertGreater(sp["end"], sp["start"])
            cursor = sp["end"]
            reconstructed += sp["text"]
            if sp["style"] == "accent":
                accent_texts.append(sp["text"].lower())
        self.assertEqual(cursor, len(txt))
        self.assertEqual(reconstructed, txt)
        self.assertTrue(any("235-foot" in t or "800 tons" in t or "wrought-iron" in t for t in accent_texts))

        # Fallback: sentence without numbers/technical terms still gets 1 strongest word
        plain_txt = "Something extraordinary happened overnight."
        plain_spans = compute_highlight_spans(plain_txt)
        self.assertTrue(any(sp["style"] == "accent" for sp in plain_spans))

    def test_capcut_richtext_spans_cover_full_range(self) -> None:
        txt = "The 1,450-ton hydraulic pivot rotated 90 degrees."
        styles = build_capcut_richtext_spans(
            txt,
            font_size=5.5,
            base_font_path="C:/fonts/Montserrat-SemiBold.ttf",
            bold_font_path="C:/fonts/Montserrat-Bold.ttf",
        )
        self.assertGreaterEqual(len(styles), 2)
        cursor = 0
        for st in styles:
            self.assertEqual(st["range"][0], cursor)
            self.assertGreater(st["range"][1], st["range"][0])
            cursor = st["range"][1]
        self.assertEqual(cursor, len(txt))

    def test_font_manager_resolves_bundled_or_fallback_ttf(self) -> None:
        p = get_subtitle_font("semibold")
        self.assertTrue(p.exists())
        self.assertNotIn("\\", get_subtitle_font_posix("bold"))

        with tempfile.TemporaryDirectory() as tmp:
            fb = get_subtitle_font("semibold", fonts_dir=Path(tmp), allow_download=False)
            self.assertTrue(fb.exists())

    def test_build_subtitle_ass_emits_highlight_tags_and_clean_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            srt = tmp_dir / "narasi.srt"
            ass = tmp_dir / "narasi.ass"
            srt.write_text(
                "1\n00:00:00,000 --> 00:00:03,000\nThe 235 -foot trough holds 1 ,450 tons .\n",
                encoding="utf-8",
            )
            out = build_subtitle_ass(srt, ass, canvas_format="portrait")
            content = out.read_text(encoding="utf-8")
            self.assertIn("Outline", content)
            self.assertIn(r"{\b1\c&H0B9EF5&}", content)
            self.assertIn("235-foot", content)
            self.assertIn("1,450", content)
            self.assertNotIn("235 -foot", content)
            self.assertIn(r"{\b1\c&H0B9EF5&}", format_ass_highlighted_text("235-foot trough"))

    def test_build_karaoke_chunks_active_word_progression_and_spans(self) -> None:
        words = [
            {"word": "In", "start": 0.04, "end": 0.18},
            {"word": "Manchester,", "start": 0.18, "end": 0.62},
            {"word": "a", "start": 0.64, "end": 0.72},
            {"word": "235-foot", "start": 0.72, "end": 1.20},
            {"word": "trough", "start": 1.22, "end": 1.65},
            {"word": "rotates.", "start": 1.66, "end": 2.10},
        ]
        frames = build_karaoke_chunks(words, max_words=4, max_chars_per_line=20, max_lines=2)
        self.assertEqual(len(frames), len(words))

        prev_end = 0.0
        for idx, (w_obj, fr) in enumerate(zip(words, frames)):
            self.assertGreaterEqual(fr["start"], prev_end - 1e-6)
            self.assertGreater(fr["end"], fr["start"])
            prev_end = fr["end"]
            self.assertEqual(fr["active_word"], w_obj["word"])

            st, en = fr["active_span"]
            txt = fr["text"]
            self.assertEqual(txt[st:en], w_obj["word"])

            # Verify spans cover [0, len(txt)] without gaps/overlaps
            cursor = 0
            accent_count = 0
            for sp in fr["spans"]:
                self.assertEqual(sp["start"], cursor)
                self.assertGreater(sp["end"], sp["start"])
                cursor = sp["end"]
                if sp["style"] == "accent":
                    accent_count += 1
                    self.assertEqual(sp["text"], w_obj["word"])
            self.assertEqual(cursor, len(txt))
            self.assertEqual(accent_count, 1)

    def test_load_or_estimate_word_timestamps_json_and_srt_fallback(self) -> None:
        import json

        with tempfile.TemporaryDirectory() as tmp:
            ep = Path(tmp)
            (ep / "narasi.srt").write_text(
                "1\n00:00:00,000 --> 00:00:02,000\nThe 235 -foot trough holds 800 tons .\n",
                encoding="utf-8",
            )
            # Fallback SRT estimation when word_timestamps.json is missing
            est = load_or_estimate_word_timestamps(ep)
            self.assertEqual([w["word"] for w in est], ["The", "235-foot", "trough", "holds", "800", "tons."])
            self.assertAlmostEqual(est[0]["start"], 0.0, places=2)
            self.assertAlmostEqual(est[-1]["end"], 2.0, places=2)

            # Direct read when word_timestamps.json exists
            wt_data = [
                {"word": "Custom", "start": 0.1, "end": 0.5},
                {"word": "word", "start": 0.5, "end": 0.9},
            ]
            (ep / "word_timestamps.json").write_text(json.dumps(wt_data), encoding="utf-8")
            loaded = load_or_estimate_word_timestamps(ep)
            self.assertEqual(len(loaded), 2)
            self.assertEqual(loaded[0]["word"], "Custom")

    def test_build_subtitle_ass_karaoke_mode_emits_per_word_dialogue_and_tags(self) -> None:
        import json

        with tempfile.TemporaryDirectory() as tmp:
            ep = Path(tmp)
            srt = ep / "narasi.srt"
            ass = ep / "subtitles.ass"
            srt.write_text("1\n00:00:00,000 --> 00:00:01,500\nIron trough swings.\n", encoding="utf-8")
            (ep / "word_timestamps.json").write_text(
                json.dumps([
                    {"word": "Iron", "start": 0.0, "end": 0.4},
                    {"word": "trough", "start": 0.4, "end": 0.9},
                    {"word": "swings.", "start": 0.9, "end": 1.5},
                ]),
                encoding="utf-8",
            )
            out = build_subtitle_ass(srt, ass, canvas_format="portrait", highlight_mode="karaoke", episode_dir=ep)
            dialogues = [ln for ln in out.read_text(encoding="utf-8").splitlines() if ln.startswith("Dialogue:")]
            self.assertEqual(len(dialogues), 3)
            self.assertIn(r"{\b1\c&H0B9EF5&}Iron{\r}", dialogues[0])
            self.assertIn(r"{\b1\c&H0B9EF5&}trough{\r}", dialogues[1])
            self.assertIn(r"{\b1\c&H0B9EF5&}swings.{\r}", dialogues[2])

    def test_youtube_subtitle_policy_defaults_16_9_vs_9_16(self) -> None:
        land = BriefConfig(
            episode_id="ep_land",
            title="Landscape Doc",
            topic="Canal engineering",
            era_context="1894",
            search_era_keywords=["canal"],
            target_duration_minutes=5.0,
            canvas_format="landscape",
            upload_target="youtube_main",
        )
        self.assertFalse(land.burn_subtitles)
        self.assertEqual(land.subtitle_highlight_mode, "none")
        self.assertFalse(land.capcut_include_subtitles)

        port = BriefConfig(
            episode_id="ep_port",
            title="Shorts Doc",
            topic="Canal engineering",
            era_context="1894",
            search_era_keywords=["canal"],
            target_duration_minutes=0.75,
            canvas_format="portrait",
            upload_target="youtube_shorts",
        )
        self.assertTrue(port.burn_subtitles)
        self.assertEqual(port.subtitle_highlight_mode, "karaoke")
        self.assertTrue(port.capcut_include_subtitles)


if __name__ == "__main__":
    unittest.main()
