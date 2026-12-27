"""Unit and integration tests for Fase S6 (Gemini TTS, 30 Voices, Multi-Speaker, & Fallback)."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import server as studio_server
import studio.config as cfg
from src.schemas import BriefConfig
from src.tts_parser import (
    VALID_VOCAL_TAGS,
    chunk_turns_for_gemini,
    parse_script_turns,
    strip_tts_markup,
)
from studio.gemini_pool import GeminiKeyPool, pcm_to_wav_bytes


class TestFaseS6(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.p1 = patch.object(cfg, "DATA_DIR", self.tmp_dir)
        self.p2 = patch.object(cfg, "GEMINI_KEYS_PATH", self.tmp_dir / "gemini_keys.json")
        self.p3 = patch.object(cfg, "STUDIO_SETTINGS_PATH", self.tmp_dir / "studio_settings.json")
        self.p1.start()
        self.p2.start()
        self.p3.start()

    def tearDown(self) -> None:
        self.p3.stop()
        self.p2.stop()
        self.p1.stop()
        self._tmp.cleanup()

    def test_tts_parser_single_dialogue_chunking_and_strip(self) -> None:
        dialogue = (
            "Speaker 1: Three minutes from the Moon, an alarm rang. <short pause>\n"
            "Speaker 1: The console flashed 1202.\n"
            "Speaker 2: Keep going, we are go on that alarm! <breath>\n"
            "Speaker 1: [dramatic] Eagle landed safely."
        )
        mode, turns = parse_script_turns(dialogue)
        self.assertEqual(mode, "dialogue")
        self.assertEqual(len(turns), 3)  # Consecutive Speaker 1 lines merged
        self.assertIn("<short pause>", turns[0]["text"])

        chunks = chunk_turns_for_gemini(turns, max_chars=4500, is_dialogue=True)
        self.assertEqual(len(chunks), 1)
        self.assertLessEqual(len(chunks[0]["speakers"]), 2)

        # Long script chunking <= 4500 without truncation
        long_text = " ".join(["This is a factual documentary sentence about Apollo 11."] * 180)
        m_single, t_single = parse_script_turns(long_text)
        self.assertEqual(m_single, "single")
        long_chunks = chunk_turns_for_gemini(t_single, max_chars=4500, is_dialogue=False)
        self.assertGreaterEqual(len(long_chunks), 2)
        for ch in long_chunks:
            self.assertLessEqual(len(ch["text"]), 4500)

        stripped = strip_tts_markup(dialogue)
        self.assertNotIn("Speaker 1:", stripped)
        self.assertNotIn("Speaker 2:", stripped)
        self.assertNotIn("<short pause>", stripped)
        self.assertNotIn("<breath>", stripped)
        self.assertNotIn("[dramatic]", stripped)
        self.assertIn("Three minutes from the Moon", stripped)

    def test_pcm_to_wav_and_pool_tts_failover(self) -> None:
        fake_pcm = b"\x00\x01" * 2400
        wav_bytes = pcm_to_wav_bytes(fake_pcm, sample_rate=24000)
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            self.assertEqual(wf.getframerate(), 24000)
            self.assertEqual(wf.getnchannels(), 1)
            self.assertEqual(wf.getsampwidth(), 2)

        cfg.add_key("K1", "AIzaTTSKeyOne1111", priority=1)
        cfg.add_key("K2", "AIzaTTSKeyTwo2222", priority=2)

        seen_configs: list[dict] = []

        def fake_tts_caller(api_key, model, text, speech_config):
            seen_configs.append(speech_config)
            if api_key == "AIzaTTSKeyOne1111":
                raise RuntimeError("429 RESOURCE_EXHAUSTED")
            return fake_pcm

        pool = GeminiKeyPool()
        out = pool.generate_tts_pcm(
            text="Speaker 1: Hello\nSpeaker 2: Hi",
            tts_mode="dialogue",
            speaker_voices={"Speaker 1": "Charon", "Speaker 2": "Leda"},
            tts_style="1960s Documentary",
            tts_caller=fake_tts_caller,
        )
        self.assertEqual(out, fake_pcm)
        self.assertIn("multiSpeakerVoiceConfig", seen_configs[-1])

    def test_flask_voices_catalog_and_backward_compat(self) -> None:
        self.assertEqual(len(cfg.GEMINI_VOICES_FEMALE), 14)
        self.assertEqual(len(cfg.GEMINI_VOICES_MALE), 16)
        self.assertEqual(len(cfg.GEMINI_VOICES_ALL), 30)
        self.assertIn("<short pause>", VALID_VOCAL_TAGS)

        app = studio_server.create_app()
        client = app.test_client()
        r = client.get("/api/briefs/voices")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertEqual(len(data["gemini_tts"]["female"]), 14)
        self.assertEqual(len(data["gemini_tts"]["male"]), 16)
        self.assertEqual(len(data["gemini_tts"]["all"]), 30)

        for ep in ("ep00_smoke_test", "ep01_e2e_test", "ep02_shorts_test"):
            b = BriefConfig.model_validate(
                {
                    "episode_id": ep,
                    "title": f"Legacy {ep}",
                    "topic": "Historical engineering documentary",
                    "target_duration_minutes": 2.0,
                    "era_context": "1960s",
                    "search_era_keywords": ["apollo", "nasa"],
                }
            )
            self.assertEqual(b.tts_provider, "edge_tts")
            self.assertEqual(b.tts_mode, "single")


if __name__ == "__main__":
    unittest.main()
