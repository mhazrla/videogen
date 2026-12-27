"""Stage 02: Segment narration into 4-8s beats and match assets via OpenCLIP + guardrails."""

from __future__ import annotations

import argparse
import html
import json
import logging
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import open_clip
import pysrt
import torch
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.cinematic_polish import asset_thumb_filename, extract_stat_callouts
from src.diagram_planner import generate_diagram_spec, ground_annotated_media_with_vision, select_diagram_beats
from src.editorial_router import (
    align_beats_to_editorial_segments_monotonic,
    choose_cutaway_motion,
    clamp_hud_text,
    is_editorial_mode,
    resolve_editorial_slot_asset,
    write_manual_assets_manifest,
)
from src.fetchers.base import meta_path_for
from src.overlay_builder import resolve_canvas_size
from src.schemas import (
    AssetMetadata,
    BriefConfig,
    OutlineData,
    UsageHistory,
    VisualBeat,
    VisualPlan,
)
from src.vision_qc import run_vision_qc_and_autoswap
from src.visual_guardrail import (
    SAFE_ANCHOR_PROMPTS,
    evaluate_asset,
    get_negative_prompts_for_mode,
)

Image.MAX_IMAGE_PIXELS = None

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("02_visual_matcher")

VAULT_DIR = PROJECT_ROOT / "vault"
VAULT_MEDIA_DIR = VAULT_DIR / "media"
CLIP_CACHE_PATH = VAULT_DIR / "clip_cache.npz"
USAGE_HISTORY_PATH = VAULT_DIR / "usage_history.json"

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm"}
MOTION_EFFECTS = ("ken_burns_in", "ken_burns_out", "pan_left", "pan_right")
CAMERA_MOTIONS = ("zoom_in", "zoom_out", "pan_left", "pan_right", "static_hold")
KEYFRAME_RATIOS = (0.20, 0.40, 0.60, 0.80)
MIN_VIDEO_SIMILARITY_IN_TOPIC = 0.20
MIN_VIDEO_SIMILARITY_OFF_TOPIC = 0.28
MIN_VIDEO_SIMILARITY = MIN_VIDEO_SIMILARITY_OFF_TOPIC
MIN_PHOTO_SIMILARITY_IN_TOPIC = 0.16
MIN_PHOTO_SIMILARITY_OFF_TOPIC = 0.26
MIN_PHOTO_SIMILARITY = MIN_PHOTO_SIMILARITY_IN_TOPIC
IN_TOPIC_REPEAT_COOLDOWN_BEATS = 12
STATIC_KEYWORDS = ("map", "blueprint", "diagram", "chart", "plan")
_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "into", "over", "were",
    "was", "are", "how", "why", "what", "when", "where", "who", "which", "their",
    "there", "about", "after", "before", "during", "between", "through", "under",
    "above", "story", "history", "historical", "documentary", "yang", "dan", "dari",
    "untuk", "dengan", "pada", "dalam", "ini", "itu", "atau", "juga", "akan",
    "american", "america", "united", "states", "world", "modern", "great", "large",
    "system", "work", "works", "time", "year", "years", "1900s", "century", "video",
    "footage", "archive", "film", "movie",
}


_WRONG_LANDMARK_TERMS = (
    "brooklyn bridge",
    "tower bridge",
    "golden gate",
    "venice",
    "amsterdam",
    "neon",
    "toll bridge",
    "night highway",
    "shopping mall",
    "supermarket",
    "modern store",
    "apartment",
    "kitchen",
    "bedroom",
    "living room",
    "furniture",
    "smartphone",
    "laptop",
)


def compute_wrong_landmark_penalty(
    meta: AssetMetadata, filename: str, brief_context_text: str
) -> float:
    """Return a strong negative penalty when an asset depicts wrong iconic landmarks or modern clutter."""
    ctx_lower = (brief_context_text or "").lower()
    hay = f"{meta.title} {' '.join(meta.keywords)} {filename}".replace("_", " ").lower()
    for term in _WRONG_LANDMARK_TERMS:
        if term in hay and term not in ctx_lower:
            return -0.25
    return 0.0


def load_episode_manifest_assets(episode_dir: Path, brief: BriefConfig) -> set[str] | None:
    """Load allowed asset filenames from episode's fetch_manifest.json (plus companion_of parent)."""
    ep_dir = Path(episode_dir).resolve()
    manifests: list[Path] = []
    own_manifest = ep_dir / "work" / "fetch_manifest.json"
    if own_manifest.exists():
        manifests.append(own_manifest)
    if brief.companion_of:
        parent_manifest = ep_dir.parent / brief.companion_of / "work" / "fetch_manifest.json"
        if parent_manifest.exists():
            manifests.append(parent_manifest)
    if not manifests:
        return None
    own_media = ep_dir / "work" / "media"
    if own_media.exists():
        ep_q = ep_dir / "work" / "quarantine"
        quarantined_names = {p.name for p in ep_q.glob("*")} if ep_q.exists() else set()
    else:
        quarantine_dir = VAULT_MEDIA_DIR.parent / "quarantine"
        quarantined_names = {p.name for p in quarantine_dir.glob("*")} if quarantine_dir.exists() else set()
    allowed: set[str] = set()
    for mp in manifests:
        try:
            data = json.loads(mp.read_text(encoding="utf-8"))
            for x in data.get("assets", []):
                name = str(x).strip()
                if name and name not in quarantined_names:
                    allowed.add(name)
        except Exception:
            continue
    return allowed


def find_non_overlapping_video_start(
    vid_dur: float,
    beat_dur: float,
    preferred_start: float,
    existing_segments: list[tuple[float, float]],
    min_gap: float = 15.0,
) -> float | None:
    """Return a trim_start >= 0 where [start, start + beat_dur] is >= min_gap away from all existing segments."""
    max_start = max(0.0, vid_dur - beat_dur - 0.2)
    if vid_dur < beat_dur + 0.2:
        return None

    def _is_valid(s: float) -> bool:
        e = s + beat_dur
        for prev_s, prev_e in existing_segments:
            if not (e + min_gap <= prev_s or s >= prev_e + min_gap):
                return False
        return True

    clamped_pref = round(max(0.0, min(preferred_start, max_start)), 2)
    if _is_valid(clamped_pref):
        return clamped_pref

    t = 0.0
    while t <= max_start:
        cand_s = round(t, 2)
        if _is_valid(cand_s):
            return cand_s
        t += 2.0
    return None


def infer_asset_source(meta: AssetMetadata, filename: str) -> str:
    """Infer normalized source key ('wikimedia', 'wikimedia_video', 'nasa', 'dvids', 'prelinger', 'pixabay', 'pexels')."""
    src = (meta.source_name or "").lower()
    fn = (filename or "").lower()
    if "wikimedia" in src and ("video" in src or meta.media_type == "video") or fn.startswith("wikivid_"):
        return "wikimedia_video"
    if "nasa" in src or fn.startswith("nasa_"):
        return "nasa"
    if "dvids" in src or fn.startswith("dvids_"):
        return "dvids"
    if "prelinger" in src or "internet archive" in src or fn.startswith("archive_"):
        return "prelinger"
    if "wikimedia" in src or fn.startswith("wikimedia_"):
        return "wikimedia"
    if "pixabay" in src or fn.startswith("pixabay_"):
        return "pixabay"
    if "pexels" in src or fn.startswith("pexels_"):
        return "pexels"
    return src or "other"


def extract_topic_terms(*texts: str) -> set[str]:
    """Extract meaningful non-stopword topic terms (len >= 3) from text inputs."""
    terms: set[str] = set()
    for txt in texts:
        for tok in re.findall(r"[a-zA-Z0-9]+", (txt or "").lower()):
            if len(tok) >= 3 and tok not in _STOPWORDS and not tok.isdigit():
                terms.add(tok)
    return terms


def compute_topic_overlap_score(meta: AssetMetadata, filename: str, topic_terms: set[str]) -> int:
    """Count how many topic terms appear in asset metadata (title, keywords, filename)."""
    if not topic_terms:
        return 0
    raw_hay = f"{meta.title} {' '.join(meta.keywords)} {filename}"
    split_hay = re.sub(r"([a-z])([A-Z])", r"\1 \2", raw_hay).replace("_", " ").lower()
    hay_tokens = set(re.findall(r"[a-zA-Z0-9]+", split_hay))
    return sum(1 for t in topic_terms if t in hay_tokens or (len(t) >= 5 and t in split_hay))


def is_noisy_archive_asset(meta: AssetMetadata, filename: str) -> bool:
    """Return True for Prelinger / general archive / video assets that must pass explicit topic overlap."""
    src = (meta.source_name or "").lower()
    fn = (filename or "").lower()
    return (
        meta.media_type == "video"
        or "prelinger" in src
        or "archive" in src
        or fn.startswith("archive_")
    )


def compute_aspect_penalty(
    meta: AssetMetadata,
    media_path: Path | None,
    canvas_format: str,
    prevent_pillarbox: bool,
    max_aspect_distortion: float,
) -> float:
    """Return -0.08 penalty when a landscape canvas receives a narrow/vertical asset."""
    if not prevent_pillarbox or canvas_format != "landscape":
        return 0.0
    cw, ch = resolve_canvas_size(canvas_format)
    canvas_aspect = cw / max(1, ch)
    w, h = int(meta.width or 0), int(meta.height or 0)
    if (w <= 0 or h <= 0) and media_path is not None and media_path.exists() and meta.media_type == "image":
        try:
            with Image.open(media_path) as im:
                w, h = im.size
        except Exception:
            w, h = 0, 0
    if w <= 0 or h <= 0:
        return 0.0
    media_aspect = w / h
    distortion = max(canvas_aspect / media_aspect, media_aspect / canvas_aspect)
    return -0.08 if distortion > max_aspect_distortion else 0.0


@dataclass
class RawBeat:
    raw_start: float
    raw_end: float
    text: str
    chapter_idx: int | None = None  # 0-based chapter index when a chapter (k >= 2) opens this beat


@dataclass
class SrtUnit:
    """An SRT cue, or a fragment of one after an exact chapter-boundary split."""

    start: float
    end: float
    text: str
    chapter_idx: int | None = None


@dataclass
class CandidateItem:
    filename: str
    media_type: str
    keyframe_sec: float
    embedding: np.ndarray
    meta: AssetMetadata


def get_audio_duration(audio_path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(audio_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return float(res.stdout.strip())


def srt_time_to_sec(t: pysrt.SubRipTime) -> float:
    return t.hours * 3600.0 + t.minutes * 60.0 + t.seconds + t.milliseconds / 1000.0


# --- PATCH S9.4: exact chapter boundary split -------------------------------------------
CHAPTER_TIMESTAMPS_REL = Path("work") / "chapter_timestamps.json"
CHAPTER_TAIL_MERGE_SEC = 1.5  # chapter-k tail shorter than this is merged into the previous beat
CHAPTER_TS_MAX_DRIFT_SEC = 1.5  # chapter_timestamps.json is stale if its total drifts more than this
CHAPTER_TEXT_VS_TS_TOLERANCE_SEC = 2.5
CHAPTER_OPENING_WORDS = 6
CHAPTER_OPENING_MIN_SCORE = 0.6
_WORD_RE = re.compile(r"[a-z0-9]+")
_SENTENCE_END_RE = re.compile(r"[.!?\u2026][\"'\u201d\u2019)\]]*$")


def _osa_distance(a: str, b: str) -> int:
    """Optimal-string-alignment (Damerau) edit distance for short words."""
    la, lb = len(a), len(b)
    d = [[0] * (lb + 1) for _ in range(la + 1)]
    for i in range(la + 1):
        d[i][0] = i
    for j in range(lb + 1):
        d[0][j] = j
    for i in range(1, la + 1):
        for j in range(1, lb + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[la][lb]


def _words_match(a: str, b: str) -> bool:
    """Exact match, or tolerant match for transcription typos (e.g. 'chagres' ~ 'shagers')."""
    if a == b:
        return True
    if min(len(a), len(b)) < 4 or abs(len(a) - len(b)) > 2:
        return False
    return _osa_distance(a, b) <= (1 if max(len(a), len(b)) <= 5 else 2)


def _fuzzy_lcs(opening: list[str], window: list[str]) -> int:
    prev = [0] * (len(window) + 1)
    for ow in opening:
        cur = [0] * (len(window) + 1)
        for j, ww in enumerate(window, start=1):
            cur[j] = prev[j - 1] + 1 if _words_match(ow, ww) else max(prev[j], cur[j - 1])
        prev = cur
    return prev[-1]


def _opening_score_at(flat_words: list[str], pos: int, opening: list[str]) -> float:
    """Score how well `opening` starts exactly at flat word `pos` (anchored, typo/number tolerant)."""
    if not opening or pos >= len(flat_words):
        return 0.0
    first = flat_words[pos]
    if not (_words_match(first, opening[0]) or (len(opening) > 1 and _words_match(first, opening[1]))):
        return 0.0
    window = flat_words[pos : pos + len(opening) + 3]
    score = _fuzzy_lcs(opening, window) / len(opening)
    if len(opening) < 3 and score < 1.0:
        return 0.0
    return score


def _clean_chapter_text(text: str) -> str:
    """Drop TTS markup (speaker labels, [style] tags) so opening words match the spoken words."""
    out = re.sub(r"\[[^\]]{1,80}\]", " ", text or "")
    out = re.sub(r"(?im)^\s*speaker\s*\d+\s*:\s*", "", out)
    return out


def load_raw_chapters(episode_dir: Path) -> list[str]:
    narasi_path = episode_dir / "narasi.txt"
    if not narasi_path.exists():
        return []
    return [c.strip() for c in narasi_path.read_text(encoding="utf-8").split("\n\n\n") if c.strip()]


def load_chapter_timestamps(
    episode_dir: Path,
    expected_count: int | None = None,
    total_duration: float | None = None,
) -> list[dict] | None:
    """Load exact TTS chapter timestamps written by 00b (work/chapter_timestamps.json).

    Returns None when the file is missing, malformed, has the wrong chapter count,
    or is stale (its total duration no longer matches vo.wav).
    """
    ts_path = episode_dir / CHAPTER_TIMESTAMPS_REL
    if not ts_path.exists():
        return None
    try:
        data = json.loads(ts_path.read_text(encoding="utf-8"))
        chapters = sorted(data.get("chapters", []), key=lambda c: int(c["chapter_number"]))
        starts = [float(c["speech_start_sec"]) for c in chapters]
        for c in chapters:
            c.setdefault("pause_start_sec", c["speech_start_sec"])
    except Exception as exc:
        logger.warning("Ignoring malformed %s (%s).", ts_path, exc)
        return None
    if not chapters or (expected_count is not None and len(chapters) != expected_count):
        logger.warning(
            "Ignoring %s: %d chapters but expected %s.", ts_path.name, len(chapters), expected_count
        )
        return None
    if any(b <= a for a, b in zip(starts, starts[1:])):
        logger.warning("Ignoring %s: chapter speech_start_sec values are not increasing.", ts_path.name)
        return None
    if total_duration is not None:
        ts_total = data.get("total_duration_sec")
        if ts_total is not None and abs(float(ts_total) - total_duration) > CHAPTER_TS_MAX_DRIFT_SEC:
            logger.warning(
                "Ignoring stale %s: total %.3fs vs vo.wav %.3fs.", ts_path.name, float(ts_total), total_duration
            )
            return None
        if starts[-1] >= total_duration:
            logger.warning("Ignoring %s: chapter start beyond audio duration.", ts_path.name)
            return None
    return chapters


def _locate_chapter_openings(
    cues: list[SrtUnit], chapter_texts: list[str]
) -> dict[int, tuple[int, int, int]]:
    """Find where each chapter k >= 2 starts in the cue stream.

    Returns {chapter_idx: (cue_idx, char_start, word_pos_in_cue)}. Sentence-boundary
    positions are preferred; the search is sequential so chapters stay ordered.
    """
    flat_words: list[str] = []
    flat_ref: list[tuple[int, int, int]] = []
    boundary_ok: list[bool] = []
    for c_idx, cue in enumerate(cues):
        low = cue.text.lower()
        for w_pos, m in enumerate(_WORD_RE.finditer(low)):
            flat_words.append(m.group(0))
            flat_ref.append((c_idx, m.start(), w_pos))
            boundary_ok.append(w_pos == 0 or bool(_SENTENCE_END_RE.search(cue.text[: m.start()].rstrip())))

    found: dict[int, tuple[int, int, int]] = {}
    search_from = 1
    for ch_idx in range(1, len(chapter_texts)):
        opening = _norm_words(_clean_chapter_text(chapter_texts[ch_idx]))[:CHAPTER_OPENING_WORDS]
        if not opening:
            continue
        hit = -1
        for require_boundary in (True, False):
            for p in range(search_from, len(flat_words)):
                if require_boundary and not boundary_ok[p]:
                    continue
                if _opening_score_at(flat_words, p, opening) >= CHAPTER_OPENING_MIN_SCORE:
                    hit = p
                    break
            if hit >= 0:
                break
        if hit >= 0:
            found[ch_idx] = flat_ref[hit]
            search_from = hit + 1
    return found


def _time_at_char(cue: SrtUnit, char_pos: int) -> float:
    n = max(1, len(cue.text))
    return cue.start + (cue.end - cue.start) * (min(max(char_pos, 0), n) / n)


def _split_cues_at_chapters(
    cues: list[SrtUnit],
    chapter_texts: list[str] | None,
    speech_starts: list[float] | None,
) -> list[SrtUnit]:
    """Hard-split the cue stream exactly where each chapter k >= 2 begins.

    Priority: exact TTS speech_start_sec (chapter_timestamps.json) for the split time,
    narasi.txt opening words for the split position inside a cue; proportional
    character timing when the opening sits mid-cue and no TTS timestamp exists.
    """
    n_ch = max(len(chapter_texts or []), len(speech_starts or []))
    if n_ch < 2 or not cues:
        return cues

    text_hits = _locate_chapter_openings(cues, chapter_texts) if chapter_texts and len(chapter_texts) > 1 else {}
    # split points: (cue_idx, char_start, split_time, chapter_idx)
    points: list[tuple[int, int, float, int]] = []
    for ch_idx in range(1, n_ch):
        hit = text_hits.get(ch_idx)
        t_exact = speech_starts[ch_idx] if speech_starts and ch_idx < len(speech_starts) else None
        if hit is not None:
            c_idx, char_pos, w_pos = hit
            cue = cues[c_idx]
            text_t = cue.start if w_pos == 0 else _time_at_char(cue, char_pos)
            if t_exact is None:
                points.append((c_idx, 0 if w_pos == 0 else char_pos, text_t, ch_idx))
                continue
            if abs(text_t - t_exact) <= CHAPTER_TEXT_VS_TS_TOLERANCE_SEC:
                points.append((c_idx, 0 if w_pos == 0 else char_pos, t_exact, ch_idx))
                continue
        if t_exact is None:
            continue
        # Time-only partition from exact TTS timestamp
        c_idx = next((i for i, c in enumerate(cues) if c.start >= t_exact - 0.35), None)
        prev_idx = (c_idx - 1) if c_idx is not None else len(cues) - 1
        if prev_idx >= 0 and cues[prev_idx].start < t_exact - 0.35 and cues[prev_idx].end > t_exact + 0.35:
            cue = cues[prev_idx]
            ratio = (t_exact - cue.start) / max(1e-6, cue.end - cue.start)
            target = ratio * len(cue.text)
            word_starts = [m.start() for m in _WORD_RE.finditer(cue.text.lower())]
            if word_starts:
                char_pos = min(word_starts, key=lambda s: abs(s - target))
                points.append((prev_idx, char_pos, t_exact, ch_idx))
                continue
        if c_idx is not None:
            points.append((c_idx, 0, t_exact, ch_idx))

    # Keep split points strictly ordered in the cue stream
    points.sort(key=lambda p: (p[0], p[1], p[3]))
    ordered: list[tuple[int, int, float, int]] = []
    for p in points:
        if ordered and ((p[0], p[1]) <= (ordered[-1][0], ordered[-1][1]) or p[3] <= ordered[-1][3]):
            continue
        ordered.append(p)
    if not ordered:
        return cues

    by_cue: dict[int, list[tuple[int, float, int]]] = {}
    for c_idx, char_pos, t_split, ch_idx in ordered:
        by_cue.setdefault(c_idx, []).append((char_pos, t_split, ch_idx))

    units: list[SrtUnit] = []
    for c_idx, cue in enumerate(cues):
        splits = by_cue.get(c_idx)
        if not splits:
            units.append(cue)
            continue
        text = cue.text
        seg_char, seg_t, seg_ch = 0, cue.start, None
        for char_pos, t_split, ch_idx in splits:
            if char_pos <= 0:
                seg_t, seg_ch = t_split, ch_idx  # chapter opens exactly at this cue
                continue
            t_cut = min(max(t_split, seg_t + 0.05), cue.end - 0.05) if cue.end - seg_t > 0.1 else t_split
            head = text[seg_char:char_pos].strip()
            if head:
                units.append(SrtUnit(seg_t, t_cut, head, seg_ch))
            seg_char, seg_t, seg_ch = char_pos, t_cut, ch_idx
        tail = text[seg_char:].strip()
        if tail:
            units.append(SrtUnit(seg_t, max(seg_t, cue.end), tail if seg_char else cue.text, seg_ch))
    return units


def segment_srt_into_beats(
    srt_path: Path,
    total_duration: float,
    min_dur: float = 4.0,
    clause_dur: float = 6.0,
    max_dur: float = 8.0,
    hook_pacing: bool = False,
    chapter_texts: list[str] | None = None,
    chapter_speech_starts: list[float] | None = None,
) -> list[tuple[float, float, str]]:
    """Group SRT blocks into contiguous beats covering [0, total_duration] without gaps."""
    beats, _ = segment_srt_into_beats_with_chapters(
        srt_path,
        total_duration,
        min_dur=min_dur,
        clause_dur=clause_dur,
        max_dur=max_dur,
        hook_pacing=hook_pacing,
        chapter_texts=chapter_texts,
        chapter_speech_starts=chapter_speech_starts,
    )
    return beats


def segment_srt_into_beats_with_chapters(
    srt_path: Path,
    total_duration: float,
    min_dur: float = 4.0,
    clause_dur: float = 5.2,
    max_dur: float = 6.5,
    hook_pacing: bool = False,
    chapter_texts: list[str] | None = None,
    chapter_speech_starts: list[float] | None = None,
    is_portrait: bool = False,
) -> tuple[list[tuple[float, float, str]], dict[int, float]]:
    """Like segment_srt_into_beats, but never lets a beat straddle a chapter boundary.

    Returns (beats, chapter_start_times) where chapter_start_times maps the 0-based
    chapter index to the exact start_sec of the beat that opens it (chapter 0 -> 0.0).
    """
    subs = pysrt.open(str(srt_path), encoding="utf-8")
    if not subs:
        raise ValueError("narasi.srt is empty.")

    cues = [
        SrtUnit(srt_time_to_sec(it.start), srt_time_to_sec(it.end), it.text.strip())
        for it in subs
    ]
    units = _split_cues_at_chapters(cues, chapter_texts, chapter_speech_starts)

    raw_beats: list[RawBeat] = []
    buf_items: list[SrtUnit] = []

    def _buf_beat(items: list[SrtUnit]) -> RawBeat:
        return RawBeat(
            raw_start=items[0].start,
            raw_end=items[-1].end,
            text=" ".join(x.text.strip() for x in items),
            chapter_idx=items[0].chapter_idx,
        )

    for item in units:
        if not buf_items:
            buf_items.append(item)
            continue

        if item.chapter_idx is not None:
            # Hard chapter boundary: never merge the end of chapter k with chapter k+1.
            tail = _buf_beat(buf_items)
            tail_dur = tail.raw_end - tail.raw_start
            if tail_dur < CHAPTER_TAIL_MERGE_SEC and raw_beats and tail.chapter_idx is None:
                prev = raw_beats[-1]
                raw_beats[-1] = RawBeat(
                    raw_start=prev.raw_start,
                    raw_end=tail.raw_end,
                    text=f"{prev.text} {tail.text}".strip(),
                    chapter_idx=prev.chapter_idx,
                )
            else:
                raw_beats.append(tail)
            buf_items = [item]
            continue

        cur_start = buf_items[0].start
        cur_end = buf_items[-1].end
        cur_dur = cur_end - cur_start

        if is_portrait:
            eff_min, eff_clause, eff_max = 2.0, 2.6, 3.2
        elif hook_pacing:
            if cur_start < 30.0:
                eff_min, eff_clause, eff_max = 3.0, 3.8, 4.5
            else:
                eff_min, eff_clause, eff_max = 4.0, 5.2, 6.5
        else:
            eff_min, eff_clause, eff_max = min_dur, clause_dur, max_dur

        next_end = item.end
        projected_dur = next_end - cur_start

        last_text = buf_items[-1].text.strip()
        ends_sentence = last_text.endswith((".", "!", "?"))
        ends_clause = last_text.endswith((",", ";", ":"))

        should_flush = False
        if cur_dur >= eff_min and ends_sentence:
            should_flush = True
        elif cur_dur >= eff_clause and ends_clause:
            should_flush = True
        elif projected_dur > (eff_max + 0.2) and cur_dur >= eff_min:
            should_flush = True
        elif cur_dur >= eff_max:
            should_flush = True

        if should_flush:
            raw_beats.append(_buf_beat(buf_items))
            buf_items = [item]
        else:
            buf_items.append(item)

    if buf_items:
        last = _buf_beat(buf_items)
        cur_start, cur_end, cur_text = last.raw_start, last.raw_end, last.text
        if raw_beats and last.chapter_idx is None and (cur_end - cur_start) < max(2.0, min_dur - 0.5):
            prev = raw_beats[-1]
            if (cur_end - prev.raw_start) <= (max_dur + 2.0):
                raw_beats[-1] = RawBeat(
                    raw_start=prev.raw_start,
                    raw_end=cur_end,
                    text=f"{prev.text} {cur_text}".strip(),
                    chapter_idx=prev.chapter_idx,
                )
            else:
                raw_beats.append(last)
        else:
            raw_beats.append(last)

    # Make contiguous [0.0, total_duration]; chapter-opening beats start exactly at the split.
    contiguous: list[tuple[float, float, str]] = []
    chapter_starts: dict[int, float] = {0: 0.0}
    prev_end = 0.0
    for idx, rb in enumerate(raw_beats):
        start_sec = round(prev_end, 3)
        if rb.chapter_idx is not None and idx > 0:
            chapter_starts[rb.chapter_idx] = start_sec
        if idx == len(raw_beats) - 1:
            end_sec = round(total_duration, 3)
        else:
            nxt = raw_beats[idx + 1]
            boundary = nxt.raw_start if nxt.chapter_idx is not None else (rb.raw_end + nxt.raw_start) / 2.0
            end_sec = round(max(start_sec + 0.5, min(total_duration - 0.5, boundary)), 3)
        contiguous.append((start_sec, end_sec, rb.text))
        prev_end = end_sec

    return contiguous, chapter_starts


def _norm_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def _bounds_from_starts(
    outline: OutlineData, starts: list[float], total_duration: float
) -> list[tuple[int, str, float, float]]:
    boundaries: list[tuple[int, str, float, float]] = []
    for idx, ch in enumerate(outline.chapters):
        st = 0.0 if idx == 0 else round(starts[idx], 3)
        en = total_duration if idx == len(outline.chapters) - 1 else max(st + 0.1, starts[idx + 1] - 0.001)
        boundaries.append((ch.chapter_number, ch.title, st, en))
    return boundaries


_ANCHOR_NUM_RE = re.compile(
    r"\b(?:\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(?:tons?|tonnes?|feet|foot|meters?|miles?|kilometers?|km|years?|percent|%|million|billion)\b",
    re.IGNORECASE,
)
_ANCHOR_ENTITY_RE = re.compile(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,3})\b")
_ANCHOR_MECH_RE = re.compile(
    r"\b(swing|pivot|hydraulic|aqueduct|trough|watertight|seal|lock\s+gate|turbine|paradox|cantilever|truss|steel\s+arch)\b",
    re.IGNORECASE,
)


def extract_anchor_moments(
    srt_path: Path,
    topic_context: str = "",
    min_spacing_sec: float = 6.0,
    max_anchors: int = 10,
) -> list[dict[str, Any]]:
    """Extract phrase-anchored hero moments with exact SRT start/end timestamps."""
    if not srt_path.exists():
        return []
    subs = pysrt.open(str(srt_path), encoding="utf-8")
    scored: list[tuple[float, float, float, str]] = []
    for sub in subs:
        txt = (sub.text or "").replace("\r", " ").replace("\n", " ").strip()
        if not txt:
            continue
        st = sub.start.ordinal / 1000.0
        en = sub.end.ordinal / 1000.0
        score = 0.0
        phrase = ""
        m_num = _ANCHOR_NUM_RE.search(txt)
        if m_num:
            score += 3.0
            phrase = m_num.group(0)
        m_ent = _ANCHOR_ENTITY_RE.search(txt)
        if m_ent:
            score += 2.2
            if not phrase:
                phrase = m_ent.group(1)
        m_mech = _ANCHOR_MECH_RE.search(txt)
        if m_mech:
            score += 1.6
            if not phrase:
                phrase = m_mech.group(0)
        if topic_context and any(w in txt.lower() for w in topic_context.lower().split() if len(w) > 4):
            score += 0.5
        if score >= 2.0 and phrase:
            scored.append((score, st, en, phrase))

    scored.sort(key=lambda x: (-x[0], x[1]))
    chosen: list[dict[str, Any]] = []
    for sc, st, en, phrase in scored:
        if len(chosen) >= max_anchors:
            break
        if any(abs(st - c["anchor_start_sec"]) < min_spacing_sec for c in chosen):
            continue
        chosen.append(
            {
                "anchor_start_sec": round(st, 3),
                "anchor_end_sec": round(en, 3),
                "anchor_phrase": phrase,
                "score": round(sc, 2),
            }
        )
    chosen.sort(key=lambda c: c["anchor_start_sec"])
    return chosen


def apply_moment_locking(
    beats_raw: list[tuple[float, float, str]],
    anchors: list[dict[str, Any]],
    tolerance_sec: float = 0.15,
) -> tuple[list[tuple[float, float, str]], dict[int, dict[str, Any]]]:
    """Snap/split beat boundaries to anchor_start_sec within tolerance and mark hero beats."""
    if not beats_raw or not anchors:
        return beats_raw, {}

    beats = [list(b) for b in beats_raw]
    hero_meta: dict[int, dict[str, Any]] = {}

    for anc in anchors:
        target_t = float(anc["anchor_start_sec"])
        phrase = str(anc.get("anchor_phrase", ""))
        # 1) Check if an existing beat boundary is already close (<= 0.55s) and snap it
        best_idx = None
        best_diff = 999.0
        for idx, (st, en, _) in enumerate(beats):
            diff = abs(st - target_t)
            if diff < best_diff:
                best_diff = diff
                best_idx = idx
        if best_idx is not None and best_diff <= 0.55 and best_idx > 0:
            prev_st = beats[best_idx - 1][0]
            cur_en = beats[best_idx][1]
            if (target_t - prev_st) >= 1.2 and (cur_en - target_t) >= 1.2:
                beats[best_idx - 1][1] = round(target_t, 3)
                beats[best_idx][0] = round(target_t, 3)
            hero_meta[best_idx + 1] = {"is_hero_moment": True, "anchor_phrase": phrase}
            continue

        # 2) Otherwise split the containing beat if both halves >= 1.4s
        for idx, (st, en, txt) in enumerate(beats):
            if (st + 1.4) <= target_t <= (en - 1.4):
                words = txt.split()
                split_pos = max(1, min(len(words) - 1, int(round(len(words) * ((target_t - st) / max(0.1, en - st))))))
                txt_a = " ".join(words[:split_pos]) or txt
                txt_b = " ".join(words[split_pos:]) or txt
                beats[idx : idx + 1] = [
                    [st, round(target_t, 3), txt_a],
                    [round(target_t, 3), en, txt_b],
                ]
                # Shift any existing hero_meta indices after idx
                shifted: dict[int, dict[str, Any]] = {}
                for k, v in hero_meta.items():
                    shifted[k + 1 if k > idx + 1 else k] = v
                hero_meta = shifted
                hero_meta[idx + 2] = {"is_hero_moment": True, "anchor_phrase": phrase}
                break
        else:
            if best_idx is not None and best_diff <= max(tolerance_sec, 1.2):
                hero_meta[best_idx + 1] = {"is_hero_moment": True, "anchor_phrase": phrase}

    # Ensure strict contiguity
    for i in range(len(beats) - 1):
        beats[i][1] = beats[i + 1][0]
    return [(float(a), float(b), str(c)) for a, b, c in beats], hero_meta


def assign_beat_chapters(
    beats_raw: list[tuple[float, float, str]],
    chapter_bounds: list[tuple[int, str, float, float]],
) -> list[tuple[int, str, bool]]:
    """Return (chapter_number, chapter_title, is_chapter_start) for every beat."""
    seen: set[int] = set()
    out: list[tuple[int, str, bool]] = []
    for start_sec, end_sec, _ in beats_raw:
        mid_t = (start_sec + end_sec) / 2.0
        ch_num, ch_title = 1, ""
        for c_num, c_tit, c_s, c_e in chapter_bounds:
            if c_s <= mid_t <= c_e:
                ch_num, ch_title = c_num, c_tit
                break
        out.append((ch_num, ch_title, ch_num not in seen))
        seen.add(ch_num)
    return out


def compute_chapter_boundaries(
    episode_dir: Path,
    outline: OutlineData | None,
    total_duration: float,
    beats_raw: list[tuple[float, float, str]] | None = None,
    chapter_start_times: list[float] | None = None,
) -> list[tuple[int, str, float, float]]:
    """Map chapters onto [0, total_duration].

    Priority: exact TTS timestamps (work/chapter_timestamps.json) -> exact beat-split
    chapter starts -> SRT text alignment on beats -> word-count proportional fallback.
    """
    if not outline or not outline.chapters:
        return [(1, "", 0.0, total_duration)]

    n_ch = len(outline.chapters)
    if n_ch > 1:
        ts = load_chapter_timestamps(episode_dir, expected_count=n_ch, total_duration=total_duration)
        if ts:
            return _bounds_from_starts(outline, [float(c["speech_start_sec"]) for c in ts], total_duration)
        if chapter_start_times and len(chapter_start_times) == n_ch and all(
            b > a for a, b in zip(chapter_start_times, chapter_start_times[1:])
        ):
            return _bounds_from_starts(outline, list(chapter_start_times), total_duration)

    raw_chapters = load_raw_chapters(episode_dir)

    # Exact SRT Chapter Alignment: lock chapter k >= 2 to actual beat where chapter opening text appears
    if beats_raw and len(raw_chapters) == len(outline.chapters) and len(outline.chapters) > 1:
        beat_word_lists = [_norm_words(b_txt) for _, _, b_txt in beats_raw]
        matched_starts: list[float] = [0.0]
        search_from_idx = 1

        for ch_idx in range(1, len(raw_chapters)):
            opening_words = _norm_words(raw_chapters[ch_idx])[:8]
            best_idx = -1
            best_score = 0.0
            if opening_words:
                op_prefix = " ".join(opening_words[:4])
                op_set = set(opening_words[:6])
                for b_i in range(search_from_idx, len(beats_raw)):
                    b_words = beat_word_lists[b_i]
                    if not b_words:
                        continue
                    b_str = " ".join(b_words)
                    if op_prefix and op_prefix in b_str:
                        best_idx = b_i
                        best_score = 1.0
                        break
                    overlap = len(op_set & set(b_words)) / max(1, len(op_set))
                    if overlap > best_score and overlap >= 0.5:
                        best_score = overlap
                        best_idx = b_i
            if best_idx > 0:
                matched_starts.append(beats_raw[best_idx][0])
                search_from_idx = best_idx + 1
            else:
                matched_starts = []
                break

        if len(matched_starts) == len(outline.chapters):
            boundaries: list[tuple[int, str, float, float]] = []
            for idx, ch in enumerate(outline.chapters):
                st = matched_starts[idx]
                en = total_duration if idx == len(outline.chapters) - 1 else max(st + 0.1, matched_starts[idx + 1] - 0.001)
                boundaries.append((ch.chapter_number, ch.title, st, en))
            return boundaries

    weights: list[int] = []
    if len(raw_chapters) == len(outline.chapters):
        weights = [max(1, len(c.split())) for c in raw_chapters]
    if not weights:
        weights = [max(1, ch.target_words) for ch in outline.chapters]

    total_w = sum(weights)
    boundaries = []
    cursor = 0.0
    for idx, ch in enumerate(outline.chapters):
        frac = weights[idx] / total_w
        end = total_duration if idx == len(outline.chapters) - 1 else cursor + total_duration * frac
        boundaries.append((ch.chapter_number, ch.title, cursor, end))
        cursor = end
    return boundaries


def load_clip_model() -> tuple[torch.nn.Module, object, object, str]:
    device = "cuda" if torch.cuda.is_available() else "cpu"
    logger.info("Loading OpenCLIP ViT-B-32 (laion2b_s34b_b79k) on %s...", device)
    import safetensors.torch as _st

    _orig_load_file = _st.load_file

    def _safe_load_file(filename, device="cpu", **kwargs):
        if sys.platform == "win32":
            return _st.load(Path(filename).read_bytes())
        try:
            return _orig_load_file(filename, device=device, **kwargs)
        except OSError:
            return _st.load(Path(filename).read_bytes())

    _st.load_file = _safe_load_file
    try:
        model, _, preprocess = open_clip.create_model_and_transforms(
            "ViT-B-32", pretrained="laion2b_s34b_b79k", device=device
        )
    finally:
        _st.load_file = _orig_load_file
    model.eval()
    tokenizer = open_clip.get_tokenizer("ViT-B-32")
    return model, preprocess, tokenizer, device


def _encode_pil_image(
    pil_img: Image.Image, model: torch.nn.Module, preprocess, device: str
) -> np.ndarray:
    tensor = preprocess(pil_img.convert("RGB")).unsqueeze(0).to(device)
    with torch.no_grad():
        feat = model.encode_image(tensor)
        feat = feat / feat.norm(dim=-1, keepdim=True)
    return feat.squeeze(0).cpu().numpy().astype(np.float32)


def _extract_video_keyframes(
    vid_path: Path, model: torch.nn.Module, preprocess, device: str
) -> list[tuple[float, np.ndarray]]:
    """Extract non-dark keyframes at 20/40/60/80% and return (timestamp_sec, embedding)."""
    cap = cv2.VideoCapture(str(vid_path))
    if not cap.isOpened():
        return []

    results: list[tuple[float, np.ndarray]] = []
    try:
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        if frame_count <= 0 or fps <= 0:
            return []

        for ratio in KEYFRAME_RATIOS:
            idx = min(frame_count - 1, max(0, int(frame_count * ratio)))
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            if float(np.mean(gray)) < 15.0 or float(np.std(gray)) < 5.0:
                continue
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            emb = _encode_pil_image(Image.fromarray(rgb), model, preprocess, device)
            results.append((round(idx / fps, 2), emb))

        # Fallback to midpoint if all 4 keyframes were dark
        if not results:
            idx = frame_count // 2
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if ok and frame is not None:
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                emb = _encode_pil_image(Image.fromarray(rgb), model, preprocess, device)
                results.append((round(idx / fps, 2), emb))
    finally:
        cap.release()
    return results


def build_or_load_index(
    model: torch.nn.Module,
    preprocess,
    device: str,
    force_reindex: bool = False,
    media_dirs: list[Path] | None = None,
) -> tuple[list[CandidateItem], dict[str, int]]:
    """Load vault/clip_cache.npz and embed only new/updated media files."""
    scan_dirs = [d for d in (media_dirs or [VAULT_MEDIA_DIR]) if d.exists()]
    if not scan_dirs:
        scan_dirs = [VAULT_MEDIA_DIR]
    media_files = sorted(
        p
        for d in scan_dirs
        for p in d.iterdir()
        if p.is_file() and p.suffix.lower() in (IMAGE_EXTS | VIDEO_EXTS)
    )
    if not media_files:
        raise RuntimeError(f"No media assets found in {[str(d) for d in scan_dirs]}")

    cached_by_asset: dict[str, list[tuple[float, float, np.ndarray]]] = {}
    if CLIP_CACHE_PATH.exists() and not force_reindex:
        try:
            data = np.load(CLIP_CACHE_PATH, allow_pickle=False)
            c_names = data["asset_names"]
            c_mtimes = data["mtimes"]
            c_kftimes = data["keyframe_times"]
            c_embs = data["embeddings"]
            for i in range(len(c_names)):
                fname = str(c_names[i])
                cached_by_asset.setdefault(fname, []).append(
                    (float(c_mtimes[i]), float(c_kftimes[i]), c_embs[i])
                )
        except Exception as exc:
            logger.warning("Could not read clip_cache.npz (%s); rebuilding.", exc)
            cached_by_asset = {}

    all_names: list[str] = []
    all_mtimes: list[float] = []
    all_kftimes: list[float] = []
    all_embs: list[np.ndarray] = []
    candidates: list[CandidateItem] = []

    cache_hits = 0
    newly_indexed = 0
    cache_dirty = False

    for mpath in media_files:
        meta_file = meta_path_for(mpath)
        if not meta_file.exists():
            continue
        meta = AssetMetadata.model_validate_json(meta_file.read_text(encoding="utf-8"))
        mtime = round(mpath.stat().st_mtime, 3)
        ext = mpath.suffix.lower()
        mtype = "image" if ext in IMAGE_EXTS else "video"

        entries = cached_by_asset.get(mpath.name)
        if entries and abs(entries[0][0] - mtime) < 0.01:
            cache_hits += 1
            for _, kf_t, emb in entries:
                all_names.append(mpath.name)
                all_mtimes.append(mtime)
                all_kftimes.append(kf_t)
                all_embs.append(emb)
                candidates.append(CandidateItem(mpath.name, mtype, kf_t, emb, meta))
            continue

        if model is None:
            # Memory-constrained fallback: use zero vector if uncached so cached assets still match
            zero_emb = np.zeros((512,), dtype=np.float32)
            candidates.append(CandidateItem(mpath.name, mtype, 0.0, zero_emb, meta))
            continue

        cache_dirty = True
        newly_indexed += 1
        if mtype == "image":
            with Image.open(mpath) as im:
                emb = _encode_pil_image(im, model, preprocess, device)
            kfs = [(0.0, emb)]
        else:
            kfs = _extract_video_keyframes(mpath, model, preprocess, device)

        for kf_t, emb in kfs:
            all_names.append(mpath.name)
            all_mtimes.append(mtime)
            all_kftimes.append(kf_t)
            all_embs.append(emb)
            candidates.append(CandidateItem(mpath.name, mtype, kf_t, emb, meta))

    if cache_dirty or not CLIP_CACHE_PATH.exists():
        VAULT_DIR.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            CLIP_CACHE_PATH,
            asset_names=np.array(all_names, dtype=str),
            mtimes=np.array(all_mtimes, dtype=np.float64),
            keyframe_times=np.array(all_kftimes, dtype=np.float32),
            embeddings=np.vstack(all_embs).astype(np.float32),
        )
        logger.info("Updated clip_cache.npz (%d vectors).", len(all_names))

    stats = {"cache_hits": cache_hits, "newly_indexed": newly_indexed, "total_vectors": len(all_names)}
    return candidates, stats


def _generate_thumbnail(media_path: Path, media_type: str, keyframe_sec: float, out_thumb: Path) -> None:
    if out_thumb.exists():
        return
    out_thumb.parent.mkdir(parents=True, exist_ok=True)
    if media_type == "image":
        with Image.open(media_path) as im:
            im = im.convert("RGB")
            im.thumbnail((320, 180))
            im.save(out_thumb, quality=80)
    else:
        cap = cv2.VideoCapture(str(media_path))
        try:
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(keyframe_sec * fps))
            ok, frame = cap.read()
            if ok and frame is not None:
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                im = Image.fromarray(rgb)
                im.thumbnail((320, 180))
                im.save(out_thumb, quality=80)
        finally:
            cap.release()


def write_storyboard_html(
    episode_dir: Path, plan: VisualPlan, guardrail_summary: str = "off", media_dir: Path | None = None
) -> Path:
    html_path = episode_dir / "work" / "storyboard_preview.html"
    thumbs_dir = episode_dir / "work" / "thumbs"
    rows_html: list[str] = []
    own_media = episode_dir / "work" / "media"

    for beat in plan.beats:
        thumb_src_name = beat.fallback_asset if (beat.media_type == "motion_diagram" and beat.fallback_asset) else beat.asset_filename
        thumb_media_type = "video" if Path(thumb_src_name).suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"} else "image"
        thumb_name = asset_thumb_filename(thumb_src_name, beat.clip_start_sec)
        thumb_path = thumbs_dir / thumb_name
        src_path = VAULT_MEDIA_DIR / thumb_src_name
        if getattr(beat, "editorial_asset_path", None) and Path(str(beat.editorial_asset_path)).exists():
            src_path = Path(str(beat.editorial_asset_path))
        else:
            for candidate_dir in (media_dir, own_media, VAULT_MEDIA_DIR):
                if candidate_dir is not None and (candidate_dir / thumb_src_name).exists():
                    src_path = candidate_dir / thumb_src_name
                    break
        _generate_thumbnail(
            src_path,
            thumb_media_type if beat.media_type == "motion_diagram" else beat.media_type,
            beat.clip_start_sec or 0.0,
            thumb_path,
        )
        rel_thumb = f"thumbs/{thumb_name}"
        badge_cls = "video" if beat.media_type == "video" else "image"
        diag_tpl = (beat.diagram_spec or {}).get("template", "") if beat.diagram_spec else ""
        type_label = f"DIAGRAM ({diag_tpl})" if beat.media_type == "motion_diagram" else beat.media_type.upper()
        ch_tag = (
            f"<div class='chap'>Ch.{beat.chapter_number}: {html.escape(beat.chapter_title)}</div>"
            if beat.is_chapter_start and beat.chapter_title
            else ""
        )
        stat_tag = (
            f"<div class='stat'>STAT: {html.escape(beat.stat_callout.get('value', ''))} ({html.escape(beat.stat_callout.get('label', ''))})</div>"
            if beat.stat_callout
            else ""
        )
        cam_label = beat.camera_motion or beat.motion_effect
        rows_html.append(
            f"<tr>"
            f"<td><b>#{beat.beat_index:03d}</b><br>{beat.start_sec:.2f}s - {beat.end_sec:.2f}s<br>"
            f"({beat.duration_sec:.2f}s)</td>"
            f"<td><img src='{rel_thumb}' width='240' loading='lazy'><br>"
            f"<span class='tag {badge_cls}'>{html.escape(type_label)}</span> "
            f"<code>{html.escape(cam_label)}</code></td>"
            f"<td>{ch_tag}{stat_tag}{html.escape(beat.narration_text)}</td>"
            f"<td><b>{beat.similarity_score:.3f}</b><br><small>{html.escape(beat.asset_filename)}</small><br>"
            f"<small class='badge'>{html.escape(beat.source_badge_text)}</small></td>"
            f"</tr>"
        )

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Storyboard Preview — {html.escape(plan.episode_id)}</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 24px; background: #111; color: #eee; }}
  h1 {{ margin-bottom: 4px; }}
  p.meta {{ color: #aaa; margin-top: 0; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 16px; }}
  th, td {{ border: 1px solid #333; padding: 10px; vertical-align: top; text-align: left; }}
  th {{ background: #1e1e1e; }}
  img {{ border-radius: 4px; display: block; margin-bottom: 6px; }}
  .tag {{ display: inline-block; padding: 2px 6px; border-radius: 3px; font-size: 11px; font-weight: 700; }}
  .tag.image {{ background: #1f4e79; color: #fff; }}
  .tag.video {{ background: #7f3f00; color: #ffd28a; }}
  .chap {{ color: #7cc7ff; font-weight: 600; margin-bottom: 4px; font-size: 12px; }}
  .badge {{ color: #9be09b; }}
</style>
</head>
<body>
  <h1>Storyboard Preview: {html.escape(plan.episode_id)}</h1>
  <p class="meta">Total Beats: {len(plan.beats)} | Total Duration: {plan.total_duration_sec:.2f}s | Guardrail: {html.escape(guardrail_summary)}</p>
  <table>
    <thead>
      <tr><th>Beat & Time</th><th>Visual & Motion</th><th>Narration</th><th>Score & Attribution</th></tr>
    </thead>
    <tbody>
      {"".join(rows_html)}
    </tbody>
  </table>
</body>
</html>
"""
    html_path.write_text(doc, encoding="utf-8")
    return html_path


def _compute_beat_dhash(
    media_path: Path,
    media_type: str,
    clip_start_sec: float = 0.0,
) -> Optional[np.ndarray]:
    """Compute a 64-bit 9x8 grayscale difference hash for an image or video middle frame."""
    if not media_path.exists():
        return None
    try:
        if media_type == "video" or media_path.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"}:
            cap = cv2.VideoCapture(str(media_path))
            if not cap.isOpened():
                return None
            try:
                fps_val = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
                total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                target_f = int(round(max(0.0, float(clip_start_sec)) * fps_val)) + 15
                if total_frames > 0:
                    target_f = min(max(0, target_f), max(0, total_frames - 1))
                cap.set(cv2.CAP_PROP_POS_FRAMES, target_f)
                ok, frame_bgr = cap.read()
                if not ok or frame_bgr is None:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    ok, frame_bgr = cap.read()
                if not ok or frame_bgr is None:
                    return None
                gray = cv2.cvtColor(cv2.resize(frame_bgr, (9, 8)), cv2.COLOR_BGR2GRAY).astype(np.int16)
                if float(np.std(gray)) < 1.0:
                    return None
                return (gray[:, 1:] > gray[:, :-1]).flatten()
            finally:
                cap.release()
        with Image.open(media_path) as im:
            gray = np.asarray(im.convert("L").resize((9, 8)), dtype=np.int16)
            if float(np.std(gray)) < 1.0:
                return None
            return (gray[:, 1:] > gray[:, :-1]).flatten()
    except Exception:
        return None


def apply_perceptual_dedup_sweep(
    plan: VisualPlan,
    media_dir: Path,
    candidates: list[CandidateItem],
    hamming_threshold: int = 6,
) -> int:
    """Swap visually near-identical beats (different filenames, dHash <= threshold) to distinct candidates."""
    used_files = {
        b.asset_filename
        for b in plan.beats
        if b.asset_filename and b.asset_type != "motion_diagram"
    }
    used_hashes: list[np.ndarray] = []
    cand_hash_cache: dict[str, Optional[np.ndarray]] = {}
    swapped = 0
    prev_hero_seg = ""

    def _cand_hash(c: CandidateItem) -> Optional[np.ndarray]:
        if c.filename not in cand_hash_cache:
            cand_hash_cache[c.filename] = _compute_beat_dhash(
                media_dir / c.filename, c.media_type, c.keyframe_sec
            )
        return cand_hash_cache[c.filename]

    for b in plan.beats:
        if b.asset_type == "motion_diagram" or not b.asset_filename or b.asset_filename.startswith("EDITORIAL_PLACEHOLDER:"):
            continue
        if b.visual_type == "hero_clip" and b.segment_id and b.segment_id == prev_hero_seg:
            continue
        if b.visual_type == "hero_clip":
            prev_hero_seg = b.segment_id or ""
        else:
            prev_hero_seg = ""

        src_path = Path(b.editorial_asset_path) if b.editorial_asset_path else (media_dir / b.asset_filename)
        h = _compute_beat_dhash(src_path, b.media_type, float(b.clip_start_sec or 0.0))
        if h is None:
            continue
        is_dup = any(int(np.sum(h != uh)) <= hamming_threshold for uh in used_hashes)
        if not is_dup or b.visual_type in ("hero_clip", "cutaway_pan"):
            used_hashes.append(h)
            continue

        # Find a visually distinct unused candidate
        replacement: Optional[CandidateItem] = None
        rep_hash: Optional[np.ndarray] = None
        for c in candidates:
            if c.filename in used_files:
                continue
            ch = _cand_hash(c)
            if ch is not None and any(int(np.sum(ch != uh)) <= hamming_threshold for uh in used_hashes):
                continue
            replacement = c
            rep_hash = ch
            break

        if replacement is not None:
            b.asset_filename = replacement.filename
            b.editorial_asset_path = None
            b.media_type = replacement.media_type  # type: ignore[arg-type]
            b.asset_type = replacement.media_type  # type: ignore[arg-type]
            b.source_badge_text = f"{replacement.meta.source_name} · {replacement.meta.license}"
            b.archive_label = b.source_badge_text
            if replacement.media_type == "video":
                vid_dur = replacement.meta.duration_sec or 35.0
                cs = round(max(0.0, min(replacement.keyframe_sec, max(0.0, vid_dur - b.duration_sec - 0.5))), 2)
                b.clip_start_sec = cs
                b.video_start_sec = cs
                b.trim_start = cs
                b.trim_end = round(cs + b.duration_sec, 3)
                b.motion_effect = "static_clip"
                b.camera_motion = "static_clip"
            else:
                b.clip_start_sec = None
                b.video_start_sec = None
                b.trim_start = None
                b.trim_end = None
                b.motion_effect = "ken_burns_in"
                b.camera_motion = "zoom_in"
            used_files.add(replacement.filename)
            if rep_hash is not None:
                used_hashes.append(rep_hash)
            swapped += 1
        else:
            used_hashes.append(h)
    return swapped


def apply_rejected_assets_sweep(
    plan: VisualPlan,
    rejected_assets: set[str],
    candidates: list[CandidateItem],
    strict_unique: bool = True,
) -> int:
    """Ensure no beat or candidate_backups retains an asset in episode-wide rejected_assets."""
    if not rejected_assets:
        return 0
    used_files = {
        b.asset_filename
        for b in plan.beats
        if b.asset_filename and b.asset_filename not in rejected_assets and b.asset_type != "motion_diagram"
    }
    swapped = 0
    for b in plan.beats:
        if b.candidate_backups:
            b.candidate_backups = [fn for fn in b.candidate_backups if fn not in rejected_assets]
        if b.asset_type == "motion_diagram" or not b.asset_filename:
            continue
        if b.asset_filename not in rejected_assets:
            continue
        pool = [c for c in candidates if c.filename not in rejected_assets]
        replacement = next((c for c in pool if (not strict_unique or c.filename not in used_files)), None)
        if replacement is None and not strict_unique and pool:
            replacement = pool[0]
        if replacement is not None:
            b.asset_filename = replacement.filename
            b.media_type = replacement.media_type  # type: ignore[assignment]
            b.asset_type = replacement.media_type  # type: ignore[assignment]
            b.source_badge_text = f"{replacement.meta.source_name} · {replacement.meta.license}"
            b.archive_label = b.source_badge_text
            if replacement.media_type == "video":
                vid_dur = replacement.meta.duration_sec or 35.0
                cs = round(max(0.0, min(replacement.keyframe_sec, max(0.0, vid_dur - b.duration_sec - 0.5))), 2)
                b.clip_start_sec = cs
                b.video_start_sec = cs
                b.trim_start = cs
                b.trim_end = round(cs + b.duration_sec, 3)
            else:
                b.clip_start_sec = None
                b.video_start_sec = None
                b.trim_start = None
                b.trim_end = None
            b.vision_qc_status = "auto_swapped"
            b.vision_qc_note = "Swapped from global rejected_assets blacklist"
            used_files.add(replacement.filename)
            swapped += 1
        else:
            b.vision_qc_status = "flagged"
            b.vision_qc_note = "No clean replacement outside rejected_assets"
    return swapped


def run(episode_dir: Path, force: bool = False) -> None:
    t0 = time.perf_counter()
    brief_path = episode_dir / "brief.json"
    outline_path = episode_dir / "outline.json"
    vo_path = episode_dir / "vo.wav"
    srt_path = episode_dir / "narasi.srt"
    plan_path = episode_dir / "visual_plan.json"
    pacing_path = episode_dir / "work" / "pacing_report.txt"
    preview_path = episode_dir / "work" / "storyboard_preview.html"

    for req in (brief_path, vo_path, srt_path):
        if not req.exists():
            raise FileNotFoundError(f"Required input missing: {req}")

    if (
        plan_path.exists()
        and pacing_path.exists()
        and preview_path.exists()
        and not force
    ):
        try:
            VisualPlan.model_validate_json(plan_path.read_text(encoding="utf-8"))
            logger.info("Idempotent skip: visual_plan.json, pacing_report.txt, and storyboard_preview.html already exist.")
            return
        except Exception:
            pass

    brief = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))
    outline = (
        OutlineData.model_validate_json(outline_path.read_text(encoding="utf-8"))
        if outline_path.exists()
        else None
    )

    total_duration = get_audio_duration(vo_path)

    # PATCH S9.4: exact chapter boundaries (TTS timestamps first, then narasi.txt openings)
    n_chapters = len(outline.chapters) if outline and outline.chapters else 0
    chapter_texts: list[str] | None = None
    chapter_speech_starts: list[float] | None = None
    if n_chapters > 1:
        raw_chapters = load_raw_chapters(episode_dir)
        if len(raw_chapters) == n_chapters:
            chapter_texts = raw_chapters
        ts = load_chapter_timestamps(episode_dir, expected_count=n_chapters, total_duration=total_duration)
        if ts:
            chapter_speech_starts = [float(c["speech_start_sec"]) for c in ts]

    is_portrait_mode = brief.canvas_format == "portrait" or brief.upload_target == "youtube_shorts"
    seg_kwargs = dict(
        hook_pacing=brief.enable_hook_pacing,
        chapter_texts=chapter_texts,
        chapter_speech_starts=chapter_speech_starts,
        is_portrait=is_portrait_mode,
    )
    if is_portrait_mode:
        seg_kwargs.update(min_dur=2.0, clause_dur=2.6, max_dur=3.2)
    beats_raw, ch_start_map = segment_srt_into_beats_with_chapters(srt_path, total_duration, **seg_kwargs)
    anchors = extract_anchor_moments(srt_path, topic_context=f"{brief.title} {brief.topic}")
    beats_raw, hero_meta_by_beat = apply_moment_locking(beats_raw, anchors)
    if hero_meta_by_beat:
        logger.info("Moment-Locking: locked %d hero moments to SRT anchor phrases.", len(hero_meta_by_beat))
    chapter_start_times = (
        [ch_start_map[i] for i in range(n_chapters)]
        if n_chapters > 1 and all(i in ch_start_map for i in range(n_chapters))
        else None
    )
    if n_chapters > 1:
        logger.info(
            "Chapter split source: %s; chapter beat starts: %s",
            "chapter_timestamps.json" if chapter_speech_starts else ("narasi.txt openings" if chapter_texts else "none"),
            {k + 1: v for k, v in sorted(ch_start_map.items())},
        )
    chapter_bounds = compute_chapter_boundaries(
        episode_dir,
        outline,
        total_duration,
        beats_raw=beats_raw,
        chapter_start_times=chapter_start_times,
    )
    beat_chapters = assign_beat_chapters(beats_raw, chapter_bounds)

    usage_history = (
        UsageHistory.model_validate_json(USAGE_HISTORY_PATH.read_text(encoding="utf-8"))
        if USAGE_HISTORY_PATH.exists()
        else UsageHistory()
    )

    ep_media_dirs: list[Path] = []
    own_media = episode_dir / "work" / "media"
    if own_media.exists() and any(p.is_file() and p.suffix.lower() in (IMAGE_EXTS | VIDEO_EXTS) for p in own_media.iterdir()):
        ep_media_dirs.append(own_media)
    if brief.companion_of:
        parent_media = episode_dir.parent / brief.companion_of / "work" / "media"
        if parent_media.exists() and any(p.is_file() and p.suffix.lower() in (IMAGE_EXTS | VIDEO_EXTS) for p in parent_media.iterdir()):
            ep_media_dirs.append(parent_media)
    active_media_dir = ep_media_dirs[0] if ep_media_dirs else VAULT_MEDIA_DIR

    if os.getenv("VIDEOGEN_SKIP_CLIP", "").strip() == "1":
        logger.info("VIDEOGEN_SKIP_CLIP=1 set; using lexical relevance fallback with cached vectors.")
        model, preprocess, tokenizer, device = None, None, None, "cpu"
    else:
        try:
            model, preprocess, tokenizer, device = load_clip_model()
        except (OSError, MemoryError, RuntimeError) as exc:
            logger.warning(
                "OpenCLIP unavailable due to system memory/pagefile limit (%s); using lexical relevance fallback.",
                exc,
            )
            model, preprocess, tokenizer, device = None, None, None, "cpu"
    if ep_media_dirs:
        candidates, cache_stats = build_or_load_index(
            model,
            preprocess,
            device,
            force_reindex=False,
            media_dirs=ep_media_dirs,
        )
    else:
        candidates, cache_stats = build_or_load_index(
            model,
            preprocess,
            device,
            force_reindex=False,
        )
    logger.info(
        "Media index ready: %d cache hits, %d newly indexed (%d vectors).",
        cache_stats["cache_hits"],
        cache_stats["newly_indexed"],
        cache_stats["total_vectors"],
    )

    quarantine_dir = PROJECT_ROOT / "vault" / "quarantine"
    if quarantine_dir.exists():
        before_q = len(candidates)
        candidates = [c for c in candidates if not (quarantine_dir / c.filename).exists()]
        if len(candidates) < before_q:
            logger.info("Quarantine exclusion: skipped %d quarantined candidate(s).", before_q - len(candidates))

    # Strict episode asset isolation via approved_assets.json + fetch_manifest.json (Patch S10.5 / S12.2)
    approved_path = episode_dir / "work" / "approved_assets.json"
    if approved_path.exists():
        try:
            approved_set = set(json.loads(approved_path.read_text(encoding="utf-8")).get("assets", []))
            if approved_set:
                candidates = [c for c in candidates if c.filename in approved_set]
                logger.info("Approved-assets gate (%s): %d candidates retained.", brief.episode_id, len(candidates))
        except Exception:
            pass
    manifest_assets = load_episode_manifest_assets(episode_dir, brief)
    if manifest_assets is not None:
        before_files = {c.filename for c in candidates}
        candidates = [c for c in candidates if c.filename in manifest_assets]
        after_files = {c.filename for c in candidates}
        cross_ep_skips = len(before_files - after_files)
        if cross_ep_skips:
            logger.info(
                "Episode isolation (%s): excluded %d cross-episode assets not in fetch_manifest.json.",
                brief.episode_id,
                cross_ep_skips,
            )
        if not candidates:
            raise RuntimeError(
                f"No media assets from fetch_manifest.json found in {VAULT_MEDIA_DIR} for {brief.episode_id}."
            )

    # Filter candidates strictly by brief.sources_enabled (if non-empty)
    enabled_sources = {
        ("prelinger" if s.strip().lower() == "archive" else s.strip().lower())
        for s in (brief.sources_enabled or [])
        if s.strip()
    }
    if "pexels" in enabled_sources and not os.getenv("PEXELS_API_KEY", "").strip() and os.getenv("PIXABAY_API_KEY", "").strip():
        enabled_sources.add("pixabay")
    source_filter_skips = 0
    if enabled_sources:
        kept_candidates: list[CandidateItem] = []
        skipped_source_files: set[str] = set()
        for c in candidates:
            src_key = infer_asset_source(c.meta, c.filename)
            if src_key in enabled_sources:
                kept_candidates.append(c)
            else:
                skipped_source_files.add(c.filename)
        source_filter_skips = len(skipped_source_files)
        if source_filter_skips:
            logger.info(
                "Source filter (%s): skipped %d assets from disabled sources.",
                sorted(enabled_sources),
                source_filter_skips,
            )
        if not kept_candidates:
            raise RuntimeError(
                f"No media assets remain after filtering by sources_enabled={sorted(enabled_sources)}."
            )
        candidates = kept_candidates

    guardrail_mode = brief.visual_guardrail_mode
    guardrail_skips = 0
    guardrail_report_path = episode_dir / "work" / "guardrail_report.json"

    # Persistent Vision Blacklist filter from .meta.json (Patch S9.2)
    vision_kept: list[CandidateItem] = []
    vision_blocked_files: set[str] = set()
    for c in candidates:
        vflags = set(c.meta.vision_flags or [])
        if vflags & {"watermark_or_text", "poor_quality"}:
            vision_blocked_files.add(c.filename)
            continue
        if guardrail_mode == "objects_only" and (c.meta.vision_has_human or "human_detected" in vflags):
            vision_blocked_files.add(c.filename)
            continue
        vision_kept.append(c)
    if vision_blocked_files:
        guardrail_skips += len(vision_blocked_files)
        logger.info(
            "Persistent Vision Blacklist: skipped %d flagged assets (%s).",
            len(vision_blocked_files),
            sorted(vision_blocked_files)[:5],
        )
        if not vision_kept:
            raise RuntimeError("Persistent Vision Blacklist blocked all available media assets.")
        candidates = vision_kept

    if guardrail_mode != "off" and model is not None and tokenizer is not None:
        neg_prompts = get_negative_prompts_for_mode(guardrail_mode, brief.negative_visual_prompts)
        if neg_prompts:
            neg_tokens = tokenizer(neg_prompts).to(device)
            safe_tokens = tokenizer(SAFE_ANCHOR_PROMPTS).to(device)
            with torch.no_grad():
                neg_embs = model.encode_text(neg_tokens)
                neg_embs = (neg_embs / neg_embs.norm(dim=-1, keepdim=True)).cpu().numpy().astype(np.float32)
                safe_embs = model.encode_text(safe_tokens)
                safe_embs = (safe_embs / safe_embs.norm(dim=-1, keepdim=True)).cpu().numpy().astype(np.float32)
        else:
            neg_embs = np.zeros((0, 512), dtype=np.float32)
            safe_embs = np.zeros((0, 512), dtype=np.float32)

        grouped: dict[str, list[CandidateItem]] = {}
        for c in candidates:
            grouped.setdefault(c.filename, []).append(c)

        filtered_candidates: list[CandidateItem] = []
        blocked_details: list[dict] = []
        passed_list: list[str] = []

        for fname, items in grouped.items():
            decision = evaluate_asset(
                meta=items[0].meta,
                asset_embeddings=[it.embedding for it in items],
                neg_embs=neg_embs,
                neg_prompts=neg_prompts,
                safe_embs=safe_embs,
                mode=guardrail_mode,
                sensitivity=brief.guardrail_sensitivity,
                custom_prompts=brief.negative_visual_prompts,
            )
            if decision.is_blocked:
                guardrail_skips += 1
                blocked_details.append(
                    {"filename": fname, "media_type": items[0].media_type, **decision.to_dict()}
                )
            else:
                passed_list.append(fname)
                bad_kf = set(decision.blocked_keyframe_indices)
                for k_idx, it in enumerate(items):
                    if k_idx not in bad_kf:
                        filtered_candidates.append(it)

        guardrail_report = {
            "episode_id": brief.episode_id,
            "mode": guardrail_mode,
            "sensitivity": brief.guardrail_sensitivity,
            "total_evaluated": len(grouped),
            "passed_assets": len(passed_list),
            "blocked_assets": len(blocked_details),
            "blocked_details": blocked_details,
            "passed_list": passed_list,
        }
        guardrail_report_path.parent.mkdir(parents=True, exist_ok=True)
        guardrail_report_path.write_text(json.dumps(guardrail_report, indent=2), encoding="utf-8")
        logger.info(
            "Guardrail (%s/%s): %d passed, %d blocked.",
            guardrail_mode,
            brief.guardrail_sensitivity,
            len(passed_list),
            len(blocked_details),
        )
        if not filtered_candidates:
            raise RuntimeError("Visual guardrail blocked all available media assets.")
        candidates = filtered_candidates

    emb_matrix = np.vstack([c.embedding for c in candidates])  # (M, 512)
    text_queries = [f"{text} ({brief.era_context})" for _, _, text in beats_raw]
    if is_editorial_mode(brief, outline) and getattr(outline, "editorial_segments", None):
        from types import SimpleNamespace

        beat_stubs = [
            SimpleNamespace(narration_text=txt, start_sec=st, end_sec=en)
            for st, en, txt in beats_raw
        ]
        aligned_q_segs = align_beats_to_editorial_segments_monotonic(beat_stubs, outline.editorial_segments)
        text_queries = [
            f"{seg.visual_direction}. {txt}" if getattr(seg, "visual_direction", "") else f"{txt} ({brief.era_context})"
            for (_, _, txt), seg in zip(beats_raw, aligned_q_segs)
        ]
    if model is not None and tokenizer is not None:
        tokens = tokenizer(text_queries).to(device)
        with torch.no_grad():
            text_feats = model.encode_text(tokens)
            text_feats = text_feats / text_feats.norm(dim=-1, keepdim=True)
        sim_matrix = text_feats.cpu().numpy() @ emb_matrix.T  # (B, M)
    else:
        # Lexical token-overlap similarity fallback in [0.18, 0.34] when OpenCLIP cannot load
        sim_matrix = np.zeros((len(text_queries), len(candidates)), dtype=np.float32)
        cand_tokens = [
            set(re.findall(r"[a-z0-9]{3,}", f"{c.filename} {c.meta.title} {' '.join(c.meta.keywords or [])}".lower()))
            for c in candidates
        ]
        for qi, qtxt in enumerate(text_queries):
            q_toks = set(re.findall(r"[a-z0-9]{3,}", qtxt.lower()))
            for ci, c_toks in enumerate(cand_tokens):
                overlap = len(q_toks & c_toks)
                sim_matrix[qi, ci] = min(0.34, 0.19 + 0.025 * overlap)

    # Topic affinity bonus so episode-matched assets beat off-topic clips
    manifest_path = episode_dir / "work" / "fetch_manifest.json"
    ep_assets: set[str] = set()
    if manifest_path.exists():
        try:
            ep_assets = set(json.loads(manifest_path.read_text(encoding="utf-8")).get("assets", []))
        except Exception:
            ep_assets = set()

    base_topic_terms = extract_topic_terms(
        brief.topic,
        brief.title,
        brief.era_context,
        " ".join(brief.search_era_keywords),
    )
    chapter_keywords_map: dict[int, set[str]] = {}
    for ch in outline.chapters:
        chapter_keywords_map[ch.chapter_number] = extract_topic_terms(
            ch.title, " ".join(ch.visual_keywords)
        )

    affinity_bonus = np.zeros(len(candidates), dtype=np.float32)
    aspect_penalty = np.zeros(len(candidates), dtype=np.float32)
    landmark_penalty = np.zeros(len(candidates), dtype=np.float32)
    aspect_penalized_assets: set[str] = set()
    brief_ctx_str = f"{brief.title} {brief.topic} {brief.era_context} {' '.join(brief.search_era_keywords)}"
    for idx, c in enumerate(candidates):
        overlap_base = compute_topic_overlap_score(c.meta, c.filename, base_topic_terms)
        noisy = is_noisy_archive_asset(c.meta, c.filename)
        if (c.filename in ep_assets or brief.episode_id in (c.meta.source_episodes or [])) and (
            not noisy or overlap_base > 0
        ):
            affinity_bonus[idx] += 0.025
        if overlap_base > 0:
            affinity_bonus[idx] += 0.015
        landmark_penalty[idx] = compute_wrong_landmark_penalty(c.meta, c.filename, brief_ctx_str)
        ap = compute_aspect_penalty(
            c.meta,
            active_media_dir / c.filename,
            brief.canvas_format,
            brief.prevent_pillarbox,
            brief.max_aspect_distortion,
        )
        if ap < 0.0:
            aspect_penalty[idx] = ap
            aspect_penalized_assets.add(c.filename)

    ignore_eps = {brief.companion_of} if brief.companion_of else None
    used_photos: set[str] = set()
    photo_last_used: dict[str, tuple[int, str]] = {}
    used_videos: set[str] = set()
    video_last_used: dict[str, int] = {}
    used_videos_count: dict[str, int] = {}
    used_image_assets: set[str] = set()
    used_video_segments: dict[str, list[tuple[float, float]]] = {}
    unfilled_non_diagram_beats: list[int] = []
    asset_use_count: dict[str, int] = {}
    distinct_pool_size = len({c.filename for c in candidates})
    anti_repeat_skipped = 0
    low_sim_video_skips = 0
    topic_mismatch_video_skips = 0
    photo_topic_mismatch_skips = 0
    controlled_in_topic_repeats = 0
    rhythm_video_switches = 0
    consecutive_photos = 0
    seen_chapters: set[int] = set()
    visual_beats: list[VisualBeat] = []
    photo_motion_idx = 0
    prev_cam_motion = ""

    editorial_active = is_editorial_mode(brief, outline)
    effective_motion_diagrams = bool(brief.enable_motion_diagrams and not editorial_active)
    if editorial_active:
        logger.info("Editorial mode active (%s): Remotion generative diagrams hard-disabled.", brief.narrative_style)

    preselected_diag_map: dict[int, dict[str, Any]] = {}
    if effective_motion_diagrams:
        raw_beat_dicts = [
            {
                "beat_index": idx,
                "start_sec": st,
                "end_sec": en,
                "duration_sec": round(en - st, 3),
                "narration_text": txt,
            }
            for idx, (st, en, txt) in enumerate(beats_raw, start=1)
        ]
        for sel in select_diagram_beats(
            raw_beat_dicts,
            target_ratio=brief.motion_diagram_ratio,
            upload_target=brief.upload_target,
        ):
            preselected_diag_map[int(sel["beat_index"])] = sel

    for b_idx, (start_sec, end_sec, text) in enumerate(beats_raw, start=1):
        dur = round(end_sec - start_sec, 3)
        ch_num, ch_title, is_ch_start = beat_chapters[b_idx - 1]
        seen_chapters.add(ch_num)

        # Plain motion diagrams (non-annotated_media) don't need to consume unique photo/video stock
        pre_sel = preselected_diag_map.get(b_idx)
        if pre_sel is not None and pre_sel.get("template") != "annotated_media":
            placeholder = candidates[0]
            visual_beats.append(
                VisualBeat(
                    beat_index=b_idx,
                    start_sec=round(start_sec, 3),
                    end_sec=round(end_sec, 3),
                    duration_sec=dur,
                    narration_text=text,
                    chapter_number=ch_num,
                    chapter_title=ch_title,
                    is_chapter_start=is_ch_start,
                    asset_filename=placeholder.filename,
                    media_type="image",
                    asset_type="image",
                    similarity_score=0.0,
                    motion_effect="ken_burns_in",
                    camera_motion="ken_burns_in",
                    source_badge_text="",
                    archive_label="",
                )
            )
            continue

        beat_topic_terms = base_topic_terms | chapter_keywords_map.get(ch_num, set())
        raw_scores = sim_matrix[b_idx - 1]
        in_topic_flags = np.zeros(len(candidates), dtype=bool)
        topic_mismatch_penalty = np.zeros(len(candidates), dtype=np.float32)
        for idx, c in enumerate(candidates):
            overlap = compute_topic_overlap_score(c.meta, c.filename, beat_topic_terms)
            noisy = is_noisy_archive_asset(c.meta, c.filename)
            is_ep_asset = (c.filename in ep_assets) or (brief.episode_id in (c.meta.source_episodes or []))
            in_topic = (overlap > 0) if noisy else ((overlap > 0) or is_ep_asset)
            in_topic_flags[idx] = in_topic
            if not in_topic:
                topic_mismatch_penalty[idx] = -0.12

        adj_scores = raw_scores + affinity_bonus + aspect_penalty + landmark_penalty + topic_mismatch_penalty
        ranked_indices = np.argsort(-adj_scores)

        def _pick_candidate(
            prefer_video: bool,
            allow_recent: bool,
            allow_photo_reuse: bool,
            enforce_thresholds: bool = True,
            allow_off_topic: bool = False,
            in_topic_repeat_cooldown: int | None = None,
            allow_video_reuse: bool = False,
            video_repeat_cooldown: int | None = None,
            forbid_consecutive: bool = True,
            max_reuse: int | None = 3,
            allow_distinct_segments: bool = False,
        ) -> tuple[int, CandidateItem, bool, float | None] | None:
            nonlocal anti_repeat_skipped, low_sim_video_skips, topic_mismatch_video_skips, photo_topic_mismatch_skips
            for idx in ranked_indices:
                i_idx = int(idx)
                cand = candidates[i_idx]
                chosen_trim_start: float | None = None
                if forbid_consecutive and distinct_pool_size > 1 and visual_beats and visual_beats[-1].asset_filename == cand.filename:
                    continue
                if not brief.strict_unique_scenes and max_reuse is not None and asset_use_count.get(cand.filename, 0) >= max_reuse:
                    continue
                r_sim = float(raw_scores[i_idx])
                in_topic = bool(in_topic_flags[i_idx])
                is_controlled_repeat = False
                if prefer_video and cand.media_type != "video":
                    continue
                if cand.media_type == "video":
                    min_v = MIN_VIDEO_SIMILARITY_IN_TOPIC if in_topic else MIN_VIDEO_SIMILARITY_OFF_TOPIC
                    if enforce_thresholds and r_sim < min_v:
                        low_sim_video_skips += 1
                        continue
                    if not in_topic and (prefer_video or not allow_off_topic):
                        topic_mismatch_video_skips += 1
                        continue
                    vid_dur = float(cand.meta.duration_sec or 35.0)
                    if brief.strict_unique_scenes:
                        existing_segs = used_video_segments.get(cand.filename, [])
                        if existing_segs:
                            if not (allow_distinct_segments and brief.allow_distinct_video_segments and vid_dur >= 25.0):
                                anti_repeat_skipped += 1
                                continue
                            non_ov = find_non_overlapping_video_start(
                                vid_dur, dur, cand.keyframe_sec, existing_segs, min_gap=15.0
                            )
                            if non_ov is None:
                                anti_repeat_skipped += 1
                                continue
                            chosen_trim_start = non_ov
                        else:
                            chosen_trim_start = round(max(0.0, min(cand.keyframe_sec, max(0.0, vid_dur - dur - 0.5))), 2)
                    elif cand.filename in used_videos:
                        if video_repeat_cooldown is not None:
                            last_vb = video_last_used.get(cand.filename, -999)
                            if (b_idx - last_vb) < video_repeat_cooldown:
                                anti_repeat_skipped += 1
                                continue
                        elif not allow_video_reuse:
                            anti_repeat_skipped += 1
                            continue
                else:
                    min_p = MIN_PHOTO_SIMILARITY_IN_TOPIC if in_topic else MIN_PHOTO_SIMILARITY_OFF_TOPIC
                    if enforce_thresholds and not in_topic and r_sim < min_p:
                        photo_topic_mismatch_skips += 1
                        continue
                    if not in_topic and not allow_off_topic and enforce_thresholds:
                        photo_topic_mismatch_skips += 1
                        continue
                    if brief.strict_unique_scenes:
                        if cand.filename in used_image_assets:
                            continue
                    elif cand.filename in used_photos:
                        if in_topic_repeat_cooldown is not None and in_topic:
                            last_b, _ = photo_last_used.get(cand.filename, (-999, ""))
                            if (b_idx - last_b) < in_topic_repeat_cooldown:
                                continue
                            if enforce_thresholds and r_sim < MIN_PHOTO_SIMILARITY_IN_TOPIC:
                                continue
                            is_controlled_repeat = True
                        elif not allow_photo_reuse:
                            continue
                if not allow_recent and usage_history.is_recently_used(
                    cand.filename, brief.episode_id, window=5, ignore_episodes=ignore_eps
                ):
                    anti_repeat_skipped += 1
                    continue
                if cand.media_type == "video" and visual_beats and visual_beats[-1].asset_filename == cand.filename:
                    continue
                return i_idx, cand, is_controlled_repeat, chosen_trim_start
            return None

        is_hero_beat = bool(hero_meta_by_beat.get(b_idx, {}).get("is_hero_moment"))
        hero_phrase = str(hero_meta_by_beat.get(b_idx, {}).get("anchor_phrase", ""))
        picked = None
        if b_idx == 1:
            # Hook Lock: Beat #1 (00:00) prefers moving video clip when available
            picked = _pick_candidate(
                prefer_video=True,
                allow_recent=False,
                allow_photo_reuse=False,
                enforce_thresholds=True,
                allow_off_topic=False,
                allow_video_reuse=False,
                video_repeat_cooldown=None,
                allow_distinct_segments=False,
            )
            if picked is not None and picked[1].media_type != "video":
                picked = None
        if picked is None and brief.canvas_format == "portrait" and b_idx > 1:
            current_vid_ratio = sum(used_videos_count.values()) / max(1, b_idx - 1)
            if current_vid_ratio < 0.30 or consecutive_photos >= 2:
                picked = _pick_candidate(
                    prefer_video=True,
                    allow_recent=False,
                    allow_photo_reuse=False,
                    enforce_thresholds=True,
                    allow_off_topic=False,
                    allow_video_reuse=False,
                    video_repeat_cooldown=None,
                    allow_distinct_segments=False,
                )
                if picked is None and current_vid_ratio < 0.30:
                    picked = _pick_candidate(
                        prefer_video=True,
                        allow_recent=True,
                        allow_photo_reuse=False,
                        enforce_thresholds=True,
                        allow_off_topic=False,
                        allow_video_reuse=False,
                        video_repeat_cooldown=None,
                        allow_distinct_segments=True,
                    )
                if picked is not None and picked[1].media_type == "video":
                    rhythm_video_switches += 1
        elif not is_hero_beat and b_idx > 1:
            # Dynamic Video-First Balance (55% moving visual target when pool has unused videos)
            current_vid_ratio = sum(used_videos_count.values()) / max(1, b_idx - 1)
            if current_vid_ratio < 0.55:
                picked = _pick_candidate(
                    prefer_video=True,
                    allow_recent=False,
                    allow_photo_reuse=False,
                    enforce_thresholds=True,
                    allow_off_topic=False,
                    allow_video_reuse=False,
                    video_repeat_cooldown=None,
                    allow_distinct_segments=False,
                )
                if picked is not None and picked[1].media_type != "video":
                    picked = None

        if picked is None and consecutive_photos >= 3:
            picked = _pick_candidate(
                prefer_video=True,
                allow_recent=False,
                allow_photo_reuse=False,
                enforce_thresholds=True,
                allow_off_topic=False,
                allow_video_reuse=False,
                video_repeat_cooldown=None,
                allow_distinct_segments=False,
            )
            if picked is not None:
                rhythm_video_switches += 1

        if picked is None:
            picked = _pick_candidate(
                prefer_video=False,
                allow_recent=False,
                allow_photo_reuse=False,
                enforce_thresholds=True,
                allow_off_topic=False,
                allow_video_reuse=False,
                video_repeat_cooldown=None,
                allow_distinct_segments=False,
            )
        if picked is None:
            picked = _pick_candidate(
                prefer_video=False,
                allow_recent=True,
                allow_photo_reuse=False,
                enforce_thresholds=True,
                allow_off_topic=False,
                allow_video_reuse=False,
                video_repeat_cooldown=None,
                allow_distinct_segments=False,
            )
        if picked is None and not brief.strict_unique_scenes:
            picked = _pick_candidate(
                prefer_video=False,
                allow_recent=True,
                allow_photo_reuse=False,
                enforce_thresholds=True,
                allow_off_topic=False,
                in_topic_repeat_cooldown=IN_TOPIC_REPEAT_COOLDOWN_BEATS,
                allow_video_reuse=False,
                video_repeat_cooldown=IN_TOPIC_REPEAT_COOLDOWN_BEATS,
            )
        if picked is None:
            picked = _pick_candidate(
                prefer_video=False,
                allow_recent=True,
                allow_photo_reuse=False,
                enforce_thresholds=True,
                allow_off_topic=True,
                allow_distinct_segments=True,
            )
        if picked is None:
            picked = _pick_candidate(
                prefer_video=False,
                allow_recent=True,
                allow_photo_reuse=False,
                enforce_thresholds=False,
                allow_off_topic=True,
                allow_distinct_segments=True,
            )
        if picked is None and not brief.strict_unique_scenes:
            picked = _pick_candidate(
                prefer_video=False,
                allow_recent=True,
                allow_photo_reuse=True,
                enforce_thresholds=False,
                allow_off_topic=True,
                in_topic_repeat_cooldown=1,
                allow_video_reuse=True,
                video_repeat_cooldown=1,
                forbid_consecutive=True,
                max_reuse=None,
            )
        if picked is None:
            unfilled_non_diagram_beats.append(b_idx)
            logger.warning(
                "Beat %03d exhausted all unique scene candidates (strict_unique_scenes=%s).",
                b_idx,
                brief.strict_unique_scenes,
            )
            # Last-resort non-consecutive placeholder (will be promoted to motion_diagram if enabled)
            for idx in ranked_indices:
                c_fb = candidates[int(idx)]
                if distinct_pool_size > 1 and visual_beats and visual_beats[-1].asset_filename == c_fb.filename:
                    continue
                picked = (int(idx), c_fb, True, 0.0 if c_fb.media_type == "video" else None)
                break
            if picked is None:
                picked = (int(ranked_indices[0]), candidates[int(ranked_indices[0])], True, 0.0 if candidates[int(ranked_indices[0])].media_type == "video" else None)

        assert picked is not None, "No candidate media available."
        cand_idx, cand, is_controlled_repeat, chosen_trim_start = picked
        asset_use_count[cand.filename] = asset_use_count.get(cand.filename, 0) + 1
        if is_controlled_repeat:
            controlled_in_topic_repeats += 1
        sim_score = float(raw_scores[cand_idx])

        if cand.media_type == "image":
            prev_asset_motion = photo_last_used.get(cand.filename, (0, ""))[1]
            used_photos.add(cand.filename)
            used_image_assets.add(cand.filename)
            consecutive_photos += 1
            meta_hay = f"{cand.meta.title} {' '.join(cand.meta.keywords)}".lower()
            if any(sk in meta_hay for sk in STATIC_KEYWORDS):
                cam_motion = "static_hold"
                motion = "ken_burns_in"
            else:
                # Rotate camera_motion organically without repeating on consecutive beats or prior repeat
                for _ in range(len(CAMERA_MOTIONS)):
                    cam_motion = CAMERA_MOTIONS[photo_motion_idx % len(CAMERA_MOTIONS)]
                    if cam_motion != prev_cam_motion and cam_motion != prev_asset_motion:
                        break
                    photo_motion_idx += 1
                motion = MOTION_EFFECTS[photo_motion_idx % len(MOTION_EFFECTS)]
                photo_motion_idx += 1
            photo_last_used[cand.filename] = (b_idx, cam_motion)
            prev_cam_motion = cam_motion
            clip_start = None
            trim_end_val = None
        else:
            used_videos.add(cand.filename)
            video_last_used[cand.filename] = b_idx
            used_videos_count[cand.filename] = used_videos_count.get(cand.filename, 0) + 1
            consecutive_photos = 0
            motion = "static_clip"
            cam_motion = "static_clip"
            prev_cam_motion = cam_motion
            vid_dur = cand.meta.duration_sec or 35.0
            clip_start = (
                chosen_trim_start
                if chosen_trim_start is not None
                else round(max(0.0, min(cand.keyframe_sec, max(0.0, vid_dur - dur - 0.5))), 2)
            )
            trim_end_val = round(clip_start + dur, 3)
            used_video_segments.setdefault(cand.filename, []).append((clip_start, trim_end_val))

        badge_text = f"{cand.meta.source_name} · {cand.meta.license}"
        backups: list[str] = []
        for b_cand_idx in ranked_indices:
            bi = int(b_cand_idx)
            bc = candidates[bi]
            if bc.filename == cand.filename or bc.filename in backups:
                continue
            if not bool(in_topic_flags[bi]):
                continue
            if usage_history.is_recently_used(
                bc.filename, brief.episode_id, window=5, ignore_episodes=ignore_eps
            ):
                continue
            backups.append(bc.filename)
            if len(backups) >= 10:
                break

        visual_beats.append(
            VisualBeat(
                beat_index=b_idx,
                start_sec=start_sec,
                end_sec=end_sec,
                duration_sec=dur,
                narration_text=text,
                chapter_number=ch_num,
                chapter_title=ch_title,
                is_chapter_start=is_ch_start,
                asset_filename=cand.filename,
                media_type=cand.media_type,  # type: ignore[arg-type]
                similarity_score=round(sim_score, 4),
                clip_start_sec=clip_start,
                video_start_sec=clip_start,
                trim_start=clip_start,
                trim_end=trim_end_val,
                motion_effect=motion,
                camera_motion=cam_motion,
                source_badge_text=badge_text,
                archive_label=badge_text,
                candidate_backups=backups,
                is_hero_moment=is_hero_beat,
                anchor_phrase=hero_phrase,
            )
        )

    if brief.enable_stat_callouts:
        callouts_map = extract_stat_callouts(
            visual_beats, chapter_transition_style=brief.chapter_transition_style
        )
        for vb in visual_beats:
            if vb.beat_index in callouts_map:
                vb.stat_callout = callouts_map[vb.beat_index]

    plan = VisualPlan(
        episode_id=brief.episode_id,
        total_duration_sec=round(total_duration, 3),
        beats=visual_beats,
    )

    vqc_checked = 0
    vqc_flagged = 0
    vqc_swapped = 0
    rejected_assets: set[str] = set()
    if brief.enable_vision_qc:
        vqc_res = run_vision_qc_and_autoswap(plan, brief, active_media_dir, episode_dir)
        vqc_checked = int(vqc_res.get("checked", 0))
        vqc_flagged = int(vqc_res.get("flagged", 0))
        vqc_swapped = int(vqc_res.get("auto_swapped", 0))
        rejected_assets.update(vqc_res.get("rejected_assets") or vqc_res.get("session_blacklisted") or [])
        if rejected_assets:
            candidates = [c for c in candidates if c.filename not in rejected_assets]
            extra_swapped = apply_rejected_assets_sweep(
                plan,
                rejected_assets,
                candidates,
                strict_unique=bool(getattr(brief, "strict_unique_scenes", True)),
            )
            if extra_swapped:
                logger.info("Global rejected_assets sweep swapped %d beat(s).", extra_swapped)

    diagram_count = 0
    if effective_motion_diagrams:
        topic_ctx = f"{brief.title} — {brief.topic} ({brief.era_context})"
        selected_diags = list(preselected_diag_map.values())
        if not selected_diags:
            beat_dicts = [b.model_dump() for b in plan.beats]
            selected_diags = select_diagram_beats(
                beat_dicts,
                target_ratio=brief.motion_diagram_ratio,
                upload_target=brief.upload_target,
            )
        beat_by_idx = {b.beat_index: b for b in plan.beats}
        used_annotated_media: set[str] = {
            b.asset_filename
            for b in plan.beats
            if b.beat_index not in preselected_diag_map and b.media_type != "motion_diagram"
        }
        used_curve_titles: set[str] = set()
        for sel in selected_diags:
            b = beat_by_idx.get(sel["beat_index"])
            if b is None:
                continue
            beat_payload = b.model_dump()
            if sel["template"] == "annotated_media":
                media_candidate = active_media_dir / b.asset_filename
                if not media_candidate.exists():
                    media_candidate = VAULT_MEDIA_DIR / b.asset_filename
                needs_swap = (
                    b.media_type != "image"
                    or not media_candidate.exists()
                    or media_candidate.name in used_annotated_media
                )
                if needs_swap:
                    found_unused = False
                    backup_pool = list(b.candidate_backups or []) + [
                        c.filename for c in candidates if c.media_type == "image"
                    ]
                    for backup_name in backup_pool:
                        cand_p = active_media_dir / backup_name
                        if not cand_p.exists():
                            cand_p = VAULT_MEDIA_DIR / backup_name
                        if (
                            backup_name not in used_annotated_media
                            and cand_p.exists()
                            and cand_p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
                        ):
                            media_candidate = cand_p
                            b.asset_filename = backup_name
                            meta_p = cand_p.with_suffix(".meta.json")
                            if meta_p.exists():
                                try:
                                    m_raw = json.loads(meta_p.read_text(encoding="utf-8"))
                                    lbl = f"{m_raw.get('source_name', 'Archive')} · {m_raw.get('license', 'Public Domain')}"
                                    b.source_badge_text = lbl
                                    b.archive_label = lbl
                                except Exception:
                                    pass
                            found_unused = True
                            break
                    if not found_unused:
                        logger.info(
                            "Beat %03d: no unused image left for annotated_media; switching to layered_svg.",
                            b.beat_index,
                        )
                        sel["template"] = "layered_svg"
                if sel["template"] == "annotated_media" and media_candidate.exists():
                    used_annotated_media.add(media_candidate.name)
                    beat_payload["media_src"] = str(media_candidate.resolve())
            spec = generate_diagram_spec(
                beat=beat_payload,
                template=sel["template"],
                topic_context=topic_ctx,
                canvas_format=brief.canvas_format,
                qc_feedback=(
                    f"Must NOT duplicate these already-used curve titles: {sorted(used_curve_titles)}"
                    if sel["template"] == "physics_curve" and used_curve_titles
                    else ""
                ),
            )
            if spec is None:
                logger.info("Diagram spec %s for Beat %03d hit transient limit; waiting 12s and retrying...", sel["template"], sel["beat_index"])
                time.sleep(12.0)
                spec = generate_diagram_spec(
                    beat=beat_payload,
                    template=sel["template"],
                    topic_context=topic_ctx,
                    canvas_format=brief.canvas_format,
                    qc_feedback=(
                        f"Must NOT duplicate these already-used curve titles: {sorted(used_curve_titles)}"
                        if sel["template"] == "physics_curve" and used_curve_titles
                        else ""
                    ),
                )
            if spec is not None:
                if sel["template"] == "annotated_media" and media_candidate.exists():
                    spec = ground_annotated_media_with_vision(
                        spec=spec,
                        media_path=media_candidate,
                        beat_text=b.narration_text,
                        topic_context=topic_ctx,
                        canvas_format=brief.canvas_format,
                    )
                if sel["template"] == "physics_curve":
                    c_title = str((spec.get("data") or {}).get("title", "")).strip().upper()
                    if c_title:
                        used_curve_titles.add(c_title)
                if sel.get("sequence_group_id"):
                    spec["sequence_group_id"] = sel["sequence_group_id"]
                    spec["highlight_step"] = sel.get("highlight_step", 1)
                orig_asset = b.asset_filename
                b.fallback_asset = orig_asset
                if orig_asset and orig_asset not in b.candidate_backups:
                    b.candidate_backups = [orig_asset, *b.candidate_backups][:10]
                b.asset_type = "motion_diagram"
                b.media_type = "motion_diagram"
                b.diagram_spec = spec
                diagram_count += 1
        logger.info("Motion Diagram Planner: generated %d/%d diagram beats.", diagram_count, len(selected_diags))

    # Portrait Video-First Mix Guarantee (Patch S10.8): ensure >= 25-30% of non-diagram beats use video if available
    if brief.canvas_format == "portrait":
        non_diag_beats = [
            b for b in plan.beats
            if b.asset_type != "motion_diagram" and b.media_type != "motion_diagram"
        ]
        if non_diag_beats:
            cur_vids = sum(1 for b in non_diag_beats if b.media_type == "video")
            target_vids = max(1, round(len(non_diag_beats) * 0.28))
            if cur_vids < target_vids:
                used_non_diag_files = {b.asset_filename for b in non_diag_beats}
                unused_videos: list[CandidateItem] = []
                seen_vid_fn: set[str] = set()
                for c in candidates:
                    if c.media_type == "video" and c.filename not in used_non_diag_files and c.filename not in seen_vid_fn:
                        if c.meta.source_name in {"wikimedia_video", "pexels", "pixabay"} or c.filename.startswith(("wikivid_", "pexels_", "pixabay_")):
                            unused_videos.append(c)
                            seen_vid_fn.add(c.filename)
                # Prefer middle image beats (not beat #1) to convert to video
                img_candidates_beats = [b for b in non_diag_beats if b.beat_index > 1 and b.media_type == "image"]
                img_candidates_beats.sort(key=lambda b: b.beat_index)
                for b_target, v_cand in zip(img_candidates_beats, unused_videos):
                    if cur_vids >= target_vids:
                        break
                    b_target.asset_filename = v_cand.filename
                    b_target.media_type = "video"
                    b_target.asset_type = "video"
                    b_target.clip_start_sec = v_cand.keyframe_sec
                    b_target.source_badge_text = f"{v_cand.meta.source_name} · {v_cand.meta.license}"
                    b_target.archive_label = b_target.source_badge_text
                    cur_vids += 1
                    logger.info(
                        "Portrait Video-First Mix: assigned video %s to Beat %03d (%d/%d non-diagram videos).",
                        v_cand.filename,
                        b_target.beat_index,
                        cur_vids,
                        len(non_diag_beats),
                    )

    # Final Strict Zero-Repeat Enforcement Pass (Patch S10.6b)
    if brief.strict_unique_scenes:
        seen_non_diag: set[str] = set()
        # Build deduplicated candidate lookup ordered by clean unique availability
        cand_by_fn: dict[str, CandidateItem] = {}
        for c in candidates:
            if c.filename not in cand_by_fn:
                cand_by_fn[c.filename] = c
        topic_ctx_fb = f"{brief.title} — {brief.topic} ({brief.era_context})"
        # First pass: ensure annotated_media beats hold unique mediaSrc assets
        for b in plan.beats:
            if b.asset_type == "motion_diagram" and isinstance(b.diagram_spec, dict) and b.diagram_spec.get("template") == "annotated_media":
                msrc = Path(str((b.diagram_spec.get("data") or {}).get("mediaSrc", ""))).name
                if msrc and msrc not in seen_non_diag:
                    seen_non_diag.add(msrc)
                elif msrc:
                    # Try unused clean image for annotated_media, else convert to layered_svg
                    alt_fn = next(
                        (
                            fn for fn, c_obj in cand_by_fn.items()
                            if fn not in seen_non_diag and c_obj.media_type == "image"
                        ),
                        None,
                    )
                    if alt_fn is not None:
                        seen_non_diag.add(alt_fn)
                        b.asset_filename = alt_fn
                        b.fallback_asset = alt_fn
                        b.diagram_spec["data"]["mediaSrc"] = alt_fn
                    else:
                        new_spec = generate_diagram_spec(
                            beat=b.model_dump(),
                            template="layered_svg",
                            topic_context=topic_ctx_fb,
                            canvas_format=brief.canvas_format,
                        )
                        if new_spec is not None:
                            b.diagram_spec = new_spec
        promote_pool = ["metric_counter", "layered_svg", "split_compare", "timeline_step", "process_flow"]
        promote_idx = 0
        for b_pos, b in enumerate(plan.beats):
            if b.asset_type == "motion_diagram":
                continue
            fn = b.asset_filename
            if fn and fn not in seen_non_diag:
                seen_non_diag.add(fn)
                continue
            # Duplicate or empty non-diagram asset detected: try unused clean candidate first
            swapped_fn = None
            for bfn in list(b.candidate_backups or []) + list(cand_by_fn.keys()):
                if bfn in seen_non_diag or bfn not in cand_by_fn:
                    continue
                c_obj = cand_by_fn[bfn]
                flags = set(c_obj.meta.vision_flags or [])
                if flags & {"watermark_or_text", "poor_quality"}:
                    continue
                if guardrail_mode == "objects_only" and (c_obj.meta.vision_has_human or "human_detected" in flags):
                    continue
                swapped_fn = bfn
                break
            if swapped_fn is not None:
                c_obj = cand_by_fn[swapped_fn]
                b.asset_filename = swapped_fn
                b.media_type = c_obj.media_type  # type: ignore[arg-type]
                b.source_badge_text = f"{c_obj.meta.source_name} · {c_obj.meta.license}"
                b.archive_label = b.source_badge_text
                if c_obj.media_type == "video":
                    vid_dur = c_obj.meta.duration_sec or 35.0
                    cs = round(max(0.0, min(c_obj.keyframe_sec, max(0.0, vid_dur - b.duration_sec - 0.5))), 2)
                    b.clip_start_sec = cs
                    b.video_start_sec = cs
                    b.trim_start = cs
                    b.trim_end = round(cs + b.duration_sec, 3)
                    b.motion_effect = "static_clip"
                    b.camera_motion = "static_clip"
                else:
                    b.clip_start_sec = None
                    b.video_start_sec = None
                    b.trim_start = None
                    b.trim_end = None
                    b.motion_effect = "ken_burns_in"
                    b.camera_motion = "zoom_in"
                seen_non_diag.add(swapped_fn)
                logger.info("Zero-Repeat Swap: Beat #%03d -> %s", b.beat_index, swapped_fn)
            elif effective_motion_diagrams:
                prev_tpl = (
                    (plan.beats[b_pos - 1].diagram_spec or {}).get("template", "")
                    if b_pos > 0 and plan.beats[b_pos - 1].asset_type == "motion_diagram"
                    else ""
                )
                next_tpl = (
                    (plan.beats[b_pos + 1].diagram_spec or {}).get("template", "")
                    if b_pos + 1 < len(plan.beats) and plan.beats[b_pos + 1].asset_type == "motion_diagram"
                    else ""
                )
                chosen_tpl = promote_pool[promote_idx % len(promote_pool)]
                while chosen_tpl in (prev_tpl, next_tpl):
                    promote_idx += 1
                    chosen_tpl = promote_pool[promote_idx % len(promote_pool)]
                promote_idx += 1
                spec = generate_diagram_spec(
                    beat=b.model_dump(),
                    template=chosen_tpl,
                    topic_context=topic_ctx_fb,
                    canvas_format=brief.canvas_format,
                )
                if spec is not None:
                    b.fallback_asset = b.asset_filename
                    b.asset_type = "motion_diagram"
                    b.media_type = "motion_diagram"
                    b.diagram_spec = spec
                    diagram_count += 1
                    logger.info("Zero-Repeat Promote: Beat #%03d -> motion_diagram (%s)", b.beat_index, chosen_tpl)

    # If Zero-Repeat Promote pushed total diagram ratio above target + 0.08,
    # convert excess annotated_media beats back to plain image beats (same unique asset, -1 diagram count).
    if effective_motion_diagrams and plan.beats:
        max_allowed_diag = int((brief.motion_diagram_ratio + 0.075) * len(plan.beats))
        if diagram_count > max_allowed_diag:
            for b in reversed(plan.beats):
                if diagram_count <= max_allowed_diag:
                    break
                if (
                    b.asset_type == "motion_diagram"
                    and isinstance(b.diagram_spec, dict)
                    and b.diagram_spec.get("template") == "annotated_media"
                ):
                    msrc = Path(str((b.diagram_spec.get("data") or {}).get("mediaSrc", ""))).name or b.asset_filename
                    if msrc and msrc != "motion_diagram":
                        b.asset_filename = msrc
                        b.asset_type = "image"
                        b.media_type = "image"
                        b.diagram_spec = None
                        b.motion_effect = "ken_burns_in"
                        b.camera_motion = "zoom_in"
                        diagram_count -= 1
                        logger.info("Ratio Rebalance: Beat #%03d annotated_media -> image (%s)", b.beat_index, msrc)

    # Anti-Static Guardrail: no plain image beat > 6.5s (landscape) or > 4.0s (portrait)
    max_img_dur = 4.0 if is_portrait_mode else 6.5
    used_all_media = {b.asset_filename for b in plan.beats if b.asset_filename and b.asset_type != "motion_diagram"}
    used_all_media.update(
        Path(str((b.diagram_spec or {}).get("data", {}).get("mediaSrc", ""))).name
        for b in plan.beats
        if isinstance(b.diagram_spec, dict) and b.diagram_spec.get("template") == "annotated_media"
    )
    split_beats: list[VisualBeat] = []
    for b in plan.beats:
        if b.media_type == "image" and b.duration_sec > max_img_dur:
            unused_img = next(
                (
                    c
                    for c in candidates
                    if c.media_type == "image"
                    and c.filename not in used_all_media
                ),
                None,
            )
            if unused_img is not None:
                mid_sec = round(b.start_sec + b.duration_sec / 2.0, 3)
                words = b.narration_text.split()
                half_w = max(1, len(words) // 2)
                t1 = " ".join(words[:half_w]).strip() or b.narration_text
                t2 = " ".join(words[half_w:]).strip() or b.narration_text
                b1 = b.model_copy(
                    update={
                        "end_sec": mid_sec,
                        "duration_sec": round(mid_sec - b.start_sec, 3),
                        "narration_text": t1,
                    }
                )
                lbl2 = f"{unused_img.meta.source_name} · {unused_img.meta.license}"
                b2 = b.model_copy(
                    update={
                        "start_sec": mid_sec,
                        "duration_sec": round(b.end_sec - mid_sec, 3),
                        "narration_text": t2,
                        "is_chapter_start": False,
                        "asset_filename": unused_img.filename,
                        "source_badge_text": lbl2,
                        "archive_label": lbl2,
                        "motion_effect": "ken_burns_out" if b.motion_effect == "ken_burns_in" else "ken_burns_in",
                        "stat_callout": None,
                    }
                )
                used_all_media.add(unused_img.filename)
                split_beats.extend([b1, b2])
                logger.info(
                    "Anti-Static Split: Beat %03d (%.2fs > %.1fs) split with %s",
                    b.beat_index,
                    b.duration_sec,
                    max_img_dur,
                    unused_img.filename,
                )
                continue
        split_beats.append(b)
    if len(split_beats) != len(plan.beats):
        for idx_re, sb in enumerate(split_beats, start=1):
            sb.beat_index = idx_re
        plan.beats = split_beats

    from collections import Counter

    if editorial_active and outline.editorial_segments:
        segs = outline.editorial_segments
        aligned_segs = align_beats_to_editorial_segments_monotonic(plan.beats, segs)
        missing_visuals: list[dict[str, Any]] = []
        prev_cutaway_motion: Optional[str] = None
        used_cutaway_files: set[str] = set()
        seen_hud_card_segments: set[str] = set()
        seen_hud_card_texts: set[str] = set()
        prev_ed_vtype = ""
        for b_pos, b in enumerate(plan.beats):
            best_seg = aligned_segs[b_pos]

            b.segment_id = best_seg.segment_id
            b.beat_role = best_seg.beat_role
            b.visual_type = best_seg.visual_type
            b.visual_direction = best_seg.visual_direction
            b.hud_text = clamp_hud_text(best_seg.hud_text, 4) if best_seg.hud_text else None
            b.sfx_cue = best_seg.sfx_cue
            if b.hud_text:
                b.stat_callout = None

            if best_seg.visual_type == "hero_clip":
                found, expected = resolve_editorial_slot_asset(episode_dir, best_seg.segment_id, "hero_clip")
                if found is not None:
                    b.editorial_asset_path = str(found.resolve())
                    b.asset_filename = found.name
                    b.media_type = "video"
                    b.asset_type = "video"
                else:
                    missing_visuals.append(
                        {
                            "segment_id": best_seg.segment_id,
                            "visual_type": "hero_clip",
                            "narration": b.narration_text,
                            "visual_direction": best_seg.visual_direction,
                            "target_duration_sec": b.duration_sec,
                            "expected_path": expected,
                        }
                    )
                    if not b.asset_filename:
                        b.asset_filename = f"EDITORIAL_PLACEHOLDER:{best_seg.segment_id}"
            elif best_seg.visual_type == "cutaway_pan":
                found, expected = resolve_editorial_slot_asset(episode_dir, best_seg.segment_id, "cutaway_pan")
                b.camera_motion = choose_cutaway_motion(best_seg.visual_direction, prev_motion=prev_cutaway_motion)
                prev_cutaway_motion = b.camera_motion
                if found is not None:
                    resolved_cut = str(found.resolve())
                    if brief.strict_unique_scenes and resolved_cut in used_cutaway_files:
                        # Enforce 1-asset = 1-place: convert duplicate cutaway_pan to stock_broll for unique swap
                        b.visual_type = "stock_broll"
                        b.editorial_asset_path = None
                    else:
                        used_cutaway_files.add(resolved_cut)
                        b.editorial_asset_path = resolved_cut
                        b.asset_filename = found.name
                        b.media_type = "image"
                        b.asset_type = "image"
                else:
                    missing_visuals.append(
                        {
                            "segment_id": best_seg.segment_id,
                            "visual_type": "cutaway_pan",
                            "narration": b.narration_text,
                            "visual_direction": best_seg.visual_direction,
                            "target_duration_sec": b.duration_sec,
                            "expected_path": expected,
                        }
                    )
            elif best_seg.visual_type == "archival_footage":
                b.camera_motion = "zoom_in"
                b.motion_effect = "ken_burns_in"
            elif best_seg.visual_type == "minimal_hud_stat":
                valid_hud = clamp_hud_text(best_seg.hud_text, 4) if best_seg.hud_text else ""
                if not valid_hud:
                    ch_obj = next((c for c in outline.chapters if c.chapter_number == b.chapter_number), None)
                    if ch_obj and getattr(ch_obj, "title", None):
                        valid_hud = clamp_hud_text(ch_obj.title, 4)
                is_dup_hud = bool(
                    brief.strict_unique_scenes
                    and (
                        prev_ed_vtype == "minimal_hud_stat"
                        or best_seg.segment_id in seen_hud_card_segments
                        or (valid_hud and valid_hud in seen_hud_card_texts)
                    )
                )
                if is_dup_hud or not valid_hud:
                    b.visual_type = "stock_broll"
                    b.hud_text = None
                else:
                    seen_hud_card_segments.add(best_seg.segment_id)
                    seen_hud_card_texts.add(valid_hud)
                    b.hud_text = valid_hud
                    b.stat_callout = None
            prev_ed_vtype = b.visual_type or ""

        write_manual_assets_manifest(episode_dir, missing_visuals=missing_visuals)
        logger.info(
            "Editorial Visual Router applied to %d beats (%d missing manual slots logged).",
            len(plan.beats),
            len(missing_visuals),
        )

        if brief.strict_unique_scenes:
            used_ed_counts: Counter[str] = Counter()
            unique_cands: list[CandidateItem] = []
            seen_cand_fn: set[str] = set()
            for c in candidates:
                if c.filename not in seen_cand_fn:
                    seen_cand_fn.add(c.filename)
                    unique_cands.append(c)
            for b in plan.beats:
                if (
                    b.asset_type == "motion_diagram"
                    or not b.asset_filename
                    or b.asset_filename.startswith("EDITORIAL_PLACEHOLDER:")
                    or b.visual_type in ("cutaway_pan", "minimal_hud_stat")
                ):
                    continue
                if used_ed_counts[b.asset_filename] == 0:
                    used_ed_counts[b.asset_filename] += 1
                    continue
                alt = next((c for c in unique_cands if used_ed_counts[c.filename] == 0), None)
                if alt is None:
                    alt = next((c for c in unique_cands if used_ed_counts[c.filename] < 2), None)
                if alt is not None:
                    b.asset_filename = alt.filename
                    b.media_type = alt.media_type  # type: ignore[arg-type]
                    b.asset_type = alt.media_type  # type: ignore[arg-type]
                    b.source_badge_text = f"{alt.meta.source_name} · {alt.meta.license}"
                    b.archive_label = b.source_badge_text
                    if alt.media_type == "video":
                        vid_dur = alt.meta.duration_sec or 35.0
                        cs = round(max(0.0, min(alt.keyframe_sec, max(0.0, vid_dur - b.duration_sec - 0.5))), 2)
                        b.clip_start_sec = cs
                        b.video_start_sec = cs
                        b.trim_start = cs
                        b.trim_end = round(cs + b.duration_sec, 3)
                        b.motion_effect = "static_clip"
                        b.camera_motion = "static_clip"
                    else:
                        b.clip_start_sec = None
                        b.video_start_sec = None
                        b.trim_start = None
                        b.trim_end = None
                        b.motion_effect = "ken_burns_in"
                        b.camera_motion = "zoom_in"
                    used_ed_counts[alt.filename] += 1
                    logger.info("Editorial Zero-Repeat Swap: Beat #%03d -> %s", b.beat_index, alt.filename)

        # Post-editorial Anti-Static Split on plain stock_broll / archival_footage images > max_img_dur
        used_ed_all = {
            b.asset_filename
            for b in plan.beats
            if b.asset_filename
            and not b.asset_filename.startswith("EDITORIAL_PLACEHOLDER:")
            and b.visual_type not in ("cutaway_pan", "minimal_hud_stat")
        }
        ed_split_beats: list[VisualBeat] = []
        for b in plan.beats:
            if (
                b.media_type == "image"
                and b.duration_sec > max_img_dur
                and b.visual_type not in ("cutaway_pan", "minimal_hud_stat", "hero_clip")
            ):
                unused_img = next(
                    (c for c in candidates if c.media_type == "image" and c.filename not in used_ed_all),
                    None,
                )
                if unused_img is not None:
                    mid_sec = round(b.start_sec + b.duration_sec / 2.0, 3)
                    words = b.narration_text.split()
                    half_w = max(1, len(words) // 2)
                    t1 = " ".join(words[:half_w]).strip() or b.narration_text
                    t2 = " ".join(words[half_w:]).strip() or b.narration_text
                    b1 = b.model_copy(
                        update={
                            "end_sec": mid_sec,
                            "duration_sec": round(mid_sec - b.start_sec, 3),
                            "narration_text": t1,
                        }
                    )
                    lbl2 = f"{unused_img.meta.source_name} · {unused_img.meta.license}"
                    b2 = b.model_copy(
                        update={
                            "start_sec": mid_sec,
                            "duration_sec": round(b.end_sec - mid_sec, 3),
                            "narration_text": t2,
                            "is_chapter_start": False,
                            "asset_filename": unused_img.filename,
                            "source_badge_text": lbl2,
                            "archive_label": lbl2,
                            "motion_effect": "ken_burns_out" if b.motion_effect == "ken_burns_in" else "ken_burns_in",
                            "stat_callout": None,
                        }
                    )
                    used_ed_all.add(unused_img.filename)
                    ed_split_beats.extend([b1, b2])
                    logger.info(
                        "Editorial Anti-Static Split: Beat %03d (%.2fs > %.1fs) split with %s",
                        b.beat_index,
                        b.duration_sec,
                        max_img_dur,
                        unused_img.filename,
                    )
                    continue
            ed_split_beats.append(b)
        if len(ed_split_beats) != len(plan.beats):
            for idx_re, sb in enumerate(ed_split_beats, start=1):
                sb.beat_index = idx_re
            plan.beats = ed_split_beats

    if brief.strict_unique_scenes:
        p_swapped = apply_perceptual_dedup_sweep(plan, active_media_dir, candidates)
        if p_swapped:
            logger.info("Perceptual dedup sweep swapped %d visually duplicate beat(s).", p_swapped)

    non_diag_counts = Counter(
        b.asset_filename
        for b in plan.beats
        if b.asset_type != "motion_diagram"
        and b.asset_filename
        and not b.asset_filename.startswith("EDITORIAL_PLACEHOLDER:")
        and b.visual_type not in ("cutaway_pan", "minimal_hud_stat")
    )
    duplicate_count = sum(cnt - 1 for cnt in non_diag_counts.values() if cnt > 1)
    logger.info("Duplicate Non-Diagram Assets: %d", duplicate_count)
    if brief.strict_unique_scenes and duplicate_count > 0:
        non_diag_total = sum(
            1
            for b in plan.beats
            if b.asset_type != "motion_diagram"
            and b.visual_type not in ("cutaway_pan", "minimal_hud_stat")
        )
        unique_avail = len({c.filename for c in candidates})
        if unique_avail >= non_diag_total:
            raise RuntimeError(
                f"strict_unique_scenes violated: duplicate_count={duplicate_count} despite {unique_avail} >= {non_diag_total} candidates"
            )

    # Post-Plan Topic Hygiene Verification (Patch S12.2)
    from src.visual_guardrail import check_topic_relevance

    hygiene_ctx = f"{brief.title} {brief.topic} {brief.era_context}"
    cand_meta_map = {c.filename: c.meta for c in candidates}
    for b in plan.beats:
        if (
            not b.asset_filename
            or b.asset_type == "motion_diagram"
            or b.editorial_asset_path
            or b.asset_filename.startswith("EDITORIAL_PLACEHOLDER:")
            or b.visual_type in ("cutaway_pan", "minimal_hud_stat")
        ):
            continue
        m_obj = cand_meta_map.get(b.asset_filename)
        hay = f"{b.asset_filename} {m_obj.title if m_obj else ''} {' '.join(m_obj.keywords or []) if m_obj else ''}"
        bad_rel = check_topic_relevance(hay, hygiene_ctx)
        if bad_rel:
            raise RuntimeError(
                f"Post-plan hygiene violation on Beat {b.beat_index} ({b.asset_filename}): {bad_rel}"
            )

    plan_path.write_text(plan.model_dump_json(indent=2), encoding="utf-8")

    # Recompute final beat & unique asset counts AFTER Vision QC auto-swaps (Patch S9.2)
    photo_count = sum(1 for b in plan.beats if b.media_type == "image")
    video_count = sum(1 for b in plan.beats if b.media_type == "video")
    final_unique_photos = {b.asset_filename for b in plan.beats if b.media_type == "image"}
    final_unique_videos = {b.asset_filename for b in plan.beats if b.media_type == "video"}
    avg_sim = sum(b.similarity_score for b in plan.beats) / len(plan.beats)
    elapsed = time.perf_counter() - t0

    pacing_lines = [
        f"PACING REPORT — {brief.episode_id}",
        "=" * 48,
        f"Total Duration       : {plan.total_duration_sec:.3f}s",
        f"Total Beats          : {len(plan.beats)}",
        f"Photo Beats          : {photo_count} ({photo_count / len(plan.beats) * 100:.1f}%)",
        f"Video Beats          : {video_count} ({video_count / len(plan.beats) * 100:.1f}%)",
        f"Avg Cosine Similarity: {avg_sim:.4f}",
        f"Unique Photos Used   : {len(final_unique_photos)} ({controlled_in_topic_repeats} controlled in-topic repeats)",
        f"Unique Videos Used   : {len(final_unique_videos)}",
        f"Duplicate Non-Diagram Assets: {duplicate_count}",
        f"Anti-Repeat Skips    : {anti_repeat_skipped}",
        f"Source-Filter Skips  : {source_filter_skips}",
        f"Low-Sim Video Skips  : {low_sim_video_skips}",
        f"Topic-Mismatch Skips : {topic_mismatch_video_skips}",
        f"Photo Topic-Mismatch Skips : {photo_topic_mismatch_skips}",
        f"Controlled In-Topic Repeats: {controlled_in_topic_repeats}",
        f"Aspect-Ratio Penalties: {len(aspect_penalized_assets)}",
        f"Rhythm Video Switches: {rhythm_video_switches}",
        f"Guardrail Mode       : {guardrail_mode} ({brief.guardrail_sensitivity})",
        f"Guardrail Skips      : {guardrail_skips}",
        f"Vision QC Checked    : {vqc_checked}",
        f"Vision QC Flagged    : {vqc_flagged}",
        f"Vision QC Auto-Swapped: {vqc_swapped}",
        f"Motion Diagram Beats : {diagram_count}",
        f"CLIP Cache Hits      : {cache_stats['cache_hits']} | Newly Indexed: {cache_stats['newly_indexed']}",
        f"Execution Time       : {elapsed:.2f}s",
    ]
    pacing_path.parent.mkdir(parents=True, exist_ok=True)
    pacing_path.write_text("\n".join(pacing_lines) + "\n", encoding="utf-8")

    write_storyboard_html(
        episode_dir,
        plan,
        guardrail_summary=f"{guardrail_mode} ({guardrail_skips} blocked)",
        media_dir=active_media_dir,
    )
    logger.info("Saved visual_plan.json (%d beats), pacing_report.txt, and storyboard_preview.html in %.2fs.", len(visual_beats), elapsed)


def main() -> None:
    parser = argparse.ArgumentParser(description="Match narration beats to vault media using OpenCLIP.")
    parser.add_argument("--episode", required=True, type=Path, help="Path to episode directory")
    parser.add_argument("--force", action="store_true", help="Overwrite existing visual_plan.json")
    args = parser.parse_args()

    run(args.episode.resolve(), force=args.force)


if __name__ == "__main__":
    main()
