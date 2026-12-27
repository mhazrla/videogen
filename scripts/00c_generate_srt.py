"""Stage 00c: Transcribe vo.wav to narasi.srt using faster-whisper with 8-12 words per block."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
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


def sanitize_subtitle_text(text: str) -> str:
    """Clean stray spaces before punctuation/hyphens and common Whisper ironwork mishearings."""
    out = re.sub(r"(\d)\s+,\s*(\d{3})\b", r"\1,\2", text or "")
    out = re.sub(r"(\d),\s+(\d{3})\b", r"\1,\2", out)
    out = re.sub(r"\s+([,.\-;:!?])", r"\1", out)
    out = re.sub(r"-\s+([A-Za-z0-9])", r"-\1", out)
    out = re.sub(r"\brod-iron\b", "wrought-iron", out, flags=re.IGNORECASE)
    out = re.sub(r"\b(?:ESME|ASME|ASMA|SMET)\s*A?\s*7\.1\b", "ASME A17.1", out, flags=re.IGNORECASE)
    out = re.sub(r"\b(?:ESME|ASME|ASMA|SMET)[\s\-]*A\s*17\.1\b", "ASME A17.1", out, flags=re.IGNORECASE)
    out = re.sub(r"\b(?:ESME|ASMA|SMET)[\s\-]*17\.1\b", "ASME A17.1", out, flags=re.IGNORECASE)
    out = re.sub(r"\bESME\b", "ASME", out, flags=re.IGNORECASE)
    out = re.sub(r"\bEN\s*115[\s\-]+1\b", "EN 115-1", out, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", out).strip()


def merge_whisper_word_tokens(raw_tokens: list[WordToken]) -> list[WordToken]:
    """Merge Whisper split tokens like '235' + '-foot', '1,' + '450', or 'wrought' + '-iron'."""
    merged: list[WordToken] = []
    for tok in raw_tokens:
        txt = tok.text.strip()
        if not txt:
            continue
        if merged:
            prev = merged[-1]
            # Merge hyphen continuations: "235" + "-foot", "235-" + "foot", "19th" + "-century"
            if txt.startswith("-") or prev.text.endswith("-"):
                prev.text = sanitize_subtitle_text(f"{prev.text}{txt}")
                prev.end = max(prev.end, tok.end)
                continue
            # Merge split thousands numbers: "1," + "450" or "1" + ",450"
            if (re.fullmatch(r"\d{1,3},", prev.text) and re.match(r"^\d{3}\b", txt)) or (
                re.fullmatch(r"\d{1,3}", prev.text) and re.match(r"^,\d{3}\b", txt)
            ):
                prev.text = sanitize_subtitle_text(f"{prev.text}{txt}")
                prev.end = max(prev.end, tok.end)
                continue
            # Merge standalone punctuation onto previous token
            if re.fullmatch(r"[,.;:!?]+", txt):
                prev.text = sanitize_subtitle_text(f"{prev.text}{txt}")
                prev.end = max(prev.end, tok.end)
                continue
        cleaned = sanitize_subtitle_text(txt)
        if cleaned:
            st = max(0.0, float(tok.start))
            en = max(st + 0.02, float(tok.end))
            merged.append(WordToken(text=cleaned, start=st, end=en))

    # Collapse domain-specific multi-token Whisper mishearings (e.g. 'ESME A 7.1' -> 'ASME A17.1')
    normalized: list[WordToken] = []
    i = 0
    while i < len(merged):
        if i + 2 < len(merged):
            tri = f"{merged[i].text} {merged[i + 1].text} {merged[i + 2].text}"
            if re.fullmatch(r"(?:ESME|ASME|ASMA|SMET)\s+A\s+(?:7\.1|17\.1)([,.;:!?]*)", tri, flags=re.IGNORECASE):
                punct = re.search(r"([,.;:!?]*)$", merged[i + 2].text).group(1)  # type: ignore[union-attr]
                normalized.append(WordToken(text="ASME", start=merged[i].start, end=merged[i + 1].end))
                normalized.append(WordToken(text=f"A17.1{punct}", start=merged[i + 1].end, end=merged[i + 2].end))
                i += 3
                continue
        if i + 1 < len(merged):
            duo = f"{merged[i].text} {merged[i + 1].text}"
            if re.fullmatch(r"(?:ESME|ASME|ASMA|SMET)\s+A?(?:7\.1|17\.1)([,.;:!?]*)", duo, flags=re.IGNORECASE):
                punct = re.search(r"([,.;:!?]*)$", merged[i + 1].text).group(1)  # type: ignore[union-attr]
                normalized.append(WordToken(text="ASME", start=merged[i].start, end=merged[i].end))
                normalized.append(WordToken(text=f"A17.1{punct}", start=merged[i + 1].start, end=merged[i + 1].end))
                i += 2
                continue
        normalized.append(merged[i])
        i += 1
    return normalized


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
            text = sanitize_subtitle_text(" ".join(w.text for w in current))
            blocks.append((current[0].start, current[-1].end, text))
            current = []

    if current:
        text = sanitize_subtitle_text(" ".join(w.text for w in current))
        if blocks and len(current) < 4:
            # Merge tiny trailing fragment into previous block if total <= max_words + 2
            prev_start, _, prev_text = blocks[-1]
            prev_words = prev_text.split()
            if len(prev_words) + len(current) <= max_words + 2:
                blocks[-1] = (prev_start, current[-1].end, sanitize_subtitle_text(f"{prev_text} {text}"))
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
    word_ts_path = episode_dir / "word_timestamps.json"

    if not brief_path.exists():
        raise FileNotFoundError(f"brief.json not found at {brief_path}")
    if not vo_path.exists():
        raise FileNotFoundError(f"vo.wav not found at {vo_path}")

    if (
        srt_path.exists()
        and srt_path.stat().st_size > 0
        and word_ts_path.exists()
        and word_ts_path.stat().st_size > 0
        and not force
    ):
        logger.info("Idempotent skip: narasi.srt and word_timestamps.json already exist and are non-empty.")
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

    raw_words: list[WordToken] = []
    for seg in segments:
        if not seg.words:
            continue
        for w in seg.words:
            clean_w = w.word.strip()
            if clean_w:
                raw_words.append(WordToken(text=clean_w, start=float(w.start), end=float(w.end)))

    words = merge_whisper_word_tokens(raw_words)
    if not words:
        raise RuntimeError("faster-whisper produced no word timestamps from vo.wav.")

    word_ts_payload = [
        {"word": w.text, "start": round(w.start, 3), "end": round(w.end, 3)}
        for w in words
    ]
    word_ts_path.write_text(
        json.dumps(word_ts_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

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
            text=sanitize_subtitle_text(text),
        )
        subs.append(item)

    subs.save(str(srt_path), encoding="utf-8")
    logger.info(
        "Saved narasi.srt (%d blocks) and word_timestamps.json (%d words, audio=%.2fs).",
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
