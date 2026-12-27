"""Unit tests for Kokoro-82M (kokoro-onnx) TTS integration."""

from __future__ import annotations

import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

from src.schemas import BriefConfig
from src.tts_kokoro import (
    DEFAULT_KOKORO_SPEED,
    DEFAULT_KOKORO_VOICE,
    chunk_text_for_kokoro,
    parse_voice_spec,
    resolve_voice_embedding,
    synthesize_kokoro_wav,
)
from studio.profiles import ChannelProfile


class _FakeKokoro:
    def __init__(self) -> None:
        self.voices = {
            "am_michael": np.full((1, 256), 1.0, dtype=np.float32),
            "bm_george": np.full((1, 256), 3.0, dtype=np.float32),
        }

    def get_voice_style(self, name: str) -> np.ndarray:
        return self.voices[name]

    def create(
        self,
        text: str,
        voice: str | np.ndarray,
        speed: float = 1.0,
        lang: str = "en-us",
    ) -> tuple[np.ndarray, int]:
        n_samples = max(2400, min(24000, len(text) * 120))
        t = np.linspace(0.0, 1.0, n_samples, endpoint=False, dtype=np.float32)
        samples = 0.2 * np.sin(2.0 * np.pi * 220.0 * t).astype(np.float32)
        return samples, 24000


class TestKokoroTTS(unittest.TestCase):
    def test_parse_voice_spec_single_and_blend(self) -> None:
        self.assertEqual(parse_voice_spec("am_michael"), [("am_michael", 1.0)])

        blend = parse_voice_spec("blend:am_michael:0.65,bm_george:0.35")
        self.assertEqual(len(blend), 2)
        self.assertEqual(blend[0][0], "am_michael")
        self.assertAlmostEqual(blend[0][1], 0.65, places=6)
        self.assertEqual(blend[1][0], "bm_george")
        self.assertAlmostEqual(blend[1][1], 0.35, places=6)

        norm_blend = parse_voice_spec("blend:am_michael:3,bm_george:1")
        self.assertAlmostEqual(norm_blend[0][1], 0.75, places=6)
        self.assertAlmostEqual(norm_blend[1][1], 0.25, places=6)

        with self.assertRaises(ValueError):
            parse_voice_spec("")
        with self.assertRaises(ValueError):
            parse_voice_spec("blend:")
        with self.assertRaises(ValueError):
            parse_voice_spec("blend:am_michael:0")

    def test_resolve_voice_embedding_weighted_average(self) -> None:
        fake = _FakeKokoro()
        self.assertEqual(resolve_voice_embedding(fake, "am_michael"), "am_michael")

        vec = resolve_voice_embedding(fake, "blend:am_michael:0.65,bm_george:0.35")
        self.assertIsInstance(vec, np.ndarray)
        expected = 0.65 * 1.0 + 0.35 * 3.0  # 1.70
        self.assertTrue(np.allclose(vec, expected, atol=1e-5))

    def test_smart_documentary_chunking_limits(self) -> None:
        short_para = (
            "Escalators run at 0.5 meters per second. "
            "That equals 100 feet per minute. "
            "Every step rides on four steel wheels along two separate tracks, "
            "forcing the risers to flatten smoothly at the comb plate."
        )
        chunks = chunk_text_for_kokoro(short_para)
        self.assertGreaterEqual(len(chunks), 1)
        for ch in chunks:
            self.assertLessEqual(len(ch), 350)

        oversized = (
            "Under European safety standard EN 115-1, every commercial escalator handrail must be driven "
            "by rubber friction rollers calibrated to travel between zero and two percent faster than the "
            "chain-driven metal steps, because metal drive chains experience virtually zero slip on their "
            "precision steel sprockets while vulcanized rubber handrails gradually stretch, compress, and wear "
            "over millions of continuous passenger cycles in busy transit stations around the world."
        )
        self.assertGreater(len(oversized), 350)
        split_chunks = chunk_text_for_kokoro(oversized)
        self.assertGreaterEqual(len(split_chunks), 2)
        for ch in split_chunks:
            self.assertLessEqual(len(ch), 350)

    def test_synthesize_kokoro_wav_produces_valid_48k_pcm16_wav(self) -> None:
        fake = _FakeKokoro()
        text = (
            "Every time you step onto an escalator, a hidden second rail flattens the stairs.\n\n"
            "Meanwhile, the rubber handrail deliberately outruns your feet by up to two percent."
        )
        with tempfile.TemporaryDirectory() as tmp:
            out_wav = Path(tmp) / "sample.wav"
            synthesize_kokoro_wav(
                text=text,
                out_wav=out_wav,
                voice=DEFAULT_KOKORO_VOICE,
                speed=DEFAULT_KOKORO_SPEED,
                target_sample_rate=48000,
                kokoro_engine=fake,
            )
            self.assertTrue(out_wav.exists())
            self.assertGreater(out_wav.stat().st_size, 1000)
            with wave.open(str(out_wav), "rb") as wf:
                self.assertEqual(wf.getnchannels(), 1)
                self.assertEqual(wf.getsampwidth(), 2)
                self.assertEqual(wf.getframerate(), 48000)
                self.assertGreater(wf.getnframes(), 48000)

    def test_schema_and_profile_support_kokoro_provider(self) -> None:
        brief = BriefConfig(
            episode_id="ep_kokoro_test",
            title="Kokoro Test",
            topic="Testing Kokoro TTS provider schema support",
            target_duration_minutes=5.0,
            era_context="Modern industrial engineering",
            search_era_keywords=["escalator mechanism"],
            tts_provider="kokoro",
            tts_voice="blend:am_michael:0.65,bm_george:0.35",
            tts_speed=0.96,
        )
        self.assertEqual(brief.tts_provider, "kokoro")
        self.assertEqual(brief.tts_voice, "blend:am_michael:0.65,bm_george:0.35")
        self.assertAlmostEqual(brief.tts_speed, 0.96)

        profile = ChannelProfile(
            id="kokoro_doc",
            name="Kokoro Documentary",
            tts_provider="kokoro",
            tts_voice="bm_george",
            tts_speed=0.95,
        )
        self.assertEqual(profile.tts_provider, "kokoro")
        self.assertEqual(profile.tts_voice, "bm_george")
        self.assertAlmostEqual(profile.tts_speed, 0.95)


if __name__ == "__main__":
    unittest.main()
