"""Local commercial-safe Kokoro-82M (kokoro-onnx) TTS engine with voice blending & smart chunking."""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any

import numpy as np
import requests
import soundfile as sf

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_KOKORO_MODEL_DIR = PROJECT_ROOT / "assets" / "models" / "kokoro"
KOKORO_MODEL_FILENAME = "kokoro-v1.0.onnx"
KOKORO_VOICES_FILENAME = "voices-v1.0.bin"

KOKORO_MODEL_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx"
)
KOKORO_VOICES_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin"
)

DEFAULT_KOKORO_VOICE = "blend:am_michael:0.65,bm_george:0.35"
DEFAULT_KOKORO_SPEED = 0.96
KOKORO_NATIVE_SAMPLE_RATE = 24000
TARGET_VO_SAMPLE_RATE = 48000

SENTENCE_PAUSE_SEC = 0.22
PARAGRAPH_PAUSE_SEC = 0.48
CHAPTER_PAUSE_SEC = 2.0
DEFAULT_PRONUNCIATION_PATH = PROJECT_ROOT / "config" / "tts_pronunciation.json"


def load_tts_pronunciation(config_path: Path | None = None) -> dict[str, str]:
    """Load optional TTS pronunciation overrides (applied only to TTS input, never subtitles)."""
    path = Path(config_path) if config_path else DEFAULT_PRONUNCIATION_PATH
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items() if str(k).strip() and str(v).strip()}
    except Exception as exc:
        logger.warning("Failed to load TTS pronunciation map %s: %s", path, exc)
    return {}


def apply_tts_pronunciation(text: str, pronunciation_map: dict[str, str] | None = None) -> str:
    """Replace terms using pronunciation overrides without modifying on-disk script/subtitles."""
    if not text:
        return text
    mapping = pronunciation_map if pronunciation_map is not None else load_tts_pronunciation()
    out = text
    for term in sorted(mapping.keys(), key=len, reverse=True):
        replacement = mapping[term]
        out = re.sub(rf"\b{re.escape(term)}\b", replacement, out)
    return out


def ensure_kokoro_models(model_dir: Path | None = None) -> tuple[Path, Path]:
    """Download kokoro-v1.0.onnx and voices-v1.0.bin once if missing."""
    target_dir = Path(model_dir) if model_dir else DEFAULT_KOKORO_MODEL_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    model_path = target_dir / KOKORO_MODEL_FILENAME
    voices_path = target_dir / KOKORO_VOICES_FILENAME

    for path, url in ((model_path, KOKORO_MODEL_URL), (voices_path, KOKORO_VOICES_URL)):
        if path.exists() and path.stat().st_size > 0:
            continue
        tmp_path = path.with_suffix(path.suffix + ".part")
        logger.info("Downloading Kokoro asset %s -> %s...", path.name, path)
        with requests.get(url, stream=True, timeout=180) as resp:
            resp.raise_for_status()
            with tmp_path.open("wb") as fh:
                for chunk in resp.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        fh.write(chunk)
        if not tmp_path.exists() or tmp_path.stat().st_size == 0:
            raise RuntimeError(f"Downloaded empty Kokoro file: {path.name}")
        tmp_path.replace(path)
        logger.info("Downloaded %s (%.2f MB).", path.name, path.stat().st_size / (1024 * 1024))

    return model_path, voices_path


def parse_voice_spec(voice_spec: str) -> list[tuple[str, float]]:
    """Parse single voice ('am_michael') or blend ('blend:am_michael:0.65,bm_george:0.35')."""
    raw = (voice_spec or "").strip()
    if not raw:
        raise ValueError("Voice specification cannot be empty.")

    if not raw.lower().startswith("blend:"):
        return [(raw, 1.0)]

    body = raw[6:].strip()
    if not body:
        raise ValueError(f"Empty blend specification: {voice_spec!r}")

    components: list[tuple[str, float]] = []
    for part in body.split(","):
        item = part.strip()
        if not item:
            continue
        if ":" not in item:
            raise ValueError(f"Blend component must be 'voice:weight', got {item!r}")
        name, weight_str = item.split(":", 1)
        name = name.strip()
        if not name:
            raise ValueError(f"Missing voice name in blend component {item!r}")
        weight = float(weight_str.strip())
        if weight <= 0:
            raise ValueError(f"Blend weight must be > 0, got {weight} for {name!r}")
        components.append((name, weight))

    if not components:
        raise ValueError(f"No valid components in blend specification: {voice_spec!r}")

    total_weight = sum(w for _, w in components)
    return [(name, w / total_weight) for name, w in components]


def resolve_voice_embedding(kokoro: Any, voice_spec: str) -> str | np.ndarray:
    """Return voice name for single voice or weighted-average embedding array for blend."""
    parts = parse_voice_spec(voice_spec)
    if len(parts) == 1 and not voice_spec.strip().lower().startswith("blend:"):
        return parts[0][0]

    blended: np.ndarray | None = None
    for name, weight in parts:
        vec = np.asarray(kokoro.get_voice_style(name), dtype=np.float32)
        scaled = vec * np.float32(weight)
        blended = scaled if blended is None else (blended + scaled)
    if blended is None:
        raise ValueError(f"Could not resolve voice embedding for {voice_spec!r}")
    return blended


def _split_oversized_sentence(sentence: str, max_chars: int, hard_max_chars: int) -> list[str]:
    """Break a long sentence on clause punctuation or word boundaries without exceeding hard_max_chars."""
    if len(sentence) <= hard_max_chars:
        return [sentence]

    clauses = [c.strip() for c in re.split(r"(?<=[,;:])\s+|\s+[—-]\s+", sentence) if c.strip()]
    out: list[str] = []
    current = ""
    for clause in clauses:
        candidate = f"{current} {clause}".strip() if current else clause
        if len(candidate) <= max_chars:
            current = candidate
            continue
        if current:
            out.append(current)
            current = ""
        if len(clause) <= hard_max_chars:
            current = clause
        else:
            words = clause.split()
            buf = ""
            for word in words:
                w_cand = f"{buf} {word}".strip() if buf else word
                if len(w_cand) <= hard_max_chars:
                    buf = w_cand
                else:
                    if buf:
                        out.append(buf)
                    buf = word[:hard_max_chars] if len(word) > hard_max_chars else word
            current = buf
    if current:
        out.append(current)
    return out


def chunk_text_for_kokoro(
    text: str,
    min_chars: int = 80,
    max_chars: int = 220,
    hard_max_chars: int = 350,
) -> list[str]:
    """Split narration paragraph into documentary-paced chunks (optimal ~80-220 chars, never >350)."""
    clean = re.sub(r"\s+", " ", (text or "")).strip()
    if not clean:
        return []
    if len(clean) <= max_chars:
        return [clean]

    raw_sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean) if s.strip()]
    units: list[str] = []
    for sent in raw_sentences:
        units.extend(_split_oversized_sentence(sent, max_chars=max_chars, hard_max_chars=hard_max_chars))

    chunks: list[str] = []
    current = ""
    for unit in units:
        if not current:
            current = unit
            continue
        merged = f"{current} {unit}"
        if len(current) < min_chars and len(merged) <= max_chars:
            current = merged
        elif len(merged) <= max_chars:
            current = merged
        else:
            chunks.append(current)
            current = unit
    if current:
        chunks.append(current)
    return chunks


def _lang_for_voice(voice_spec: str, language: str = "en") -> str:
    parts = parse_voice_spec(voice_spec)
    first_voice = parts[0][0].lower()
    if first_voice.startswith("b"):
        return "en-gb"
    if language.lower().startswith("en"):
        return "en-us"
    return language


def _resample_to_pcm16_wav(
    samples: np.ndarray,
    src_rate: int,
    out_wav: Path,
    target_rate: int = TARGET_VO_SAMPLE_RATE,
) -> Path:
    """Write float32 samples to mono 16-bit PCM WAV, resampling cleanly to target_rate."""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    arr = np.clip(arr, -1.0, 1.0)

    if src_rate == target_rate or shutil.which("ffmpeg") is None:
        if src_rate != target_rate and len(arr) > 1:
            new_len = int(round(len(arr) * (target_rate / float(src_rate))))
            x_old = np.linspace(0.0, 1.0, num=len(arr), endpoint=False)
            x_new = np.linspace(0.0, 1.0, num=new_len, endpoint=False)
            arr = np.interp(x_new, x_old, arr).astype(np.float32)
            src_rate = target_rate
        pcm16 = (arr * 32767.0).astype(np.int16)
        with wave.open(str(out_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(src_rate)
            wf.writeframes(pcm16.tobytes())
        return out_wav

    tmp_native = out_wav.with_name(f"{out_wav.stem}_native24k.wav")
    sf.write(str(tmp_native), arr, src_rate, subtype="PCM_16")
    try:
        res = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(tmp_native),
                "-ar",
                str(target_rate),
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(out_wav),
            ],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise RuntimeError(f"FFmpeg resample failed: {res.stderr}")
    finally:
        if tmp_native.exists():
            tmp_native.unlink()
    return out_wav


_KOKORO_INSTANCE: Any = None
_KOKORO_INSTANCE_KEY: tuple[str, str] | None = None


def get_kokoro_engine(model_dir: Path | None = None) -> Any:
    """Lazy-load and cache Kokoro ONNX instance."""
    global _KOKORO_INSTANCE, _KOKORO_INSTANCE_KEY
    from kokoro_onnx import Kokoro

    model_path, voices_path = ensure_kokoro_models(model_dir)
    key = (str(model_path.resolve()), str(voices_path.resolve()))
    if _KOKORO_INSTANCE is None or _KOKORO_INSTANCE_KEY != key:
        _KOKORO_INSTANCE = Kokoro(str(model_path), str(voices_path))
        _KOKORO_INSTANCE_KEY = key
    return _KOKORO_INSTANCE


def synthesize_kokoro_wav(
    text: str,
    out_wav: Path,
    voice: str = DEFAULT_KOKORO_VOICE,
    speed: float = DEFAULT_KOKORO_SPEED,
    language: str = "en",
    target_sample_rate: int = TARGET_VO_SAMPLE_RATE,
    sentence_pause_sec: float = SENTENCE_PAUSE_SEC,
    paragraph_pause_sec: float = PARAGRAPH_PAUSE_SEC,
    chapter_pause_sec: float = CHAPTER_PAUSE_SEC,
    model_dir: Path | None = None,
    kokoro_engine: Any = None,
) -> Path:
    """Synthesize text (with optional chapter/paragraph breaks) to a mono PCM16 WAV via Kokoro-82M."""
    kokoro = kokoro_engine if kokoro_engine is not None else get_kokoro_engine(model_dir)
    voice_input = resolve_voice_embedding(kokoro, voice)
    lang_code = _lang_for_voice(voice, language=language)

    raw = apply_tts_pronunciation((text or "").replace("\r\n", "\n").strip())
    if not raw:
        raise ValueError("Input text for Kokoro TTS is empty.")

    chapters_raw = [c.strip() for c in re.split(r"\n{3,}", raw) if c.strip()]
    segments: list[np.ndarray] = []
    native_sr = KOKORO_NATIVE_SAMPLE_RATE

    def _silence(sec: float, sr: int) -> np.ndarray:
        return np.zeros(max(1, int(round(sec * sr))), dtype=np.float32)

    for ch_idx, ch_text in enumerate(chapters_raw):
        paragraphs_raw = [p.strip() for p in re.split(r"\n{2,}", ch_text) if p.strip()]
        for p_idx, p_text in enumerate(paragraphs_raw):
            chunks = chunk_text_for_kokoro(p_text)
            for c_idx, chunk in enumerate(chunks):
                samples, sr = kokoro.create(chunk, voice=voice_input, speed=float(speed), lang=lang_code)
                native_sr = int(sr)
                segments.append(np.asarray(samples, dtype=np.float32).reshape(-1))
                if c_idx < len(chunks) - 1 and sentence_pause_sec > 0:
                    segments.append(_silence(sentence_pause_sec, native_sr))
            if p_idx < len(paragraphs_raw) - 1 and paragraph_pause_sec > 0:
                segments.append(_silence(paragraph_pause_sec, native_sr))
        if ch_idx < len(chapters_raw) - 1 and chapter_pause_sec > 0:
            segments.append(_silence(chapter_pause_sec, native_sr))

    combined = np.concatenate(segments) if segments else np.zeros(native_sr, dtype=np.float32)
    return _resample_to_pcm16_wav(
        combined,
        src_rate=native_sr,
        out_wav=Path(out_wav),
        target_rate=target_sample_rate,
    )
