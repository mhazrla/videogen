"""Stage 00b: Render narasi.txt to loudness-normalized vo.wav (edge-tts or Gemini TTS + fallback)."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import subprocess
import sys
import time
import wave
from pathlib import Path

import edge_tts

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.schemas import BriefConfig
from src.tts_parser import chunk_turns_for_gemini, parse_script_turns, strip_tts_markup

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("00b_generate_vo")

MAX_CHARS_PER_CHUNK = 1500
PARAGRAPH_PAUSE_SEC = 0.5
CHAPTER_PAUSE_SEC = 2.0
SAMPLE_RATE = 48000
CHAPTER_TIMESTAMPS_FILENAME = "chapter_timestamps.json"
SILENCE_CHAP_FILENAME = "silence_chap.wav"


def wav_duration_sec(wav_path: Path) -> float:
    """Exact duration of a PCM WAV file read from its header."""
    with wave.open(str(wav_path), "rb") as wf:
        rate = wf.getframerate() or SAMPLE_RATE
        return wf.getnframes() / float(rate)


def compute_chapter_timestamps(
    concat_entries: list[Path],
    silence_chap_name: str = SILENCE_CHAP_FILENAME,
    pause_sec: float = CHAPTER_PAUSE_SEC,
) -> dict:
    """Derive exact per-chapter timestamps from the ordered concat list.

    Chapters are delimited by the chapter-silence segment; every other entry
    (speech chunks and paragraph silences) belongs to the current chapter.
    """
    chapters: list[dict] = []
    cursor = 0.0
    pause_start = 0.0
    speech_start: float | None = None
    speech_end = 0.0

    def _close_chapter() -> None:
        start = cursor if speech_start is None else speech_start
        chapters.append(
            {
                "chapter_number": len(chapters) + 1,
                "pause_start_sec": round(pause_start, 3),
                "speech_start_sec": round(start, 3),
                "speech_end_sec": round(max(start, speech_end), 3),
            }
        )

    for entry in concat_entries:
        dur = wav_duration_sec(entry)
        if entry.name == silence_chap_name:
            _close_chapter()
            pause_start = cursor
            cursor += dur
            speech_start = None
            speech_end = cursor
            continue
        if speech_start is None:
            speech_start = cursor
        cursor += dur
        speech_end = cursor
    _close_chapter()

    return {
        "version": 1,
        "source": "00b_generate_vo",
        "chapter_pause_sec": pause_sec,
        "total_duration_sec": round(cursor, 3),
        "chapters": chapters,
    }


def write_chapter_timestamps(episode_dir: Path, payload: dict) -> Path:
    out_path = episode_dir / "work" / CHAPTER_TIMESTAMPS_FILENAME
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    logger.info(
        "Saved %s (%d chapters): %s",
        out_path.name,
        len(payload.get("chapters", [])),
        ", ".join(f"Ch{c['chapter_number']}@{c['speech_start_sec']:.3f}s" for c in payload.get("chapters", [])),
    )
    return out_path


def rebuild_chapter_timestamps_from_concat(episode_dir: Path) -> Path | None:
    """Recreate chapter_timestamps.json from an existing work/vo_chunks/concat_vo.txt (no re-synthesis)."""
    chunks_dir = episode_dir / "work" / "vo_chunks"
    concat_list = chunks_dir / "concat_vo.txt"
    if not concat_list.exists():
        return None
    entries: list[Path] = []
    for line in concat_list.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*file\s+'(.*)'\s*$", line)
        if m:
            entries.append(Path(m.group(1)))
    if not entries or not all(p.exists() for p in entries):
        return None
    return write_chapter_timestamps(episode_dir, compute_chapter_timestamps(entries))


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
                for i in range(0, len(sent), max_chars):
                    chunks.append(sent[i : i + max_chars])
                current = ""
    if current:
        chunks.append(current)
    return chunks


def parse_narration_structure(narration_text: str) -> list[list[list[str]]]:
    """Return chapters -> paragraphs -> chunks from clean narasi.txt."""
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


def convert_to_wav(src_audio: Path, dst_wav: Path) -> None:
    run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(src_audio),
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(dst_wav),
        ]
    )


def _concat_and_loudnorm(
    concat_entries: list[Path],
    chunks_dir: Path,
    vo_path: Path,
    is_portrait: bool = False,
) -> None:
    concat_list_path = chunks_dir / "concat_vo.txt"
    concat_lines = [f"file '{p.resolve().as_posix()}'" for p in concat_entries]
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

    pause_cap = 0.15 if is_portrait else 0.22
    af_chain = (
        f"silenceremove=start_periods=1:start_duration=0:start_threshold=-40dB:"
        f"stop_periods=-1:stop_duration=0.35:stop_threshold=-36dB:stop_silence={pause_cap:.2f},"
        f"loudnorm=I=-14:TP=-1.5:LRA=11"
    )
    logger.info(
        "Trimming dead air (pause_cap=%.2fs) & normalizing loudness -> vo.wav...",
        pause_cap,
    )
    run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(raw_vo_wav),
            "-af",
            af_chain,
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


def _render_via_gemini_tts(
    brief: BriefConfig,
    narration_text: str,
    chunks_dir: Path,
    vo_path: Path,
    force: bool,
) -> list[Path]:
    from studio.gemini_pool import get_pool, pcm_to_wav_bytes

    chapters_raw = [c.strip() for c in re.split(r"\n{3,}", narration_text.replace("\r\n", "\n").strip()) if c.strip()]
    if not chapters_raw:
        raise ValueError("narasi.txt contains no speakable text.")

    silence_chap = chunks_dir / SILENCE_CHAP_FILENAME
    create_silence_wav(silence_chap, CHAPTER_PAUSE_SEC)

    pool = get_pool()
    concat_entries: list[Path] = []
    chunk_idx = 0

    for ch_idx, ch_text in enumerate(chapters_raw):
        detected_mode, turns = parse_script_turns(ch_text)
        eff_mode = "dialogue" if (brief.tts_mode == "dialogue" or detected_mode == "dialogue") else "single"
        chunks = chunk_turns_for_gemini(turns, max_chars=4500, is_dialogue=(eff_mode == "dialogue"))
        for ch_chunk in chunks:
            chunk_idx += 1
            raw_wav = chunks_dir / f"gemini_chunk_{chunk_idx:04d}_24k.wav"
            norm_wav = chunks_dir / f"gemini_chunk_{chunk_idx:04d}_48k.wav"
            if force or not raw_wav.exists() or raw_wav.stat().st_size == 0:
                logger.info(
                    "Synthesizing Gemini TTS chunk %d (%d chars, mode=%s)...",
                    chunk_idx,
                    len(ch_chunk["text"]),
                    eff_mode,
                )
                pcm = pool.generate_tts_pcm(
                    text=ch_chunk["text"],
                    voice_name=brief.speaker_voices.get("Speaker 1", "Charon"),
                    tts_mode=eff_mode,
                    speaker_voices=brief.speaker_voices,
                    tts_style=brief.tts_style,
                )
                raw_wav.write_bytes(pcm_to_wav_bytes(pcm, sample_rate=24000))
            convert_to_wav(raw_wav, norm_wav)
            concat_entries.append(norm_wav)

        if ch_idx < len(chapters_raw) - 1:
            concat_entries.append(silence_chap)

    is_portrait = brief.canvas_format == "portrait" or brief.upload_target == "youtube_shorts"
    if is_portrait:
        _concat_and_loudnorm(concat_entries, chunks_dir, vo_path, is_portrait=True)
    else:
        _concat_and_loudnorm(concat_entries, chunks_dir, vo_path)
    return concat_entries


def _render_via_edge_tts(
    brief: BriefConfig,
    narration_text: str,
    chunks_dir: Path,
    vo_path: Path,
    force: bool,
) -> list[Path]:
    clean_text = strip_tts_markup(narration_text)
    chapters = parse_narration_structure(clean_text)
    if not chapters:
        raise ValueError("narasi.txt contains no speakable paragraphs.")

    silence_para = chunks_dir / "silence_para.wav"
    silence_chap = chunks_dir / SILENCE_CHAP_FILENAME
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

    is_portrait = brief.canvas_format == "portrait" or brief.upload_target == "youtube_shorts"
    if is_portrait:
        _concat_and_loudnorm(concat_entries, chunks_dir, vo_path, is_portrait=True)
    else:
        _concat_and_loudnorm(concat_entries, chunks_dir, vo_path)
    return concat_entries


def _render_via_kokoro_tts(
    brief: BriefConfig,
    narration_text: str,
    chunks_dir: Path,
    vo_path: Path,
    force: bool,
) -> list[Path]:
    import numpy as np

    from src.tts_kokoro import (
        DEFAULT_KOKORO_SPEED,
        DEFAULT_KOKORO_VOICE,
        PARAGRAPH_PAUSE_SEC as KOKORO_PARA_PAUSE,
        SENTENCE_PAUSE_SEC as KOKORO_SENT_PAUSE,
        _lang_for_voice,
        _resample_to_pcm16_wav,
        apply_tts_pronunciation,
        chunk_text_for_kokoro,
        get_kokoro_engine,
        resolve_voice_embedding,
    )

    clean_text = apply_tts_pronunciation(strip_tts_markup(narration_text).replace("\r\n", "\n").strip())
    chapters_raw = [c.strip() for c in re.split(r"\n{3,}", clean_text) if c.strip()]
    if not chapters_raw:
        raise ValueError("narasi.txt contains no speakable text.")

    voice_spec = brief.tts_voice or DEFAULT_KOKORO_VOICE
    speed = float(getattr(brief, "tts_speed", DEFAULT_KOKORO_SPEED) or DEFAULT_KOKORO_SPEED)
    kokoro = get_kokoro_engine()
    voice_input = resolve_voice_embedding(kokoro, voice_spec)
    lang_code = _lang_for_voice(voice_spec, language=brief.language)

    is_portrait = brief.canvas_format == "portrait" or brief.upload_target == "youtube_shorts"
    silence_sent = chunks_dir / "silence_sent.wav"
    silence_para = chunks_dir / "silence_para.wav"
    silence_chap = chunks_dir / SILENCE_CHAP_FILENAME
    sent_pause = 0.15 if is_portrait else min(0.22, float(KOKORO_SENT_PAUSE))
    para_pause = 0.15 if is_portrait else min(0.22, float(KOKORO_PARA_PAUSE))
    create_silence_wav(silence_sent, sent_pause)
    create_silence_wav(silence_para, para_pause)
    create_silence_wav(silence_chap, CHAPTER_PAUSE_SEC)

    concat_entries: list[Path] = []
    chunk_counter = 0

    for ch_idx, ch_text in enumerate(chapters_raw):
        paragraphs_raw = [p.strip() for p in re.split(r"\n{2,}", ch_text) if p.strip()]
        for p_idx, p_text in enumerate(paragraphs_raw):
            p_chunks = chunk_text_for_kokoro(p_text)
            for c_idx, c_text in enumerate(p_chunks):
                chunk_counter += 1
                wav_path = chunks_dir / f"kokoro_chunk_{chunk_counter:04d}.wav"
                if force or not wav_path.exists() or wav_path.stat().st_size == 0:
                    logger.info(
                        "Synthesizing Kokoro chunk %d (%d chars, voice=%s, speed=%.2f)...",
                        chunk_counter,
                        len(c_text),
                        voice_spec,
                        speed,
                    )
                    samples, sr = kokoro.create(c_text, voice=voice_input, speed=speed, lang=lang_code)
                    _resample_to_pcm16_wav(
                        np.asarray(samples, dtype=np.float32),
                        src_rate=int(sr),
                        out_wav=wav_path,
                        target_rate=SAMPLE_RATE,
                    )
                concat_entries.append(wav_path)
                if c_idx < len(p_chunks) - 1:
                    concat_entries.append(silence_sent)

            is_last_para = p_idx == len(paragraphs_raw) - 1
            is_last_chap = ch_idx == len(chapters_raw) - 1
            if not is_last_para:
                concat_entries.append(silence_para)
            elif not is_last_chap:
                concat_entries.append(silence_chap)

    is_portrait = brief.canvas_format == "portrait" or brief.upload_target == "youtube_shorts"
    if is_portrait:
        _concat_and_loudnorm(concat_entries, chunks_dir, vo_path, is_portrait=True)
    else:
        _concat_and_loudnorm(concat_entries, chunks_dir, vo_path)
    return concat_entries


def _save_chapter_timestamps_safe(episode_dir: Path, concat_entries: list[Path]) -> None:
    try:
        write_chapter_timestamps(episode_dir, compute_chapter_timestamps(concat_entries))
    except Exception as exc:  # timestamps are an optimisation; never fail the VO stage
        logger.warning("Could not write %s (%s).", CHAPTER_TIMESTAMPS_FILENAME, exc)


def run(episode_dir: Path, force: bool = False, provider: str | None = None) -> None:
    brief_path = episode_dir / "brief.json"
    narasi_path = episode_dir / "narasi.txt"
    vo_path = episode_dir / "vo.wav"

    if not brief_path.exists():
        raise FileNotFoundError(f"brief.json not found at {brief_path}")
    if not narasi_path.exists():
        raise FileNotFoundError(f"narasi.txt not found at {narasi_path}")

    if vo_path.exists() and vo_path.stat().st_size > 0 and not force:
        logger.info("Idempotent skip: vo.wav already exists and is non-empty.")
        ts_path = episode_dir / "work" / CHAPTER_TIMESTAMPS_FILENAME
        if not ts_path.exists():
            try:
                if rebuild_chapter_timestamps_from_concat(episode_dir) is None:
                    logger.info("No reusable vo_chunks/concat_vo.txt; %s not created.", ts_path.name)
            except Exception as exc:
                logger.warning("Could not rebuild %s from vo_chunks (%s).", ts_path.name, exc)
        return

    brief = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))
    narration_text = narasi_path.read_text(encoding="utf-8")
    chunks_dir = episode_dir / "work" / "vo_chunks"
    chunks_dir.mkdir(parents=True, exist_ok=True)

    eff_provider = provider or brief.tts_provider
    if eff_provider == "kokoro":
        entries = _render_via_kokoro_tts(brief, narration_text, chunks_dir, vo_path, force)
        _save_chapter_timestamps_safe(episode_dir, entries)
        return
    if eff_provider == "gemini_tts":
        try:
            entries = _render_via_gemini_tts(brief, narration_text, chunks_dir, vo_path, force)
            _save_chapter_timestamps_safe(episode_dir, entries)
            return
        except Exception as exc:
            if not brief.tts_fallback_edge:
                raise
            logger.warning(
                "Gemini TTS failed (%s); sanitizing markup and falling back to edge-tts (%s).",
                exc,
                brief.voice,
            )

    entries = _render_via_edge_tts(brief, narration_text, chunks_dir, vo_path, force)
    _save_chapter_timestamps_safe(episode_dir, entries)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate vo.wav from narasi.txt via edge-tts or Gemini TTS.")
    parser.add_argument("--episode", required=True, type=Path, help="Path to episode directory")
    parser.add_argument("--force", action="store_true", help="Overwrite existing vo.wav")
    parser.add_argument(
        "--provider",
        default=None,
        choices=["edge_tts", "gemini_tts", "kokoro"],
        help="Override tts_provider from brief.json",
    )
    args = parser.parse_args()

    run(args.episode.resolve(), force=args.force, provider=args.provider)


if __name__ == "__main__":
    main()
