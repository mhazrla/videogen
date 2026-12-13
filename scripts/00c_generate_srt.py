"""Stage 00c: Transcribe vo.wav to narasi.srt using faster-whisper with 8-12 words per block."""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pysrt
import torch
from faster_whisper import WhisperModel

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.schemas import BriefConfig

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("00c_generate_srt")

MIN_WORDS_PER_BLOCK = 8
MAX_WORDS_PER_BLOCK = 12
SHORTS_MIN_WORDS_PER_BLOCK = 3
SHORTS_MAX_WORDS_PER_BLOCK = 5


def get_srt_word_bounds(upload_target: str) -> tuple[int, int]:
    """Return (min_words, max_words) per SRT block based on upload_target."""
    if upload_target == "youtube_shorts":
        return SHORTS_MIN_WORDS_PER_BLOCK, SHORTS_MAX_WORDS_PER_BLOCK
    return MIN_WORDS_PER_BLOCK, MAX_WORDS_PER_BLOCK


@dataclass
class WordToken:
    text: str
    start: float
    end: float


def format_srt_time(seconds: float) -> pysrt.SubRipTime:
    ms_total = max(0, int(round(seconds * 1000)))
    hours = ms_total // 3_600_000
    ms_total %= 3_600_000
    minutes = ms_total // 60_000
    ms_total %= 60_000
    secs = ms_total // 1000
    millis = ms_total % 1000
    return pysrt.SubRipTime(hours=hours, minutes=minutes, seconds=secs, milliseconds=millis)


def group_words_into_srt_blocks(
    words: list[WordToken],
    min_words: int = MIN_WORDS_PER_BLOCK,
    max_words: int = MAX_WORDS_PER_BLOCK,
) -> list[tuple[float, float, str]]:
    """Group word tokens into 8-12 word subtitle blocks, respecting punctuation."""
    blocks: list[tuple[float, float, str]] = []
    current: list[WordToken] = []

    for tok in words:
        current.append(tok)
        count = len(current)
        ends_sentence = tok.text.endswith((".", "!", "?"))
        ends_clause = tok.text.endswith((",", ";", ":"))

        should_flush = False
        if count >= max_words:
            should_flush = True
        elif count >= min_words and (ends_sentence or ends_clause):
            should_flush = True
        elif ends_sentence and count >= 5:
            # Avoid stranding a short sentence across two unrelated sentences
            should_flush = True

        if should_flush:
            text = " ".join(w.text for w in current).strip()
            blocks.append((current[0].start, current[-1].end, text))
            current = []

    if current:
        text = " ".join(w.text for w in current).strip()
        if blocks and len(current) < 4:
            # Merge tiny trailing fragment into previous block if total <= max_words + 2
            prev_start, _, prev_text = blocks[-1]
            prev_words = prev_text.split()
            if len(prev_words) + len(current) <= max_words + 2:
                blocks[-1] = (prev_start, current[-1].end, f"{prev_text} {text}".strip())
                return blocks
        blocks.append((current[0].start, current[-1].end, text))

    return blocks


def load_audio_16k_mono(audio_path: Path) -> np.ndarray:
    """Decode audio file to 16kHz mono float32 numpy array via FFmpeg (avoids PyAV version conflicts)."""
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-threads",
        "0",
        "-i",
        str(audio_path),
        "-f",
        "f32le",
        "-ac",
        "1",
        "-acodec",
        "pcm_f32le",
        "-ar",
        "16000",
        "-",
    ]
    res = subprocess.run(cmd, capture_output=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg audio decode failed: {res.stderr.decode(errors='ignore')}")
    return np.frombuffer(res.stdout, dtype=np.float32)


def run(episode_dir: Path, force: bool = False, model_size: str | None = None) -> None:
    brief_path = episode_dir / "brief.json"
    vo_path = episode_dir / "vo.wav"
    srt_path = episode_dir / "narasi.srt"

    if not brief_path.exists():
        raise FileNotFoundError(f"brief.json not found at {brief_path}")
    if not vo_path.exists():
        raise FileNotFoundError(f"vo.wav not found at {vo_path}")

    if srt_path.exists() and srt_path.stat().st_size > 0 and not force:
        logger.info("Idempotent skip: narasi.srt already exists and is non-empty.")
        return

    brief = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))
    chosen_model = model_size or os.getenv("WHISPER_MODEL", "small")

    if torch.cuda.is_available():
        device = "cuda"
        compute_type = "float16"
    else:
        device = "cpu"
        compute_type = "int8"

    logger.info(
        "Loading faster-whisper model=%s (device=%s, compute_type=%s)...",
        chosen_model,
        device,
        compute_type,
    )
    model = WhisperModel(chosen_model, device=device, compute_type=compute_type)

    logger.info("Transcribing %s (language=%s)...", vo_path.name, brief.language)
    audio_array = load_audio_16k_mono(vo_path)
    segments, info = model.transcribe(
        audio_array,
        language=brief.language,
        word_timestamps=True,
        vad_filter=True,
    )

    words: list[WordToken] = []
    for seg in segments:
        if not seg.words:
            continue
        for w in seg.words:
            clean_w = w.word.strip()
            if clean_w:
                words.append(WordToken(text=clean_w, start=float(w.start), end=float(w.end)))

    if not words:
        raise RuntimeError("faster-whisper produced no word timestamps from vo.wav.")

    min_w, max_w = get_srt_word_bounds(brief.upload_target)
    blocks = group_words_into_srt_blocks(words, min_words=min_w, max_words=max_w)
    subs = pysrt.SubRipFile()
    for idx, (start_sec, end_sec, text) in enumerate(blocks, start=1):
        # Ensure strictly non-overlapping, positive duration
        if end_sec <= start_sec:
            end_sec = start_sec + 0.2
        item = pysrt.SubRipItem(
            index=idx,
            start=format_srt_time(start_sec),
            end=format_srt_time(end_sec),
            text=text,
        )
        subs.append(item)

    subs.save(str(srt_path), encoding="utf-8")
    logger.info(
        "Saved narasi.srt (%d subtitle blocks from %d words, audio=%.2fs).",
        len(subs),
        len(words),
        getattr(info, "duration", 0.0),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Transcribe vo.wav into narasi.srt.")
    parser.add_argument("--episode", required=True, type=Path, help="Path to episode directory")
    parser.add_argument("--force", action="store_true", help="Overwrite existing narasi.srt")
    parser.add_argument("--model", default=None, help="Whisper model size (default: small)")
    args = parser.parse_args()

    run(args.episode.resolve(), force=args.force, model_size=args.model)


if __name__ == "__main__":
    main()
