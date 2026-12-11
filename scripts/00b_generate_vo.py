"""Stage 00b: Render narasi.txt to loudness-normalized vo.wav using edge-tts and FFmpeg."""

from __future__ import annotations

import argparse
import asyncio
import logging
import re
import subprocess
import sys
import time
from pathlib import Path

import edge_tts

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.schemas import BriefConfig

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("00b_generate_vo")

MAX_CHARS_PER_CHUNK = 1500
PARAGRAPH_PAUSE_SEC = 0.5
CHAPTER_PAUSE_SEC = 1.2
SAMPLE_RATE = 48000


def split_paragraph_chunks(paragraph: str, max_chars: int = MAX_CHARS_PER_CHUNK) -> list[str]:
    """Split a long paragraph into sentence-aligned chunks <= max_chars."""
    text = re.sub(r"\s+", " ", paragraph).strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    sentences = re.split(r"(?<=[.!?])\s+", text)
    chunks: list[str] = []
    current = ""
    for sent in sentences:
        if len(current) + len(sent) + 1 <= max_chars:
            current = f"{current} {sent}".strip()
        else:
            if current:
                chunks.append(current)
            if len(sent) <= max_chars:
                current = sent
            else:
                # Hard split only if a single sentence exceeds max_chars
                for i in range(0, len(sent), max_chars):
                    chunks.append(sent[i : i + max_chars])
                current = ""
    if current:
        chunks.append(current)
    return chunks


def parse_narration_structure(narration_text: str) -> list[list[list[str]]]:
    """Return chapters -> paragraphs -> chunks from narasi.txt."""
    raw = narration_text.replace("\r\n", "\n").strip()
    chapters_raw = [c.strip() for c in re.split(r"\n{3,}", raw) if c.strip()]
    structured: list[list[list[str]]] = []
    for ch in chapters_raw:
        paragraphs_raw = [p.strip() for p in re.split(r"\n{2,}", ch) if p.strip()]
        ch_paragraphs: list[list[str]] = []
        for p in paragraphs_raw:
            chunks = split_paragraph_chunks(p)
            if chunks:
                ch_paragraphs.append(chunks)
        if ch_paragraphs:
            structured.append(ch_paragraphs)
    return structured


async def _synthesize_chunk_async(text: str, voice: str, out_mp3: Path) -> None:
    communicate = edge_tts.Communicate(text=text, voice=voice)
    await communicate.save(str(out_mp3))


def synthesize_chunk_with_retry(
    text: str, voice: str, out_mp3: Path, max_retries: int = 4
) -> None:
    """Render a text chunk to mp3 via edge-tts with exponential backoff retries."""
    last_err: Exception | None = None
    for attempt in range(1, max_retries + 1):
        try:
            asyncio.run(_synthesize_chunk_async(text, voice, out_mp3))
            if out_mp3.exists() and out_mp3.stat().st_size > 0:
                return
            raise RuntimeError("edge-tts produced an empty audio file.")
        except Exception as exc:
            last_err = exc
            logger.warning(
                "edge-tts failed (attempt %d/%d) for %s: %s",
                attempt,
                max_retries,
                out_mp3.name,
                exc,
            )
            if attempt < max_retries:
                time.sleep(2.0 * attempt)
    raise RuntimeError(f"Failed to synthesize {out_mp3.name}: {last_err}")


def run_ffmpeg(cmd: list[str]) -> None:
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg failed:\n{' '.join(cmd)}\n{result.stderr}")


def create_silence_wav(out_wav: Path, duration_sec: float) -> None:
    run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=r={SAMPLE_RATE}:cl=mono",
            "-t",
            f"{duration_sec:.3f}",
            "-c:a",
            "pcm_s16le",
            str(out_wav),
        ]
    )


def convert_to_wav(src_mp3: Path, dst_wav: Path) -> None:
    run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(src_mp3),
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(dst_wav),
        ]
    )


def run(episode_dir: Path, force: bool = False) -> None:
    brief_path = episode_dir / "brief.json"
    narasi_path = episode_dir / "narasi.txt"
    vo_path = episode_dir / "vo.wav"

    if not brief_path.exists():
        raise FileNotFoundError(f"brief.json not found at {brief_path}")
    if not narasi_path.exists():
        raise FileNotFoundError(f"narasi.txt not found at {narasi_path}")

    if vo_path.exists() and vo_path.stat().st_size > 0 and not force:
        logger.info("Idempotent skip: vo.wav already exists and is non-empty.")
        return

    brief = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))
    narration_text = narasi_path.read_text(encoding="utf-8")
    chapters = parse_narration_structure(narration_text)
    if not chapters:
        raise ValueError("narasi.txt contains no speakable paragraphs.")

    chunks_dir = episode_dir / "work" / "vo_chunks"
    chunks_dir.mkdir(parents=True, exist_ok=True)

    silence_para = chunks_dir / "silence_para.wav"
    silence_chap = chunks_dir / "silence_chap.wav"
    create_silence_wav(silence_para, PARAGRAPH_PAUSE_SEC)
    create_silence_wav(silence_chap, CHAPTER_PAUSE_SEC)

    concat_entries: list[Path] = []
    chunk_counter = 0

    for ch_idx, paragraphs in enumerate(chapters):
        for p_idx, p_chunks in enumerate(paragraphs):
            for c_text in p_chunks:
                chunk_counter += 1
                mp3_path = chunks_dir / f"chunk_{chunk_counter:04d}.mp3"
                wav_path = chunks_dir / f"chunk_{chunk_counter:04d}.wav"

                if force or not mp3_path.exists() or mp3_path.stat().st_size == 0:
                    logger.info(
                        "Synthesizing chunk %d (%d chars) with voice %s...",
                        chunk_counter,
                        len(c_text),
                        brief.voice,
                    )
                    synthesize_chunk_with_retry(c_text, brief.voice, mp3_path)
                convert_to_wav(mp3_path, wav_path)
                concat_entries.append(wav_path)

            is_last_para = p_idx == len(paragraphs) - 1
            is_last_chap = ch_idx == len(chapters) - 1
            if not is_last_para:
                concat_entries.append(silence_para)
            elif not is_last_chap:
                concat_entries.append(silence_chap)

    concat_list_path = chunks_dir / "concat_vo.txt"
    concat_lines = [
        f"file '{p.resolve().as_posix()}'" for p in concat_entries
    ]
    concat_list_path.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")

    raw_vo_wav = chunks_dir / "vo_raw.wav"
    logger.info("Concatenating %d audio segments...", len(concat_entries))
    run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list_path),
            "-c",
            "copy",
            str(raw_vo_wav),
        ]
    )

    logger.info("Normalizing loudness (loudnorm=I=-14:TP=-1.5:LRA=11) -> vo.wav...")
    run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(raw_vo_wav),
            "-af",
            "loudnorm=I=-14:TP=-1.5:LRA=11",
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(vo_path),
        ]
    )
    logger.info("Saved normalized vo.wav at %s", vo_path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate vo.wav from narasi.txt via edge-tts.")
    parser.add_argument("--episode", required=True, type=Path, help="Path to episode directory")
    parser.add_argument("--force", action="store_true", help="Overwrite existing vo.wav")
    args = parser.parse_args()

    run(args.episode.resolve(), force=args.force)


if __name__ == "__main__":
    main()
