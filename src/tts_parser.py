"""Transcript parser, Gemini TTS chunker (<=4500 chars), and markup sanitizer for edge-tts."""

from __future__ import annotations

import re
from typing import Any

VALID_VOCAL_TAGS: tuple[str, ...] = (
    "<short pause>",
    "<long pause>",
    "<chuckle>",
    "<sigh>",
    "<gasp>",
    "<laugh>",
    "<breath>",
    "|mhm|",
    "|yeah|",
)

_SPEAKER_LINE_RE = re.compile(r"^(Speaker\s*[12])\s*:\s*(.*)$", re.IGNORECASE)
_VOCAL_TAG_RE = re.compile(
    r"<(?:short pause|long pause|chuckle|sigh|gasp|laugh|breath)>|\|(?:mhm|yeah)\|",
    re.IGNORECASE,
)


def parse_script_turns(text: str) -> tuple[str, list[dict[str, str]]]:
    """Parse narration into speaker turns; detects 'dialogue' vs 'single' mode."""
    raw = (text or "").replace("\r\n", "\n").strip()
    if not raw:
        return "single", []

    turns: list[dict[str, str]] = []
    has_speaker_labels = False

    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        m = _SPEAKER_LINE_RE.match(stripped)
        if m:
            has_speaker_labels = True
            raw_spk = re.sub(r"\s+", " ", m.group(1)).strip().title()
            spk = "Speaker 1" if "1" in raw_spk else "Speaker 2"
            content = m.group(2).strip()
        else:
            spk = turns[-1]["speaker"] if turns else "Speaker 1"
            content = stripped

        if not content:
            continue
        if turns and turns[-1]["speaker"] == spk:
            turns[-1]["text"] = f"{turns[-1]['text']} {content}".strip()
        else:
            turns.append({"speaker": spk, "text": content})

    mode = "dialogue" if has_speaker_labels and len({t["speaker"] for t in turns}) >= 2 else "single"
    return mode, turns


def _split_long_turn(speaker: str, text: str, max_chars: int, is_dialogue: bool) -> list[str]:
    prefix = f"{speaker}: " if is_dialogue else ""
    budget = max(200, max_chars - len(prefix))
    if len(text) <= budget:
        return [f"{prefix}{text}"]

    sentences = re.split(r"(?<=[.!?])\s+", text)
    parts: list[str] = []
    cur = ""
    for sent in sentences:
        if len(cur) + len(sent) + 1 <= budget:
            cur = f"{cur} {sent}".strip()
        else:
            if cur:
                parts.append(f"{prefix}{cur}")
            if len(sent) <= budget:
                cur = sent
            else:
                for i in range(0, len(sent), budget):
                    parts.append(f"{prefix}{sent[i : i + budget]}")
                cur = ""
    if cur:
        parts.append(f"{prefix}{cur}")
    return parts


def chunk_turns_for_gemini(
    turns: list[dict[str, str]],
    max_chars: int = 4500,
    is_dialogue: bool = False,
) -> list[dict[str, Any]]:
    """Group turns into chunks <= max_chars without truncating sentences (max 2 unique speakers/chunk)."""
    if not turns:
        return []

    chunks: list[dict[str, Any]] = []
    cur_lines: list[str] = []
    cur_speakers: list[str] = []
    cur_len = 0

    for turn in turns:
        spk = turn["speaker"]
        pieces = _split_long_turn(spk, turn["text"], max_chars, is_dialogue)
        for piece in pieces:
            added_len = len(piece) + (1 if cur_lines else 0)
            would_exceed_speakers = spk not in cur_speakers and len(cur_speakers) >= 2
            if cur_lines and (cur_len + added_len > max_chars or would_exceed_speakers):
                chunks.append({"text": "\n".join(cur_lines), "speakers": list(cur_speakers)})
                cur_lines = []
                cur_speakers = []
                cur_len = 0

            cur_lines.append(piece)
            if spk not in cur_speakers:
                cur_speakers.append(spk)
            cur_len += len(piece) + (1 if len(cur_lines) > 1 else 0)

    if cur_lines:
        chunks.append({"text": "\n".join(cur_lines), "speakers": list(cur_speakers)})

    return chunks


def strip_tts_markup(text: str) -> str:
    """Remove Speaker 1:/2: labels, style brackets [...], and vocal tags for clean edge-tts reading."""
    cleaned_lines: list[str] = []
    for line in (text or "").replace("\r\n", "\n").splitlines():
        stripped = line.strip()
        if not stripped:
            cleaned_lines.append("")
            continue
        stripped = _SPEAKER_LINE_RE.sub(r"\2", stripped)
        stripped = _VOCAL_TAG_RE.sub(" ", stripped)
        stripped = re.sub(r"\[[^\]]{1,80}\]", " ", stripped)
        stripped = re.sub(r"\s{2,}", " ", stripped).strip()
        if stripped:
            cleaned_lines.append(stripped)

    joined = "\n".join(cleaned_lines)
    joined = re.sub(r"\n{3,}", "\n\n\n", joined).strip()
    return joined
