"""Unit tests for Patch S12.1 (Topic Relevance Gate, Anti-ProcessFlow Spam, Decimal Fix, ASME Aligner)."""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

from src.diagram_planner import select_diagram_beats
from src.visual_guardrail import check_topic_relevance


def _load_00c():
    p = Path(__file__).resolve().parent.parent / "scripts" / "00c_generate_srt.py"
    spec = importlib.util.spec_from_file_location("stage_00c", p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["stage_00c"] = mod
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


class TestPatchS121(unittest.TestCase):
    def test_topic_relevance_gate_blocks_off_topic_domains(self) -> None:
        esc_ctx = "Why Escalator Steps Disappear Flat (EN 115-1 and ASME A17.1)"
        self.assertIsNotNone(check_topic_relevance("Artist's impression of the black hole inside NGC", esc_ctx))
        self.assertIsNotNone(check_topic_relevance("Barton Swing Bridge over Manchester Ship Canal", esc_ctx))
        self.assertIsNotNone(check_topic_relevance("Acueducto de Segovia Roman aqueduct", esc_ctx))
        self.assertIsNotNone(check_topic_relevance("Anderten canal lock barge", esc_ctx))
        self.assertIsNone(check_topic_relevance("Empty subway escalator truss and roller chain sprocket", esc_ctx))

        # Allowed when topic actually matches
        self.assertIsNone(
            check_topic_relevance("Barton Swing Bridge over Manchester Ship Canal", "Barton Swing Aqueduct Canal")
        )
        self.assertIsNone(
            check_topic_relevance("Artist's impression of the black hole", "Astronomy and Black Hole Physics")
        )

    def test_scale_comparison_and_metric_counter_preserve_decimals(self) -> None:
        sc_text = Path("remotion/src/templates/ScaleComparison.tsx").read_text(encoding="utf-8")
        mc_text = Path("remotion/src/templates/MetricCounter.tsx").read_text(encoding="utf-8")
        self.assertIn("inferDecimals", sc_text)
        self.assertIn("minimumFractionDigits", sc_text)
        self.assertNotIn("Math.round(displayVal)", sc_text)
        self.assertIn("inferDecimals", mc_text)
        self.assertIn("minimumFractionDigits", mc_text)

    def test_anti_process_flow_spam_and_beat1_hook(self) -> None:
        beats = [
            {"beat_index": i + 1, "duration_sec": 5.0, "narration_text": f"First step {i} triggers process cycle and sequence."}
            for i in range(20)
        ]
        selected = select_diagram_beats(beats, target_ratio=0.55, upload_target="youtube_main")
        self.assertTrue(all(s["beat_index"] != 1 for s in selected))
        pf_count = sum(1 for s in selected if s["template"] == "process_flow")
        self.assertLessEqual(pf_count, max(2, int(len(selected) * 0.20)))
        for i in range(1, len(selected)):
            self.assertFalse(
                selected[i]["template"] == "process_flow" and selected[i - 1]["template"] == "process_flow",
                "Consecutive process_flow beats must never occur",
            )

    def test_00c_normalizes_asme_a17_1_and_en_115_1(self) -> None:
        mod00c = _load_00c()
        self.assertEqual(
            mod00c.sanitize_subtitle_text("Under ESME A 7.1 and EN 115 1 tolerances."),
            "Under ASME A17.1 and EN 115-1 tolerances.",
        )
        self.assertEqual(
            mod00c.sanitize_subtitle_text("Meets ASMA-17.1 deceleration limits."),
            "Meets ASME A17.1 deceleration limits.",
        )
        tokens = [
            mod00c.WordToken("Under", 0.0, 0.2),
            mod00c.WordToken("ESME", 0.2, 0.4),
            mod00c.WordToken("A", 0.4, 0.5),
            mod00c.WordToken("7.1,", 0.5, 0.8),
        ]
        merged = mod00c.merge_whisper_word_tokens(tokens)
        self.assertEqual([t.text for t in merged], ["Under", "ASME", "A17.1,"])


if __name__ == "__main__":
    unittest.main()
