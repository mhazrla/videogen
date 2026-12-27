"""Smart Keyword & Active-Word Highlight Engine for Documentary Subtitles."""

from __future__ import annotations

import json
import re
import textwrap
from pathlib import Path
from typing import Any

# Common English & Indonesian stopwords excluded from fallback single-word highlight
STOPWORDS: frozenset[str] = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "but", "by",
    "can", "could", "did", "do", "does", "done", "each", "even", "for", "from",
    "had", "has", "have", "having", "he", "her", "here", "hers", "him", "his",
    "how", "i", "if", "in", "into", "is", "it", "its", "just", "like", "made",
    "make", "many", "may", "more", "most", "much", "must", "my", "no", "not",
    "now", "of", "on", "one", "only", "or", "other", "our", "out", "over",
    "own", "said", "same", "see", "she", "should", "so", "some", "such", "than",
    "that", "the", "their", "them", "then", "there", "these", "they", "this",
    "those", "through", "to", "too", "two", "under", "up", "us", "very", "was",
    "way", "we", "were", "what", "when", "where", "which", "while", "who",
    "will", "with", "would", "you", "your",
    # Indonesian stopwords
    "ada", "adalah", "akan", "atau", "bagi", "bahwa", "bisa", "dalam", "dan",
    "dari", "dengan", "di", "itu", "jika", "juga", "karena", "ke", "kepada",
    "kita", "lagi", "lebih", "maka", "mereka", "namun", "oleh", "pada", "para",
    "saat", "saja", "satu", "sebagai", "sebuah", "secara", "sedang", "sehingga",
    "semua", "seperti", "serta", "sudah", "tanpa", "tapi", "telah", "tentang",
    "tersebut", "tidak", "untuk", "yang",
})

TECHNICAL_KEYWORDS: frozenset[str] = frozenset({
    "wrought-iron", "hydraulic", "guillotine", "aqueduct", "pivot", "rollers",
    "trough", "pressure", "canal", "bridge", "engineering", "counterweight",
    "watertight", "swinging", "lock", "locks", "steel", "steam", "gravity",
    "mechanism", "cylinder", "piston", "valve", "valves", "turbine", "turbines",
    "reservoir", "masonry", "arch", "span", "caisson", "gantry", "cantilever",
    "suspension", "gear", "gears", "shaft", "bearing", "bearings", "friction",
    "torque", "displacement", "buoyancy", "chamber", "ballast", "truss",
    "girder", "girders", "riveted", "cast-iron", "iron", "concrete", "sluice",
    "spillway", "tunnel", "viaduct", "ship", "barge", "barges", "vessel",
    "manchester", "barton", "bridgewater", "paradox", "floating", "swing",
    "seal", "seals", "gate", "gates", "pump", "pumps", "engine", "engines",
})

_UNIT_WORDS_RE = (
    r"(?:tons?|tonnes?|feet|foot|ft|meters?|metres?|m|kilometers?|km|"
    r"miles?|mi|degrees?|percent|%|years?|months?|days?|hours?|minutes?|"
    r"seconds?|inches?|pounds?|lbs?|gallons?|liters?|litres?|"
    r"million|billion|thousand|horsepower|hp|psi|bars?|watts?|megawatts?)"
)

_NUMBER_UNIT_RE = re.compile(
    rf"(?<![A-Za-z0-9\-/])"
    rf"(\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    rf"(?:st|nd|rd|th)?"
    rf"(?:\s*-\s*[A-Za-z]+|\s+{_UNIT_WORDS_RE})?"
    rf"(?![A-Za-z0-9])",
    re.IGNORECASE,
)


def hex_to_rgb_float(hex_color: str, default: tuple[float, float, float] = (0.96, 0.62, 0.04)) -> tuple[float, float, float]:
    """Convert '#F59E0B' to (0.9608, 0.6196, 0.0431) float RGB tuple."""
    raw = (hex_color or "").strip().lstrip("#")
    if len(raw) != 6:
        return default
    try:
        r = int(raw[0:2], 16) / 255.0
        g = int(raw[2:4], 16) / 255.0
        b = int(raw[4:6], 16) / 255.0
        return (round(r, 4), round(g, 4), round(b, 4))
    except ValueError:
        return default


def hex_to_ass_bgr(hex_color: str, default: str = "&H0B9EF5&") -> str:
    """Convert '#F59E0B' RGB hex to ASS BGR colour tag '&H0B9EF5&'."""
    raw = (hex_color or "").strip().lstrip("#")
    if len(raw) != 6:
        return default
    try:
        r, g, b = raw[0:2].upper(), raw[2:4].upper(), raw[4:6].upper()
        int(r, 16)
        int(g, 16)
        int(b, 16)
        return f"&H{b}{g}{r}&"
    except ValueError:
        return default


def sanitize_subtitle_text(text: str) -> str:
    """Clean stray spaces before punctuation, commas in numbers, and hyphens."""
    s = (text or "").replace("\r", " ").replace("\n", " ")
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        return ""

    # Fix spaced thousands commas inside numbers: "1 ,450" or "1, 450" -> "1,450"
    s = re.sub(r"(\d)\s+,\s*(\d{3})\b", r"\1,\2", s)
    s = re.sub(r"(\d),\s+(\d{3})\b", r"\1,\2", s)

    # Fix spaces around hyphens in compound words / numbers: "235 -foot" / "19th -century" -> "235-foot"
    s = re.sub(r"([A-Za-z0-9])\s+-\s*([A-Za-z0-9])", r"\1-\2", s)
    s = re.sub(r"([A-Za-z0-9])-\s+([A-Za-z0-9])", r"\1-\2", s)

    # Fix stray space before punctuation: "text ." -> "text."
    s = re.sub(r"\s+([,.;:!?])", r"\1", s)
    # Fix stray space before apostrophe contractions/possessives: "canal 's" -> "canal's"
    s = re.sub(r"\s+(['’](?:s|t|re|ve|ll|d|m)\b)", r"\1", s, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", s).strip()


def wrap_subtitle_lines(text: str, canvas_format: str = "landscape") -> str:
    """Wrap sanitized subtitle text into at most 2 balanced lines."""
    clean = sanitize_subtitle_text(text)
    if not clean:
        return ""
    max_chars = 22 if canvas_format == "portrait" else 42
    if len(clean) <= max_chars:
        return clean

    wrapped = textwrap.wrap(clean, width=max_chars, break_long_words=False, break_on_hyphens=False)
    if len(wrapped) <= 2:
        return "\n".join(wrapped)

    # Balance across 2 lines cleanly if text slightly exceeds 2 * max_chars
    words = clean.split()
    mid = len(clean) // 2
    best_idx = 1
    best_diff = len(clean)
    cur_len = 0
    for idx in range(1, len(words)):
        cur_len += len(words[idx - 1]) + (1 if idx > 1 else 0)
        diff = abs(cur_len - mid)
        if diff < best_diff:
            best_diff = diff
            best_idx = idx
    line1 = " ".join(words[:best_idx])
    line2 = " ".join(words[best_idx:])
    return f"{line1}\n{line2}" if line2 else line1


def _merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda x: (x[0], -(x[1] - x[0])))
    merged: list[tuple[int, int]] = [ordered[0]]
    for st, en in ordered[1:]:
        prev_st, prev_en = merged[-1]
        if st <= prev_en:
            merged[-1] = (prev_st, max(prev_en, en))
        else:
            merged.append((st, en))
    return merged


def compute_highlight_spans(
    text: str,
    anchor_phrase: str | None = None,
    highlight_enabled: bool = True,
    max_highlights: int = 3,
) -> list[dict[str, Any]]:
    """Split text into contiguous, non-overlapping spans covering [0, len(text)].

    Each span is: {"start": int, "end": int, "style": "base" | "accent", "text": str}.
    """
    if not text:
        return []
    if not highlight_enabled or max_highlights <= 0:
        return [{"start": 0, "end": len(text), "style": "base", "text": text}]

    candidates: list[tuple[int, int, int]] = []  # (priority, start, end)

    # 1. Anchor phrase from Moment-Locking (highest priority)
    if anchor_phrase:
        ap = sanitize_subtitle_text(anchor_phrase)
        if len(ap) >= 3:
            for m in re.finditer(re.escape(ap), text, re.IGNORECASE):
                candidates.append((3, m.start(), m.end()))

    # 2. Numbers & units (e.g. "235-foot", "1,450-ton", "800 tons", "1893")
    for m in _NUMBER_UNIT_RE.finditer(text):
        st, en = m.start(), m.end()
        if en > st:
            candidates.append((2, st, en))

    # 3. Technical / mechanical keywords (including hyphenated compounds)
    for m in re.finditer(r"[A-Za-z]+(?:-[A-Za-z]+)*", text):
        token = m.group(0).lower()
        if token in TECHNICAL_KEYWORDS:
            candidates.append((1, m.start(), m.end()))

    # Deduplicate overlapping candidates keeping higher priority (then earlier position)
    candidates.sort(key=lambda x: (-x[0], x[1], -(x[2] - x[1])))
    chosen: list[tuple[int, int]] = []
    for _prio, st, en in candidates:
        if any(not (en <= cst or st >= cen) for cst, cen in chosen):
            continue
        chosen.append((st, en))
        if len(chosen) >= max_highlights:
            break

    # 4. Fallback: if no numbers/technical terms matched, highlight 1 strongest content word
    if not chosen:
        best_word: tuple[int, int, int] | None = None  # (score, start, end)
        for m in re.finditer(r"[A-Za-z]+(?:-[A-Za-z]+)*", text):
            w = m.group(0)
            wl = w.lower()
            if wl in STOPWORDS or len(wl) < 4:
                continue
            score = len(wl) + (3 if "-" in wl else 0)
            if best_word is None or score > best_word[0]:
                best_word = (score, m.start(), m.end())
        if best_word is not None:
            chosen.append((best_word[1], best_word[2]))

    chosen = _merge_intervals(chosen)
    spans: list[dict[str, Any]] = []
    cursor = 0
    for st, en in chosen:
        if st > cursor:
            spans.append({"start": cursor, "end": st, "style": "base", "text": text[cursor:st]})
        spans.append({"start": st, "end": en, "style": "accent", "text": text[st:en]})
        cursor = en
    if cursor < len(text):
        spans.append({"start": cursor, "end": len(text), "style": "base", "text": text[cursor:]})
    return spans


def build_capcut_richtext_spans(
    text: str,
    font_size: float,
    base_font_path: str,
    bold_font_path: str,
    accent_rgb: tuple[float, float, float] = (0.96, 0.62, 0.04),
    base_rgb: tuple[float, float, float] = (0.97, 0.98, 0.99),
    anchor_phrase: str | None = None,
    highlight_enabled: bool = True,
    max_highlights: int = 3,
) -> list[dict[str, Any]]:
    """Build contiguous CapCut PC RichText `styles` array covering [0, len(text)]."""
    spans = compute_highlight_spans(
        text,
        anchor_phrase=anchor_phrase,
        highlight_enabled=highlight_enabled,
        max_highlights=max_highlights,
    )
    styles: list[dict[str, Any]] = []
    for sp in spans:
        is_accent = sp["style"] == "accent"
        rgb = list(accent_rgb if is_accent else base_rgb)
        fpath = bold_font_path if is_accent else base_font_path
        sz = round(font_size + 0.3, 2) if is_accent else round(font_size, 2)
        stroke_w = 0.06 if is_accent else 0.05
        styles.append(
            {
                "fill": {
                    "alpha": 1.0,
                    "content": {
                        "render_type": "solid",
                        "solid": {"alpha": 1.0, "color": rgb},
                    },
                },
                "font": {"id": "", "path": fpath},
                "strokes": [
                    {
                        "alpha": 1.0,
                        "content": {
                            "render_type": "solid",
                            "solid": {"alpha": 1.0, "color": [0.04, 0.06, 0.10]},
                        },
                        "width": stroke_w,
                    }
                ],
                "range": [sp["start"], sp["end"]],
                "size": sz,
                "useLetterColor": True,
            }
        )
    return styles


def format_ass_highlighted_text(
    text: str,
    accent_hex: str = "#F59E0B",
    anchor_phrase: str | None = None,
    highlight_enabled: bool = True,
    max_highlights: int = 3,
) -> str:
    """Format sanitized text with inline ASS bold+color override tags for accent spans."""
    clean = sanitize_subtitle_text(text)
    if not clean:
        return ""
    spans = compute_highlight_spans(
        clean,
        anchor_phrase=anchor_phrase,
        highlight_enabled=highlight_enabled,
        max_highlights=max_highlights,
    )
    ass_bgr = hex_to_ass_bgr(accent_hex)
    parts: list[str] = []
    for sp in spans:
        seg = sp["text"].replace("{", "(").replace("}", ")")
        if sp["style"] == "accent":
            parts.append(f"{{\\b1\\c{ass_bgr}}}{seg}{{\\r}}")
        else:
            parts.append(seg)
    return "".join(parts)


def load_or_estimate_word_timestamps(episode_dir: Path) -> list[dict[str, Any]]:
    """Load word_timestamps.json if valid, else deterministically estimate from narasi.srt."""
    ep_dir = Path(episode_dir)
    wt_path = ep_dir / "word_timestamps.json"
    if wt_path.exists() and wt_path.stat().st_size > 0:
        try:
            raw = json.loads(wt_path.read_text(encoding="utf-8"))
            if isinstance(raw, list) and raw:
                valid: list[dict[str, Any]] = []
                for item in raw:
                    if not isinstance(item, dict):
                        continue
                    w = sanitize_subtitle_text(str(item.get("word", "")))
                    if not w:
                        continue
                    st = max(0.0, float(item.get("start", 0.0)))
                    en = max(st + 0.02, float(item.get("end", st + 0.05)))
                    valid.append({"word": w, "start": round(st, 3), "end": round(en, 3)})
                if valid:
                    return valid
        except Exception:
            pass

    srt_path = ep_dir / "narasi.srt"
    if not srt_path.exists():
        return []

    try:
        import pysrt

        subs = pysrt.open(str(srt_path), encoding="utf-8")
    except Exception:
        return []

    estimated: list[dict[str, Any]] = []
    for sub in subs:
        clean = sanitize_subtitle_text(sub.text or "")
        if not clean:
            continue
        tokens = [t for t in clean.split(" ") if t]
        if not tokens:
            continue
        b_start = max(0.0, sub.start.ordinal / 1000.0)
        b_end = max(b_start + 0.05 * len(tokens), sub.end.ordinal / 1000.0)
        b_dur = b_end - b_start

        weights: list[float] = []
        for tok in tokens:
            base_w = max(1.0, float(len(re.sub(r"[^A-Za-z0-9]", "", tok) or tok)))
            if tok.endswith((".", "!", "?")):
                base_w += 3.0
            elif tok.endswith((",", ";", ":")):
                base_w += 1.5
            weights.append(base_w)

        total_w = sum(weights) or 1.0
        cur = b_start
        for idx, (tok, w_val) in enumerate(zip(tokens, weights)):
            seg_dur = b_dur * (w_val / total_w)
            nxt = b_end if idx == len(tokens) - 1 else min(b_end, cur + seg_dur)
            if nxt <= cur:
                nxt = cur + 0.02
            estimated.append({"word": tok, "start": round(cur, 3), "end": round(nxt, 3)})
            cur = nxt
    return estimated


def _layout_chunk_lines(
    chunk_words: list[dict[str, Any]],
    max_chars_per_line: int = 20,
    max_lines: int = 2,
) -> tuple[str, list[tuple[int, int]]]:
    """Arrange chunk words into <= max_lines lines and return (text, [(char_start, char_end), ...])."""
    lines: list[list[str]] = [[]]
    for w_obj in chunk_words:
        tok = w_obj["word"]
        cur_line = lines[-1]
        candidate = (" ".join(cur_line + [tok])) if cur_line else tok
        if cur_line and len(candidate) > max_chars_per_line and len(lines) < max_lines:
            lines.append([tok])
        else:
            cur_line.append(tok)

    text = "\n".join(" ".join(ln) for ln in lines if ln)
    positions: list[tuple[int, int]] = []
    cursor = 0
    for line_idx, ln in enumerate(lines):
        if not ln:
            continue
        if line_idx > 0:
            cursor += 1  # '\n'
        for w_idx, tok in enumerate(ln):
            if w_idx > 0:
                cursor += 1  # ' '
            st = cursor
            en = st + len(tok)
            positions.append((st, en))
            cursor = en
    return text, positions


def build_karaoke_chunks(
    words: list[dict[str, Any]],
    max_words: int = 4,
    max_chars_per_line: int = 20,
    max_lines: int = 2,
    pause_threshold_sec: float = 0.25,
) -> list[dict[str, Any]]:
    """Group words into punchy 3-5 word chunks and emit one Active-Word Frame per word.

    Each returned frame has:
      - start: float
      - end: float (contiguous with next word in same chunk)
      - text: str (with '\\n' if 2 lines)
      - active_word: str
      - active_span: (char_start, char_end)
      - spans: contiguous non-overlapping spans covering [0, len(text)]
    """
    clean_words: list[dict[str, Any]] = []
    for item in words:
        w = sanitize_subtitle_text(str(item.get("word", "")))
        if not w:
            continue
        st = max(0.0, float(item.get("start", 0.0)))
        en = max(st + 0.02, float(item.get("end", st + 0.05)))
        clean_words.append({"word": w, "start": st, "end": en})

    if not clean_words:
        return []

    max_chunk_chars = max_chars_per_line * max_lines
    chunks: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []

    for tok in clean_words:
        if current:
            prev = current[-1]
            gap = tok["start"] - prev["end"]
            prev_text = prev["word"]
            ends_punct = prev_text.endswith((".", "!", "?", ",", ";", ":"))
            projected_len = sum(len(w["word"]) + 1 for w in current) + len(tok["word"])
            if (
                len(current) >= max_words
                or gap >= pause_threshold_sec
                or (ends_punct and len(current) >= 2)
                or (projected_len > max_chunk_chars and len(current) >= 2)
            ):
                chunks.append(current)
                current = []
        current.append(tok)

    if current:
        # Avoid stranding a lone 1-word tail if it fits cleanly in previous chunk without crossing sentence end
        if (
            chunks
            and len(current) == 1
            and len(chunks[-1]) < max_words + 1
            and not chunks[-1][-1]["word"].endswith((".", "!", "?"))
            and (sum(len(w["word"]) + 1 for w in chunks[-1]) + len(current[0]["word"])) <= max_chunk_chars + 4
        ):
            chunks[-1].extend(current)
        else:
            chunks.append(current)

    frames: list[dict[str, Any]] = []
    for ch_words in chunks:
        chunk_text, word_spans = _layout_chunk_lines(
            ch_words,
            max_chars_per_line=max_chars_per_line,
            max_lines=max_lines,
        )
        n_words = len(ch_words)
        for idx, w_obj in enumerate(ch_words):
            f_start = w_obj["start"]
            if idx + 1 < n_words:
                f_end = max(f_start + 0.02, ch_words[idx + 1]["start"])
            else:
                f_end = max(f_start + 0.02, w_obj["end"])
            c_st, c_en = word_spans[idx]
            spans: list[dict[str, Any]] = []
            if c_st > 0:
                spans.append({"start": 0, "end": c_st, "style": "base", "text": chunk_text[:c_st]})
            spans.append({"start": c_st, "end": c_en, "style": "accent", "text": chunk_text[c_st:c_en]})
            if c_en < len(chunk_text):
                spans.append({"start": c_en, "end": len(chunk_text), "style": "base", "text": chunk_text[c_en:]})

            frames.append(
                {
                    "start": round(f_start, 3),
                    "end": round(f_end, 3),
                    "text": chunk_text,
                    "active_word": w_obj["word"],
                    "active_span": (c_st, c_en),
                    "spans": spans,
                }
            )
    return frames


def build_karaoke_capcut_styles(
    frame: dict[str, Any],
    font_size: float,
    base_font_path: str,
    bold_font_path: str,
    accent_rgb: tuple[float, float, float] = (0.96, 0.62, 0.04),
    base_rgb: tuple[float, float, float] = (0.97, 0.98, 0.99),
) -> list[dict[str, Any]]:
    """Convert one Active-Word Frame into contiguous CapCut PC RichText `styles`."""
    styles: list[dict[str, Any]] = []
    for sp in frame.get("spans", []):
        is_accent = sp["style"] == "accent"
        rgb = list(accent_rgb if is_accent else base_rgb)
        fpath = bold_font_path if is_accent else base_font_path
        sz = round(font_size + 0.5, 2) if is_accent else round(font_size, 2)
        stroke_w = 0.06 if is_accent else 0.05
        styles.append(
            {
                "fill": {
                    "alpha": 1.0,
                    "content": {
                        "render_type": "solid",
                        "solid": {"alpha": 1.0, "color": rgb},
                    },
                },
                "font": {"id": "", "path": fpath},
                "strokes": [
                    {
                        "alpha": 1.0,
                        "content": {
                            "render_type": "solid",
                            "solid": {"alpha": 1.0, "color": [0.04, 0.06, 0.10]},
                        },
                        "width": stroke_w,
                    }
                ],
                "range": [sp["start"], sp["end"]],
                "size": sz,
                "useLetterColor": True,
            }
        )
    return styles


def format_karaoke_ass_dialogue_text(
    frame: dict[str, Any],
    accent_hex: str = "#F59E0B",
) -> str:
    """Format an Active-Word Frame into an ASS Dialogue line with active-word highlight tag."""
    ass_bgr = hex_to_ass_bgr(accent_hex)
    parts: list[str] = []
    for sp in frame.get("spans", []):
        seg = sp["text"].replace("{", "(").replace("}", ")").replace("\n", r"\N")
        if sp["style"] == "accent":
            parts.append(f"{{\\b1\\c{ass_bgr}}}{seg}{{\\r}}")
        else:
            parts.append(seg)
    return "".join(parts)
