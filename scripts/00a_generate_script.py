"""Stage 00a: Generate outline.json and clean VO-ready narasi.txt from brief.json."""

from __future__ import annotations

import argparse
import difflib
import json
import logging
import re
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.fact_grounder import build_fact_grounding, format_fact_sheet_prompt_block
from src.llm_client import LLMClient
from src.schemas import (
    BriefConfig,
    ChapterOutline,
    EditorialScriptPackage,
    OutlineData,
    OutlineSegmentMeta,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("00a_generate_script")

WORDS_PER_MINUTE = 140
STORYTELLING_WPM = 148
MIN_LONGFORM_WORDS = 1750

BANNED_CLICHES = [
    "in the tapestry of",
    "let's delve into",
    "delve into",
    "it's not just",
    "it is not just",
    "embark on a journey",
    "testament to",
    "beacon of hope",
    "ever-evolving",
    "game-changer",
    "unlock the secrets",
    "in today's fast-paced",
    "picture this",
    "fast forward to",
    "welcome back",
    "in this video we will explore",
    "in this video, we will explore",
    "in this video we'll explore",
    "have you ever wondered",
]

SYSTEM_PROMPT_NARRATION = """You are a veteran investigative documentary writer (in the style of PBS Frontline, Nova, and classic archival documentaries).
Write crisp, factual, vivid spoken narration meant to be read aloud by a voice-over actor.

STRICT RULES:
1. Output ONLY pure spoken paragraphs. NO chapter titles, NO headings, NO markdown (#, *, **, _, `), NO bullet points, NO stage directions like [pause], [music], (dramatic pause), or "Narrator:".
2. NEVER use AI cliché phrases such as: "In the tapestry of...", "Let's delve into...", "It's not just X, it's Y", "embark on a journey", "testament to", "beacon of hope", "ever-evolving", "game-changer", "unlock the secrets", or "picture this".
3. Use concrete facts, dates, names, mechanisms, and clear cause-and-effect storytelling.
4. Keep sentences natural for spoken delivery—vary sentence length and avoid tongue-twisters.
5. Separate paragraphs with a single blank line."""

SYSTEM_PROMPT_STORYTELLING_4ACT = """You are a master engineering documentary writer in the style of Real Engineering, Mustard, and Practical Engineering, writing for a US audience.
Write compelling, active-voice spoken narration meant to be read aloud by an American voice-over narrator.

STRICT RULES:
1. Output ONLY pure spoken paragraphs. NO chapter titles, NO headings, NO markdown (#, *, **, _, `), NO bullet points, NO stage directions like [pause], [music], (dramatic pause), or "Narrator:".
2. FORBIDDEN OPENINGS & CLICHÉS: NEVER open with "Welcome back", "In this video we will explore", "Have you ever wondered", or a dictionary definition. NEVER use "In the tapestry of...", "Let's delve into...", "It's not just X, it's Y", "embark on a journey", "testament to", "beacon of hope", "ever-evolving", "game-changer", "unlock the secrets", or "picture this".
3. ACTIVE VOICE & VARIED RHYTHM: Mix punchy, short sentences that land hard with flowing technical explanations. Avoid dry textbook tone.
4. TTS PRONUNCIATION HYGIENE: Write out ambiguous abbreviations so Kokoro TTS pronounces them cleanly (e.g., write "pounds per square inch" or "P-S-I" on first mention if needed, avoid cryptic shorthand like "approx.", "w/", "e.g.", "i.e.", "vs.", "etc.").
5. CONCRETE NUMBERS & MECHANISMS: Ground every explanation in real tolerances, forces, temperatures, pressures, and two-system comparisons.
6. Separate paragraphs with a single blank line."""

SCALE_MECHANICS_EDITORIAL_PROMPT_TEMPLATE = """ROLE: Technical Research Editor & Narrative Documentary Scriptwriter for a mainstream YouTube channel ("Scale & Mechanics").
VOICE: A sharp, curious friend explaining an unbelievable piece of engineering over coffee—never a university lecturer, Wikipedia article, or factory manual.

INPUT:
- Topic: {{TOPIC}}
- Core Angle / Hook Idea (optional): {{ANGLE}}

EXECUTION ORDER:
Generate the JSON strictly in top-to-bottom key order so that `fact_sheet` and `jargon_translations` lock all facts and vocabulary BEFORE you write `long_form` and `companion_short`.

====================================================================
HARD RULES (VIOLATION = FAIL)
====================================================================

1. FACT-LOCK & ANTI-JARGON (APPLIES TO BOTH LONG & SHORT)
- Include AT LEAST 8 distinct `verified_facts` (`F1` through `F8+`) in `fact_sheet.verified_facts` covering distinct mechanisms, tolerances, speeds, weights, and historical dates.
- Every number, weight, dimension, and historical year used anywhere in the scripts OR in `hud_text` MUST exist verbatim in `fact_sheet.verified_facts`. Never invent or contradict dates between chapters.
- Identify 4–8 technical terms for this topic in `jargon_translations`. NEVER use any `banned_term` in the narration—always replace it with its `plain_english_replacement` and `everyday_analogy`.
- Reading level: Grade 7–8. Short spoken sentences (avg 12–16 words). Max 1 technical concept per 60 seconds.
- Always translate abstract numbers into human scale (e.g., "roughly the weight of 500 cars").
- ZERO LOOPING OR PADDING: NEVER repeat any 7-word phrase across different segments, and NEVER put `finale`/`conclusion` in Chapter 1 or add `escalation`/`mechanism` segments after a `finale` segment (`finale` belongs ONLY on the final 1–2 segments of the last chapter).

2. PACKAGING (TITLE & THUMBNAIL)
- Long-form title: max 55 characters, curiosity-driven, zero textbook phrasing.
- Thumbnail concept: 1 single dramatic scene (NO 50/50 split-screen), max 3 visual elements, thumbnail text max 2 words that adds contrast/reaction rather than repeating the title.

3. LONG-FORM SCRIPT RULES (6–7 MINUTES / 900–1,050 ACTUAL WORDS)
- SEGMENT BUDGET: Write **22 to 28 segments** (`S01`–`S24+`) averaging **35–45 words per segment** so the ACTUAL word count across all `segments[].narration` reaches **900–1,050 words** (never under-write and inflate `total_words`).
- FIRST 30 SECONDS (70–85 words across S01–S04):
  * S01 (0:00–0:06, hook): Drop straight into the physical paradox or worst-case scenario promised by the title.
  * S02 (0:06–0:15, payoff_tease): Immediately validate the title with a concrete visual/number.
  * S03 (0:15–0:23, twist): Deliver a surprising contrast or counter-intuitive twist.
  * S04 (0:23–0:30, open_loop): Frame the exact roadmap without saying "In this video, we will explore...".
  * STRICT BAN in first 30 seconds: NO years/centuries ("In 1854", "In the 19th century"), NO inventor names, NO dictionary definitions.
- STRUCTURE & CONTINUITY:
  * Organize chapters by ESCALATION ("What if this fails too?"), NOT chronological history.
  * Cap any historical anecdote to ONE brief beat (max 35 seconds) placed AFTER the core mechanism is explained—never in Chapter 1.
  * NEVER open a chapter by recapping the previous chapter. Transition directly into the next escalation.
  * Insert a rhythm shift (question, tension spike, or scale jump) every 35–50 seconds.
- STORYTELLING & ANTI-TEXTBOOK CRAFT:
  * **Analogy-First Explanations**: Introduce every hidden mechanical principle through an everyday physical analogy BEFORE naming internal components (e.g., car seatbelt lock, playground seesaw, doorstop under a slamming door, pinched garden hose).
  * **Conversational Spoken Rhythm**: Keep sentences short and natural for voice-over (target 10–15 words/sentence, avoid >24-word run-on sentences). Use concrete active verbs ("grips", "locks", "catapults") instead of passive textbook phrasing ("is engineered to utilize").
  * **Show-Don't-Tell Visual Direction**: Every `visual_direction` MUST describe concrete physical action visible on screen in that beat, never vague filler ("industrial tech background").
  * **Visual Pattern Interrupts**: Avoid placing more than 2 identical `visual_type` segments back-to-back; alternate `cutaway_pan`, `stock_broll`, `minimal_hud_stat`, and `hero_clip`.
  * **Hero Clip Duration Budget**: Keep `hero_clip` segments tight (18–30 words, ~6–8s) so each fits cleanly into a single 8-second generative video clip.
- EDITORIAL VISUAL CUES & SFX CUES (NO COMPLEX CODE/SVG DIAGRAMS):
  * Assign every segment exactly ONE `visual_type`:
    - `hero_clip`: 3–5s cinematic/generative shot (STRICTLY 2 to 3 per video; 1 in hook S01 + 1–2 at mechanism climax).
    - `cutaway_pan`: Pan/zoom or spotlight highlight over one high-res editorial cutaway illustration (MAX 14 per video).
    - `stock_broll`: Real-world footage (buildings, machinery, people).
    - `archival_footage`: Historical photo/film (brief mid-video history beat only).
    - `minimal_hud_stat`: Clean 1-line typography/number overlay (max 4 words, e.g., "FL 80", "POWER: OFF").
  * `sfx_cue` MUST be `null` or ONE snake_case slug from this exact controlled list (MAX **12 non-null `sfx_cue` segments** per video; NEVER write sentences, spaces, capitals, or periods):
    `cable_snap`, `heavy_metal_lock`, `rising_whoosh`, `power_down`, `mechanical_hum`, `gear_spin`, `ratchet_click`, `metal_screech`, `bass_drop`, `crowd_gasp`, `hydraulic_hiss`, `elevator_ding`.

4. COMPANION SHORT RULES (22–32 SECONDS / 55–75 WORDS STRICT)
- Extract ONE single shocking/counter-intuitive twist from the episode (do NOT summarize the whole video).
- Total narration word count MUST be 55–75 words. Never exceed 75 words.
- First beat (0:00–0:03, max 12 words): Jarring claim or direct question. BANNED openers: "Did you know", "Have you ever wondered", "Today we're looking at".
- Split into 6–8 micro-beats (3–4s each) for constant visual movement.
- End abruptly on the punchline or loop seamlessly into Beat 1. ZERO "Subscribe" or "Watch the full video" spoken filler.

====================================================================
OUTPUT FORMAT (STRICT VALID JSON ONLY — NO MARKDOWN WRAPPING)
====================================================================
{
  "fact_sheet": {
    "topic": "string",
    "core_paradox": "string",
    "verified_facts": [
      { "id": "F1", "claim": "string", "exact_value": "string" }
    ],
    "jargon_translations": [
      { "banned_term": "string", "plain_english_replacement": "string", "everyday_analogy": "string" }
    ]
  },
  "packaging": {
    "long_title_options": ["string (max 55 chars)", "string", "string"],
    "thumbnail_concept": {
      "single_scene": "string",
      "focal_contrast": "string",
      "overlay_text": "string (max 2 words)"
    }
  },
  "long_form": {
    "selected_title": "string",
    "total_words": 950,
    "estimated_duration_sec": 380,
    "chapters": [
      { "chapter": 1, "title": "string", "narrative_question": "string" }
    ],
    "segments": [
      {
        "id": "S01",
        "chapter": 0,
        "beat_role": "hook | payoff_tease | twist | open_loop | mechanism | escalation | brief_history | finale",
        "narration": "string",
        "facts_used": ["F1"],
        "visual_type": "hero_clip | cutaway_pan | stock_broll | archival_footage | minimal_hud_stat",
        "visual_direction": "string",
        "hud_text": "string or null",
        "sfx_cue": "string or null"
      }
    ]
  },
  "companion_short": {
    "title": "string (max 50 chars)",
    "total_words": 64,
    "beats": [
      {
        "id": "B1",
        "narration": "string",
        "visual_type": "hero_clip | cutaway_pan | stock_broll | minimal_hud_stat",
        "visual_direction": "string",
        "on_screen_keyword": "string (1–3 words)"
      }
    ]
  }
}"""


def _effective_duration_sec(brief: BriefConfig) -> int:
    if brief.target_duration_sec is not None:
        return int(brief.target_duration_sec)
    return int(round(brief.target_duration_minutes * 60.0))


def is_storytelling_4act(brief: BriefConfig) -> bool:
    """Return True for landscape 4-act storytelling mode; Shorts always stay compact."""
    is_shorts = brief.canvas_format == "portrait" or brief.upload_target == "youtube_shorts"
    if is_shorts:
        return False
    return brief.canvas_format == "landscape" and brief.narrative_style == "storytelling_4act"


def is_scale_mechanics_editorial(brief: BriefConfig) -> bool:
    """Return True when the Scale & Mechanics editorial script package mode is active."""
    return brief.narrative_style == "scale_mechanics_editorial"


def build_scale_mechanics_editorial_prompt(brief: BriefConfig, fact_block: str = "") -> str:
    """Populate the Scale & Mechanics editorial prompt template from a BriefConfig."""
    angle = (brief.hook_angle or "").strip() or "(auto-derive sharpest physical paradox)"
    prompt = SCALE_MECHANICS_EDITORIAL_PROMPT_TEMPLATE.replace("{{TOPIC}}", brief.topic).replace(
        "{{ANGLE}}", angle
    )
    if fact_block:
        prompt = f"{prompt}\n\n{fact_block}"
    return prompt


ALLOWED_EDITORIAL_SFX_CUES: tuple[str, ...] = (
    "cable_snap",
    "heavy_metal_lock",
    "rising_whoosh",
    "power_down",
    "mechanical_hum",
    "gear_spin",
    "ratchet_click",
    "metal_screech",
    "bass_drop",
    "crowd_gasp",
    "hydraulic_hiss",
    "elevator_ding",
)
_ALLOWED_SFX_SET = set(ALLOWED_EDITORIAL_SFX_CUES)


def _norm_words_for_repeat(text: str) -> list[str]:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    return [w for w in cleaned.split() if w]


def validate_editorial_package(pkg: EditorialScriptPackage) -> list[str]:
    """Validate Scale & Mechanics hard rules and return human-readable error strings."""
    warnings: list[str] = []

    if len(pkg.fact_sheet.verified_facts) < 8:
        warnings.append(
            f"fact_sheet.verified_facts has {len(pkg.fact_sheet.verified_facts)} items (minimum 8 unique facts required)"
        )

    fact_blob = " ".join(f"{f.claim} {f.exact_value}" for f in pkg.fact_sheet.verified_facts)
    verified_years = set(re.findall(r"\b(?:1[5-9]\d{2}|20\d{2})\b", fact_blob))

    long_narration = " ".join(seg.narration for seg in pkg.long_form.segments)
    short_narration = " ".join(beat.narration for beat in pkg.companion_short.beats)
    combined_narration = f"{long_narration} {short_narration}"

    long_words = len(long_narration.split())
    if long_words < 850 or long_words > 1150:
        warnings.append(
            f"long_form actual word count {long_words} outside 850-1150 range "
            f"(claimed total_words={pkg.long_form.total_words}); write 22-28 fuller segments"
        )

    for jt in pkg.fact_sheet.jargon_translations:
        term = jt.banned_term.strip()
        if term and re.search(rf"\b{re.escape(term)}\b", combined_narration, flags=re.IGNORECASE):
            warnings.append(f"Banned jargon term leaked into narration: {term!r}")

    hero_count = sum(1 for seg in pkg.long_form.segments if seg.visual_type == "hero_clip")
    if hero_count < 2 or hero_count > 3:
        warnings.append(f"hero_clip count in long_form is {hero_count} (must be 2 to 3)")

    cutaway_count = sum(1 for seg in pkg.long_form.segments if seg.visual_type == "cutaway_pan")
    if cutaway_count > 16:
        warnings.append(f"Too many cutaway_pan segments in long_form: {cutaway_count} (max 16)")

    # Finale ordering & Chapter 1 premature conclusion check
    first_finale_idx: int | None = None
    for idx, seg in enumerate(pkg.long_form.segments):
        role = seg.beat_role.strip().lower()
        if seg.chapter == 1 and role in {"finale", "conclusion", "resolution"}:
            warnings.append(f"Segment {seg.id} in Chapter 1 has premature closing beat_role={seg.beat_role!r}")
        if role in {"finale", "conclusion"}:
            if first_finale_idx is None:
                first_finale_idx = idx
        elif first_finale_idx is not None:
            warnings.append(
                f"Segment {seg.id} (beat_role={seg.beat_role!r}) appears after finale segment "
                f"{pkg.long_form.segments[first_finale_idx].id}"
            )
        if seg.hud_text:
            for yr in re.findall(r"\b(?:1[5-9]\d{2}|20\d{2})\b", str(seg.hud_text)):
                if yr not in verified_years:
                    warnings.append(
                        f"Segment {seg.id} hud_text {seg.hud_text!r} uses year {yr} not in fact_sheet.verified_facts"
                    )

    # Cross-segment 7-gram & SequenceMatcher (>0.55) repetition detector
    ngram_seen: dict[tuple[str, ...], str] = {}
    ngram_warns = 0
    seg_norm_texts: list[tuple[str, str]] = []
    for seg in pkg.long_form.segments:
        words = _norm_words_for_repeat(seg.narration)
        seg_norm_texts.append((seg.id, " ".join(words)))
        if len(words) >= 7:
            for i in range(len(words) - 6):
                gram = tuple(words[i : i + 7])
                prev_id = ngram_seen.get(gram)
                if prev_id is None:
                    ngram_seen[gram] = seg.id
                elif prev_id != seg.id and ngram_warns < 3:
                    ngram_warns += 1
                    warnings.append(
                        f"Repeated 7-word phrase across segments ({prev_id}, {seg.id}): {' '.join(gram)!r}"
                    )
    sim_warns = 0
    for i in range(len(seg_norm_texts)):
        id_a, txt_a = seg_norm_texts[i]
        if len(txt_a) < 25:
            continue
        for j in range(i + 1, len(seg_norm_texts)):
            id_b, txt_b = seg_norm_texts[j]
            if len(txt_b) < 25:
                continue
            ratio = difflib.SequenceMatcher(None, txt_a, txt_b).ratio()
            if ratio > 0.55 and sim_warns < 3:
                sim_warns += 1
                warnings.append(
                    f"Segments {id_a} and {id_b} are overly similar (similarity={ratio:.2f} > 0.55)"
                )

    sfx_count = 0
    for seg in pkg.long_form.segments:
        if seg.sfx_cue is not None and str(seg.sfx_cue).strip():
            cue = str(seg.sfx_cue).strip()
            sfx_count += 1
            if any(ch.isspace() or ch.isupper() or ch == "." for ch in cue) or cue not in _ALLOWED_SFX_SET:
                warnings.append(
                    f"Segment {seg.id} has invalid sfx_cue {cue!r}; must be null or one of {ALLOWED_EDITORIAL_SFX_CUES}"
                )
    if sfx_count > 12:
        warnings.append(f"Too many non-null sfx_cue segments: {sfx_count} (max 12)")

    short_words = len(short_narration.split())
    if short_words < 50 or short_words > 78:
        warnings.append(f"companion_short actual word count {short_words} outside strict 50-78 range")

    if pkg.companion_short.beats:
        first_beat = pkg.companion_short.beats[0].narration.strip().lower()
        for opener in ("did you know", "have you ever wondered", "today we're looking at"):
            if first_beat.startswith(opener):
                warnings.append(f"companion_short opens with banned phrase: {opener!r}")
                break

    hook_segments = [seg for seg in pkg.long_form.segments if seg.id in {"S01", "S02", "S03", "S04"}]
    if hook_segments:
        hook_text = " ".join(seg.narration for seg in hook_segments)
        hook_words = len(hook_text.split())
        if hook_words < 65 or hook_words > 95:
            warnings.append(
                f"S01-S04 hook actual word count {hook_words} outside 65-95 range"
            )
        if re.search(r"\b(?:1\d{3}|20\d{2})\b", hook_text) or re.search(
            r"\b\d{1,2}(?:st|nd|rd|th)[\s-]+century\b", hook_text, flags=re.IGNORECASE
        ):
            warnings.append("S01-S04 contains a year or century reference (banned in first 30 seconds)")

    # Readability & visual monotony guardrails
    sentences = [s.strip() for s in re.split(r"[.!?]+", long_narration) if s.strip()]
    if sentences:
        avg_sent_words = sum(len(s.split()) for s in sentences) / float(len(sentences))
        if avg_sent_words > 24.0:
            warnings.append(
                f"long_form average sentence length {avg_sent_words:.1f} words > 24.0 (too dense/textbook for spoken VO)"
            )

    run_len = 0
    prev_vt = ""
    for seg in pkg.long_form.segments:
        if seg.visual_type == prev_vt:
            run_len += 1
        else:
            prev_vt = seg.visual_type
            run_len = 1
        if run_len >= 5:
            warnings.append(
                f"Visual monotony: {run_len} consecutive segments use visual_type={seg.visual_type!r} (max 4)"
            )
            break

    return warnings


_VALID_VISUAL_TYPES = {"hero_clip", "cutaway_pan", "stock_broll", "archival_footage", "minimal_hud_stat"}


def _normalize_segment_dict(item: dict[str, Any], default_chapter: int) -> dict[str, Any]:
    out = dict(item)
    out.setdefault("id", "S00")
    out["chapter"] = int(out.get("chapter") if out.get("chapter") is not None else default_chapter)
    out.setdefault("beat_role", "mechanism")
    vt = str(out.get("visual_type") or "stock_broll").strip().lower()
    if vt not in _VALID_VISUAL_TYPES:
        if any(k in vt for k in ("text", "hud", "stat", "title", "card")):
            vt = "minimal_hud_stat"
        elif "cutaway" in vt or "diagram" in vt:
            vt = "cutaway_pan"
        elif "archiv" in vt:
            vt = "archival_footage"
        else:
            vt = "stock_broll"
    out["visual_type"] = vt
    out.setdefault("visual_direction", "Industrial elevator machinery")
    out.setdefault("facts_used", [])
    return out


def _expand_editorial_chapters_with_llm(
    llm: LLMClient, pkg: EditorialScriptPackage
) -> EditorialScriptPackage:
    """Expand underwritten long_form body chapters in focused per-chapter calls so lite models hit 900-1050 words."""
    banned_list = [jt.banned_term for jt in pkg.fact_sheet.jargon_translations if jt.banned_term.strip()]
    facts_json = json.dumps([f.model_dump() for f in pkg.fact_sheet.verified_facts], ensure_ascii=False)
    jargon_json = json.dumps([j.model_dump() for j in pkg.fact_sheet.jargon_translations], ensure_ascii=False)

    if len(pkg.fact_sheet.verified_facts) < 8:
        vf_prompt = f"""Expand verified_facts for "{pkg.fact_sheet.topic}" so there are AT LEAST 10 distinct, accurate engineering facts (weights, speeds, clearances, pressures, forces, dates).
Existing facts: {facts_json}
Return ONLY JSON: {{"verified_facts": [{{"id": "F1", "claim": "...", "exact_value": "..."}}]}}"""
        raw_vf = llm.generate(
            prompt=vf_prompt,
            system_prompt="Output strictly valid JSON with key 'verified_facts'.",
            temperature=0.3,
            json_mode=True,
        )
        raw_vf = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_vf.strip(), flags=re.IGNORECASE)
        vf_items = json.loads(raw_vf).get("verified_facts", [])
        if isinstance(vf_items, list) and len(vf_items) >= 8:
            from src.schemas import VerifiedFact

            pkg.fact_sheet.verified_facts = [VerifiedFact.model_validate(item) for item in vf_items]
            facts_json = json.dumps([f.model_dump() for f in pkg.fact_sheet.verified_facts], ensure_ascii=False)

    hook_segs = [s for s in pkg.long_form.segments if s.id in {"S01", "S02", "S03", "S04"} or s.chapter == 0][:4]
    hook_words = sum(len(s.narration.split()) for s in hook_segs)
    if hook_words < 65 or hook_words > 95:
        hook_prompt = f"""Rewrite ONLY the 4 opening hook segments (S01-S04, chapter 0) for "{pkg.long_form.selected_title}".
Core paradox: {pkg.fact_sheet.core_paradox}
Verified facts: {facts_json}
Jargon translations (NEVER use banned_term: {banned_list}): {jargon_json}
HARD RULES:
- Combined word count across S01+S02+S03+S04 MUST be 72-84 words (avg 18-21 words each).
- NO years/centuries (e.g. 1854, 19th century) and NO inventor names.
- At most 1 segment may use visual_type="hero_clip".
- sfx_cue MUST be null or one of {ALLOWED_EDITORIAL_SFX_CUES} (at most 2 non-null).
Return ONLY JSON: {{"segments": [{{"id": "S01", "chapter": 0, "beat_role": "hook", "narration": "...", "facts_used": ["F1"], "visual_type": "hero_clip", "visual_direction": "...", "hud_text": "null or 1-4 words", "sfx_cue": "null or slug"}}]}}"""
        raw_h = llm.generate(
            prompt=hook_prompt,
            system_prompt="Output strictly valid JSON with key 'segments'.",
            temperature=0.4,
            json_mode=True,
        )
        raw_h = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_h.strip(), flags=re.IGNORECASE)
        h_data = json.loads(raw_h).get("segments", [])
        if isinstance(h_data, list) and len(h_data) >= 4:
            from src.schemas import EditorialSegment

            hook_segs = [EditorialSegment.model_validate(_normalize_segment_dict(item, 0)) for item in h_data[:4]]

    from src.schemas import EditorialSegment

    body_segs: list[EditorialSegment] = []
    n_ch = max(1, len(pkg.long_form.chapters))
    per_ch_target = max(270, round((1120 - sum(len(s.narration.split()) for s in hook_segs)) / n_ch))
    for ch in pkg.long_form.chapters:
        existing_ch = [s for s in pkg.long_form.segments if s.chapter == ch.chapter and s.id not in {"S01", "S02", "S03", "S04"}]
        is_last_ch = ch.chapter == pkg.long_form.chapters[-1].chapter
        role_rule = (
            "- beat_role may use 'finale' ONLY on the very last 1 segment; earlier segments must use 'mechanism' or 'escalation'.\n"
            if is_last_ch
            else "- NEVER use beat_role 'finale' or 'conclusion' in this chapter (use 'mechanism', 'escalation', or 'brief_history').\n"
        )
        ch_prompt = f"""Write 6 to 7 detailed documentary segments for Chapter {ch.chapter}: "{ch.title}" (Question: {ch.narrative_question}).
Target ACTUAL spoken word count for this chapter: {per_ch_target}-{per_ch_target + 50} words (~38-45 words per segment).
Verified facts (use exact values only): {facts_json}
Jargon translations (NEVER use any banned_term {banned_list}; use plain_english_replacement & everyday_analogy): {jargon_json}
Existing draft for reference: {json.dumps([s.model_dump() for s in existing_ch], ensure_ascii=False)}
Rules:
{role_rule}- Deepen NEW mechanical details, clearances, forces, and fresh US-scale comparisons; NEVER repeat any 7-word phrase from earlier chapters.
- visual_type MUST be one of: "cutaway_pan", "stock_broll", "archival_footage", "minimal_hud_stat" (at most 3 cutaway_pan per chapter; use stock_broll for the rest; DO NOT use hero_clip here unless this is Chapter {pkg.long_form.chapters[-1].chapter} climax).
- sfx_cue MUST be null or ONE snake_case slug from {ALLOWED_EDITORIAL_SFX_CUES} (max 2 non-null in this chapter).
- hud_text MUST be null or 1-4 uppercase words (any 4-digit year must match verified_facts).
Return ONLY JSON: {{"segments": [{{"id": "S05", "chapter": {ch.chapter}, "beat_role": "mechanism", "narration": "...", "facts_used": ["F1"], "visual_type": "stock_broll", "visual_direction": "...", "hud_text": null, "sfx_cue": null}}]}}"""
        raw_c = llm.generate(
            prompt=ch_prompt,
            system_prompt="Output strictly valid JSON with key 'segments'.",
            temperature=0.5,
            json_mode=True,
        )
        raw_c = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_c.strip(), flags=re.IGNORECASE)
        c_data = json.loads(raw_c).get("segments", [])
        for item in c_data:
            if isinstance(item, dict):
                body_segs.append(EditorialSegment.model_validate(_normalize_segment_dict(item, ch.chapter)))

    all_segs = [*hook_segs, *body_segs]
    cur_total = sum(len(s.narration.split()) for s in all_segs)
    if cur_total < 880 and pkg.long_form.chapters:
        last_ch = pkg.long_form.chapters[-1]
        deficit = max(160, 960 - cur_total)
        extra_prompt = f"""Write 5 additional documentary segments for Chapter {last_ch.chapter} ("{last_ch.title}") covering deeper real-world failure modes, inspection routines, and scale comparisons.
Target ACTUAL spoken word count: {deficit}-{deficit + 50} words (~38-48 words per segment).
Verified facts: {facts_json}
Jargon translations (NEVER use banned_term {banned_list}): {jargon_json}
Rules:
- visual_type MUST be "cutaway_pan" or "stock_broll" or "minimal_hud_stat" (NO "hero_clip").
- sfx_cue MUST be null.
Return ONLY JSON: {{"segments": [{{"id": "S99", "chapter": {last_ch.chapter}, "beat_role": "escalation", "narration": "...", "facts_used": ["F1"], "visual_type": "stock_broll", "visual_direction": "...", "hud_text": null, "sfx_cue": null}}]}}"""
        raw_ex = llm.generate(
            prompt=extra_prompt,
            system_prompt="Output strictly valid JSON with key 'segments'.",
            temperature=0.5,
            json_mode=True,
        )
        raw_ex = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_ex.strip(), flags=re.IGNORECASE)
        for item in json.loads(raw_ex).get("segments", []):
            if isinstance(item, dict):
                all_segs.append(EditorialSegment.model_validate(_normalize_segment_dict(item, last_ch.chapter)))

    for idx, seg in enumerate(all_segs, start=1):
        seg.id = f"S{idx:02d}"

    # Enforce 2 <= hero_clip <= 3, cutaway_pan <= 14, max 12 sfx_cue, and finale ONLY on final segment
    if all_segs:
        for idx_s, seg in enumerate(all_segs):
            if idx_s < len(all_segs) - 1 and seg.beat_role.strip().lower() in {"finale", "conclusion", "resolution"}:
                seg.beat_role = "escalation"
        if all_segs[-1].beat_role.strip().lower() not in {"finale", "conclusion"}:
            all_segs[-1].beat_role = "finale"

    cutaways = 0
    for seg in all_segs:
        if seg.visual_type == "cutaway_pan":
            cutaways += 1
            if cutaways > 14:
                seg.visual_type = "stock_broll"

    heroes = 0
    sfxs = 0
    for seg in all_segs:
        if seg.visual_type == "hero_clip":
            heroes += 1
            if heroes > 3:
                seg.visual_type = "stock_broll"
        if seg.sfx_cue is not None and str(seg.sfx_cue).strip():
            cue = str(seg.sfx_cue).strip()
            if cue not in _ALLOWED_SFX_SET or sfxs >= 12:
                seg.sfx_cue = None
            else:
                sfxs += 1
    while heroes < 2 and len(all_segs) >= 6:
        # Promote a mid/climax stock_broll segment to hero_clip
        target_cand = next(
            (s for s in reversed(all_segs[:-1]) if s.visual_type == "stock_broll" and s.chapter >= 2),
            None,
        )
        if target_cand is None:
            target_cand = next((s for s in all_segs if s.visual_type != "hero_clip"), None)
        if target_cand is None:
            break
        target_cand.visual_type = "hero_clip"
        heroes += 1

    # Also fix companion_short if outside 50-78 words
    short_words = sum(len(b.narration.split()) for b in pkg.companion_short.beats)
    if short_words < 50 or short_words > 78:
        cs_prompt = f"""Rewrite companion_short (6-7 beats, TOTAL 58-70 words) for "{pkg.companion_short.title}".
Core paradox: {pkg.fact_sheet.core_paradox}
NEVER use banned_term {banned_list}. NEVER open with "Did you know" or "Have you ever wondered".
Return ONLY JSON matching: {pkg.companion_short.model_dump_json()}"""
        raw_cs = llm.generate(
            prompt=cs_prompt,
            system_prompt="Output strictly valid JSON matching CompanionShort schema.",
            temperature=0.45,
            json_mode=True,
        )
        raw_cs = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_cs.strip(), flags=re.IGNORECASE)
        from src.schemas import EditorialCompanionShort

        pkg.companion_short = EditorialCompanionShort.model_validate(json.loads(raw_cs))

    pkg.long_form.segments = all_segs

    # Surgical repair pass (up to 2x) if any banned jargon, 7-gram repeat, or similarity > 0.55 remains
    for _rep_pass in range(2):
        post_errs = validate_editorial_package(pkg)
        if not post_errs:
            break
        bad_ids: list[str] = []
        for e in post_errs:
            for sid in re.findall(r"\bS\d{2}\b", e):
                if sid not in bad_ids:
                    bad_ids.append(sid)
        for jt in pkg.fact_sheet.jargon_translations:
            term = jt.banned_term.strip()
            if term:
                for s in pkg.long_form.segments:
                    if re.search(rf"\b{re.escape(term)}\b", s.narration, flags=re.IGNORECASE) and s.id not in bad_ids:
                        bad_ids.append(s.id)
        if not bad_ids:
            break
        # Prefer rewriting the later duplicate segment(s) while keeping earlier ones intact
        target_segs = [s for s in pkg.long_form.segments if s.id in bad_ids]
        rep_prompt = f"""Rewrite ONLY these specific segments to fix ALL listed errors while keeping approximately the same word count per segment:
Errors:
{chr(10).join(f'- {e}' for e in post_errs)}

Jargon translations (NEVER use banned_term {banned_list}): {jargon_json}
Segments to rewrite:
{json.dumps([s.model_dump() for s in target_segs], ensure_ascii=False)}

Rules:
- Use completely fresh phrasing and different sentence structures so NO 7-word phrase repeats anywhere.
- Keep the same segment id, chapter, beat_role, visual_type, and sfx_cue.
Return ONLY JSON: {{"segments": [ ... rewritten EditorialSegment objects ... ]}}"""
        raw_rep = llm.generate(
            prompt=rep_prompt,
            system_prompt="Output strictly valid JSON with key 'segments'.",
            temperature=0.45,
            json_mode=True,
        )
        raw_rep = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_rep.strip(), flags=re.IGNORECASE)
        rep_list = json.loads(raw_rep).get("segments", [])
        rep_map = {
            str(item.get("id")): EditorialSegment.model_validate(_normalize_segment_dict(item, 1))
            for item in rep_list
            if isinstance(item, dict) and item.get("id")
        }
        pkg.long_form.segments = [rep_map.get(s.id, s) for s in pkg.long_form.segments]

    return pkg


def generate_scale_mechanics_package(
    llm: LLMClient,
    brief: BriefConfig,
    fact_block: str = "",
    max_retries: int = 2,
) -> EditorialScriptPackage:
    """Generate and validate the full Scale & Mechanics EditorialScriptPackage JSON with self-heal retries."""
    base_prompt = build_scale_mechanics_editorial_prompt(brief, fact_block=fact_block)
    prompt = base_prompt
    last_errors: list[str] = []

    for attempt in range(max_retries + 1):
        raw_json = llm.generate(
            prompt=prompt,
            system_prompt=(
                "You are a Technical Research Editor & Narrative Documentary Scriptwriter. "
                "Output strictly valid JSON with no markdown wrapping."
            ),
            temperature=0.5 if attempt == 0 else 0.35,
            json_mode=True,
        )
        raw_json = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_json.strip(), flags=re.IGNORECASE)
        try:
            pkg = EditorialScriptPackage.model_validate(json.loads(raw_json))
        except Exception as exc:
            last_errors = [f"JSON/Schema validation error: {exc}"]
            logger.warning(
                "Editorial package parse failed (attempt %d/%d): %s",
                attempt + 1,
                max_retries + 1,
                exc,
            )
            if attempt < max_retries:
                prompt = (
                    f"{base_prompt}\n\n"
                    f"PREVIOUS ATTEMPT FAILED SCHEMA VALIDATION:\n- {last_errors[0]}\n"
                    "Fix the JSON structure and return strictly valid JSON matching OUTPUT FORMAT."
                )
                continue
            raise ValueError(
                f"Editorial package validation failed after {max_retries} retries: {last_errors}"
            ) from exc

        errors = validate_editorial_package(pkg)
        if not errors:
            actual_long_words = sum(len(seg.narration.split()) for seg in pkg.long_form.segments)
            actual_short_words = sum(len(beat.narration.split()) for beat in pkg.companion_short.beats)
            pkg.long_form.total_words = actual_long_words
            pkg.long_form.estimated_duration_sec = max(1, round(actual_long_words / 2.45))
            pkg.companion_short.total_words = actual_short_words
            return pkg

        last_errors = errors
        for err in errors:
            logger.warning(
                "Editorial package rule check (attempt %d/%d): %s",
                attempt + 1,
                max_retries + 1,
                err,
            )
        if attempt < max_retries:
            if isinstance(getattr(llm, "_use_pool", False), bool) and llm._use_pool:
                try:
                    pkg = _expand_editorial_chapters_with_llm(llm, pkg)
                    post_errors = validate_editorial_package(pkg)
                    if not post_errors:
                        actual_long_words = sum(len(seg.narration.split()) for seg in pkg.long_form.segments)
                        actual_short_words = sum(len(beat.narration.split()) for beat in pkg.companion_short.beats)
                        pkg.long_form.total_words = actual_long_words
                        pkg.long_form.estimated_duration_sec = max(1, round(actual_long_words / 2.45))
                        pkg.companion_short.total_words = actual_short_words
                        return pkg
                    errors = post_errors
                    last_errors = post_errors
                except Exception as exp_exc:
                    logger.warning("Chapter expansion helper failed (%s); falling back to full-draft retry.", exp_exc)
            err_bullets = "\n".join(f"- {e}" for e in errors)
            cur_long = sum(len(seg.narration.split()) for seg in pkg.long_form.segments)
            cur_segs = len(pkg.long_form.segments)
            cur_hook = sum(
                len(seg.narration.split()) for seg in pkg.long_form.segments if seg.id in {"S01", "S02", "S03", "S04"}
            )
            needed = max(0, 950 - cur_long)
            prev_json = pkg.model_dump_json()
            prompt = (
                f"{base_prompt}\n\n"
                f"CRITICAL REPAIR REQUIRED (currently {cur_long} actual words across {cur_segs} segments; hook S01-S04 is {cur_hook} words; YOU ARE MISSING ~{needed} WORDS):\n"
                f"{err_bullets}\n\n"
                f"MANDATORY FIXES:\n"
                f"1. Keep S01-S04 hook between 70 and 85 words TOTAL (no years/centuries).\n"
                f"2. Deepen NEW mechanical details, clearances, forces, and fresh US-scale comparisons per chapter (total 920-1,020 actual words); NEVER repeat any 7-word phrase or add looping segments after finale.\n"
                f"3. Ensure 2 to 3 segments have visual_type='hero_clip', at most 14 have 'cutaway_pan', and at most 12 have non-null sfx_cue.\n\n"
                f"PREVIOUS DRAFT TO EXPAND AND FIX:\n{prev_json}"
            )

    raise ValueError(f"Editorial package validation failed after {max_retries} retries: {last_errors}")


def _collect_visual_keywords(
    directions: list[str], fallback_keywords: list[str], topic: str
) -> list[str]:
    """Build 3 to 6 concise visual search keywords from segment directions and fallbacks."""
    kws: list[str] = []
    seen: set[str] = set()
    for raw in [*directions, *fallback_keywords, topic]:
        cleaned = re.sub(r"\s+", " ", (raw or "").strip())
        if not cleaned:
            continue
        if len(cleaned) > 70:
            cleaned = " ".join(cleaned.split()[:8])
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            kws.append(cleaned)
        if len(kws) >= 5:
            break
    while len(kws) < 3:
        pad = f"{topic[:35]} engineering {len(kws) + 1}".strip()
        if pad.lower() not in seen:
            seen.add(pad.lower())
            kws.append(pad)
        else:
            kws.append(f"archival engineering {len(kws) + 1}")
    return kws[:6]


def editorial_package_to_outline(brief: BriefConfig, pkg: EditorialScriptPackage) -> OutlineData:
    """Convert an EditorialScriptPackage into a pipeline-compatible OutlineData."""
    is_shorts = brief.canvas_format == "portrait" or brief.upload_target == "youtube_shorts"
    if is_shorts:
        beats = pkg.companion_short.beats
        total_w = max(20, sum(len(b.narration.split()) for b in beats))
        kws = _collect_visual_keywords(
            [b.visual_direction for b in beats],
            list(brief.search_era_keywords),
            pkg.fact_sheet.topic,
        )
        seg_metas = [
            OutlineSegmentMeta(
                segment_id=b.id,
                chapter=1,
                beat_role="short_beat",
                visual_type=b.visual_type,
                visual_direction=b.visual_direction,
                hud_text=b.on_screen_keyword,
                sfx_cue=None,
                facts_used=[],
                narration=b.narration,
            )
            for b in beats
        ]
        return OutlineData(
            episode_id=brief.episode_id,
            title=pkg.companion_short.title or brief.title,
            total_target_words=total_w,
            chapters=[
                ChapterOutline(
                    chapter_number=1,
                    title=pkg.companion_short.title or brief.title,
                    summary=pkg.fact_sheet.core_paradox,
                    target_words=total_w,
                    visual_keywords=kws,
                )
            ],
            editorial_mode=True,
            disable_remotion_diagrams=True,
            editorial_segments=seg_metas,
        )

    chapters_meta = {ch.chapter: ch for ch in pkg.long_form.chapters}
    non_zero_nums = sorted({ch.chapter for ch in pkg.long_form.chapters if ch.chapter > 0})
    if not non_zero_nums:
        non_zero_nums = sorted({seg.chapter for seg in pkg.long_form.segments if seg.chapter > 0}) or [1]

    first_ch = non_zero_nums[0]
    grouped_segments: dict[int, list[Any]] = {num: [] for num in non_zero_nums}
    for seg in pkg.long_form.segments:
        target_ch = first_ch if seg.chapter == 0 and 0 not in chapters_meta else seg.chapter
        grouped_segments.setdefault(target_ch, []).append(seg)

    out_chapters: list[ChapterOutline] = []
    for idx, ch_num in enumerate(sorted(grouped_segments.keys()), start=1):
        segs = grouped_segments[ch_num]
        meta = chapters_meta.get(ch_num)
        ch_words = max(20, sum(len(s.narration.split()) for s in segs))
        ch_title = meta.title if meta else f"Chapter {idx}"
        ch_summary = meta.narrative_question if meta else pkg.fact_sheet.core_paradox
        if len(ch_summary.strip()) < 5:
            ch_summary = pkg.fact_sheet.core_paradox
        kws = _collect_visual_keywords(
            [s.visual_direction for s in segs],
            list(brief.search_era_keywords),
            pkg.fact_sheet.topic,
        )
        out_chapters.append(
            ChapterOutline(
                chapter_number=idx,
                title=ch_title,
                summary=ch_summary,
                target_words=ch_words,
                visual_keywords=kws,
            )
        )

    total_w = max(20, sum(c.target_words for c in out_chapters))
    seg_metas = [
        OutlineSegmentMeta(
            segment_id=s.id,
            chapter=s.chapter,
            beat_role=s.beat_role,
            visual_type=s.visual_type,
            visual_direction=s.visual_direction,
            hud_text=s.hud_text,
            sfx_cue=s.sfx_cue,
            facts_used=list(s.facts_used),
            narration=s.narration,
        )
        for s in pkg.long_form.segments
    ]
    return OutlineData(
        episode_id=brief.episode_id,
        title=pkg.long_form.selected_title or brief.title,
        total_target_words=total_w,
        chapters=out_chapters,
        editorial_mode=True,
        disable_remotion_diagrams=True,
        editorial_segments=seg_metas,
    )


def editorial_package_to_narration(brief: BriefConfig, pkg: EditorialScriptPackage) -> str:
    """Convert an EditorialScriptPackage into clean VO-ready narasi.txt text."""
    is_shorts = brief.canvas_format == "portrait" or brief.upload_target == "youtube_shorts"
    if is_shorts:
        paragraphs = [
            clean_narration_text(beat.narration)
            for beat in pkg.companion_short.beats
            if beat.narration.strip()
        ]
        return "\n\n".join(p for p in paragraphs if p) + "\n"

    chapters_meta = {ch.chapter: ch for ch in pkg.long_form.chapters}
    non_zero_nums = sorted({ch.chapter for ch in pkg.long_form.chapters if ch.chapter > 0})
    if not non_zero_nums:
        non_zero_nums = sorted({seg.chapter for seg in pkg.long_form.segments if seg.chapter > 0}) or [1]
    first_ch = non_zero_nums[0]

    grouped_segments: dict[int, list[str]] = {num: [] for num in non_zero_nums}
    for seg in pkg.long_form.segments:
        target_ch = first_ch if seg.chapter == 0 and 0 not in chapters_meta else seg.chapter
        cleaned = clean_narration_text(seg.narration)
        if cleaned:
            grouped_segments.setdefault(target_ch, []).append(cleaned)

    chapter_blocks = [
        "\n\n".join(grouped_segments[ch_num])
        for ch_num in sorted(grouped_segments.keys())
        if grouped_segments[ch_num]
    ]
    return "\n\n\n".join(chapter_blocks) + "\n"


def _unit_system_directive(brief: BriefConfig) -> str:
    if brief.unit_system == "imperial_first":
        return (
            "UNIT SYSTEM (IMPERIAL FIRST): Present and pronounce Imperial units first "
            "(feet, miles, tons, mph, PSI, degrees Fahrenheit). Only include metric equivalents "
            "optionally if an international engineering standard (such as EN 115-1) requires it."
        )
    return "UNIT SYSTEM (METRIC FIRST): Present metric units first, with optional Imperial equivalents."


def clean_narration_text(
    raw: str,
    preserve_vocal_tags: bool = False,
    preserve_speakers: bool = False,
) -> str:
    """Strip any stray markdown, headings, or stage cues while optionally keeping Gemini TTS markup."""
    text = raw.replace("\r\n", "\n").strip()
    text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    text = re.sub(r"\[[^\]]{1,80}\]", "", text)
    text = re.sub(
        r"\((?:pause|beat|music|sfx|archival|cut to|fade)[^)]{0,60}\)",
        "",
        text,
        flags=re.IGNORECASE,
    )
    if not preserve_vocal_tags:
        text = re.sub(
            r"<(?:short pause|long pause|chuckle|sigh|gasp|laugh|breath)>|\|(?:mhm|yeah)\|",
            " ",
            text,
            flags=re.IGNORECASE,
        )

    cleaned_lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            cleaned_lines.append("")
            continue
        if re.match(r"^#{1,6}\s+", stripped):
            continue
        if re.match(r"^(?:chapter|bab)\s+\d+[:.\-\s]*", stripped, flags=re.IGNORECASE):
            continue
        stripped = re.sub(r"^[-*•]\s+", "", stripped)
        if not preserve_speakers:
            stripped = re.sub(r"^(?:narrator|narasi|vo|speaker\s*[12])\s*:\s*", "", stripped, flags=re.IGNORECASE)
        stripped = stripped.replace("**", "").replace("__", "").replace("*", "").replace("`", "")
        stripped = re.sub(r"\s{2,}", " ", stripped).strip()
        if stripped:
            cleaned_lines.append(stripped)

    joined = "\n".join(cleaned_lines)
    joined = re.sub(r"\n{3,}", "\n\n", joined).strip()
    return joined


def _act_directive_for_chapter(chapter_number: int, total_chapters: int) -> str:
    """Return specific 4-Act storytelling instructions for the given chapter index."""
    if chapter_number == 1:
        return (
            "ACT 1 — COLD OPEN & THE PARADOX / CRISIS (~15% of total runtime, ~280-330 words):\n"
            "- Start at 00:00 IMMEDIATELY in the middle of a physical crisis, counter-intuitive paradox, or high-stakes engineering failure.\n"
            "- FORBIDDEN: Do NOT open with 'Welcome back', 'In this video we will explore', 'Have you ever wondered', or a dictionary definition.\n"
            "- Close this chapter with a sharp OPEN LOOP (an unanswered technical question that compels the viewer into Act 2)."
        )
    if chapter_number == 2:
        return (
            "ACT 2 — WHY THE OBVIOUS SOLUTION FAILS (~25% of total runtime, ~480-550 words):\n"
            "- Present the most intuitive, obvious engineering solution people first tried or assumed would work.\n"
            "- Prove through physics and history why that obvious solution fails catastrophically (friction, pressure, heat, self-weight, resonance, fatigue).\n"
            "- Include at least ONE vivid US-familiar scale comparison (e.g., length of an American football field, height of the Empire State Building or Statue of Liberty, or weight of a Boeing 747)."
        )
    if chapter_number >= total_chapters:
        return (
            "ACT 4 — EXTREME LIMITS, FAILURE MODES & PAYOFF (~20% of total runtime, ~360-450 words):\n"
            "- Push into the extreme real-world operating limits of this machine or structure and trace what happens if one critical safety system fails.\n"
            "- Close with an elegant CALLBACK to the physical paradox or crisis introduced in Act 1."
        )
    return (
        "ACT 3 — THE MECHANICAL BREAKTHROUGH (~40% of total runtime across 1-2 chapters, ~780-900 words total):\n"
        "- Dissect the core mechanism step-by-step in chronological and cause-and-effect order.\n"
        "- Pack with concrete numbers, tolerances, materials, and explicit TWO-SYSTEM COMPARISONS (e.g., old vs. new design, hydraulic vs. mechanical) so visual diagrams (split_compare, physics_curve, annotated_media, layered_svg, metric_counter) map naturally without inventing numbers."
    )


def build_outline_prompt(brief: BriefConfig, fact_block: str = "") -> tuple[str, int, int]:
    """Build the outline generation prompt and return (prompt, total_words, num_chapters)."""
    is_shorts = brief.canvas_format == "portrait" or brief.upload_target == "youtube_shorts"
    storytelling = is_storytelling_4act(brief)
    eff_sec = _effective_duration_sec(brief)
    eff_min = eff_sec / 60.0

    if is_shorts:
        total_words = max(85, min(105, round(eff_min * WORDS_PER_MINUTE)))
        num_chapters = 1
    elif storytelling:
        raw_words = round(eff_min * STORYTELLING_WPM)
        if 720 <= eff_sec <= 960:
            total_words = max(1900, min(2250, raw_words))
        else:
            total_words = max(280, raw_words)
        num_chapters = 5
    else:
        total_words = max(140, round(eff_min * WORDS_PER_MINUTE))
        num_chapters = max(2, min(10, round(eff_min / 2.0)))
        if eff_min <= 2.5:
            num_chapters = 2

    hook_line = f"- hook_angle: {brief.hook_angle}\n" if brief.hook_angle else ""
    if is_shorts:
        structure_rule = (
            "- YOUTUBE SHORTS MODE: Use exactly 1 tight chapter (~85-105 words, 32-42 seconds). "
            "Start immediately with a sharp 3-second hook—NO slow introduction. "
            "End with a SEAMLESS LOOP whose final phrase flows grammatically back into the opening word at 00:00 (NO goodbye or spoken CTA)."
        )
    elif storytelling:
        act1_w = round(total_words * 0.15)
        act2_w = round(total_words * 0.25)
        act3a_w = round(total_words * 0.20)
        act3b_w = round(total_words * 0.20)
        act4_w = max(250, total_words - (act1_w + act2_w + act3a_w + act3b_w))
        structure_rule = (
            f"- 4-ACT STORYTELLING STRUCTURE (Real Engineering / Mustard / Practical Engineering style, 4 to 5 chapters):\n"
            f"  * Chapter 1 = Act 1: Cold Open & The Paradox / Crisis (~15%, ~{act1_w} words). Start at 00:00 with a physical crisis or paradox; end with an Open Loop.\n"
            f"  * Chapter 2 = Act 2: Why the Obvious Solution Fails (~25%, ~{act2_w} words). Show the intuitive solution failing via physics/history + 1 US-familiar scale comparison (football field, Empire State Building, Boeing 747).\n"
            f"  * Chapters 3-4 = Act 3: The Mechanical Breakthrough (~40%, ~{act3a_w + act3b_w} words split ~{act3a_w} + ~{act3b_w}). Step-by-step mechanism, concrete tolerances, and two-system comparisons.\n"
            f"  * Chapter 5 = Act 4: Extreme Limits, Failure Modes & Payoff (~20%, ~{act4_w} words). Real-world failure mode + callback to Act 1 paradox.\n"
            f"- {_unit_system_directive(brief)}\n"
            f"- Target audience: {brief.target_audience}."
        )
    else:
        structure_rule = f"- Ensure chronological progression from chapter 1 to chapter {num_chapters}."

    guardrail_rule = (
        "\n- VISUAL GUARDRAIL: Focus visual_keywords strictly on architecture, machinery, engineering, "
        "historical maps, manuscripts, hardware, or natural landscapes. Avoid suggesting women, "
        "musical instruments/concerts, alcohol, or nightlife."
        if brief.visual_guardrail_mode in ("halal_modest", "objects_only")
        else ""
    )

    prompt = f"""Create a structured documentary outline in JSON for the following brief:
- episode_id: {brief.episode_id}
- title: {brief.title}
- topic: {brief.topic}
- language: {brief.language}
- tone: {brief.tone}
- era_context: {brief.era_context}
- upload_target: {brief.upload_target}
- narrative_style: {"storytelling_4act" if storytelling else brief.narrative_style}
{hook_line}- total_target_words: {total_words}
- number_of_chapters: {num_chapters}

Return ONLY valid JSON matching this exact schema:
{{
  "episode_id": "{brief.episode_id}",
  "title": "{brief.title}",
  "total_target_words": {total_words},
  "chapters": [
    {{
      "chapter_number": 1,
      "title": "Short chapter title",
      "summary": "2-sentence chronological summary of what happens in this chapter",
      "target_words": {total_words // num_chapters},
      "visual_keywords": ["specific archival photo/footage query 1", "query 2", "query 3", "query 4"]
    }}
  ]
}}

Rules:
- Each chapter MUST have 3 to 5 specific, concrete `visual_keywords` suitable for searching Wikimedia Commons and Internet Archive Prelinger (e.g., "Saturn V rocket launchpad 1969", "NASA mission control room 1969").
- The sum of `target_words` across all chapters should approximately equal {total_words}.
{structure_rule}{guardrail_rule}"""
    if fact_block:
        prompt += f"\n\n{fact_block}"
    return prompt, total_words, num_chapters


def generate_outline(llm: LLMClient, brief: BriefConfig, fact_block: str = "") -> OutlineData:
    """Step 1: Generate structured outline.json from brief.json."""
    prompt, _, _ = build_outline_prompt(brief, fact_block=fact_block)

    raw_json = llm.generate(
        prompt=prompt,
        system_prompt="You are a documentary story architect. Output strictly valid JSON.",
        temperature=0.4,
        json_mode=True,
    )
    # Strip potential markdown fences around JSON
    raw_json = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_json.strip(), flags=re.IGNORECASE)
    data = json.loads(raw_json)
    return OutlineData.model_validate(data)


def build_narration_system_prompt(brief: BriefConfig, fact_block: str = "") -> str:
    """Build the system prompt for chapter narration based on narrative_style & TTS options."""
    storytelling = is_storytelling_4act(brief)
    sys_prompt = SYSTEM_PROMPT_STORYTELLING_4ACT if storytelling else SYSTEM_PROMPT_NARRATION
    if storytelling:
        sys_prompt = f"{sys_prompt}\n\n{_unit_system_directive(brief)}"
    if brief.custom_system_prompt:
        sys_prompt = f"{sys_prompt}\n\nADDITIONAL STYLE DIRECTION:\n{brief.custom_system_prompt.strip()}"
    if brief.forbidden_cliches:
        sys_prompt = f"{sys_prompt}\nALSO FORBIDDEN PHRASES: {', '.join(brief.forbidden_cliches)}"
    if fact_block:
        sys_prompt = f"{sys_prompt}\n\n{fact_block}"

    use_gemini_tts = brief.tts_provider == "gemini_tts"
    use_dialogue = use_gemini_tts and brief.tts_mode == "dialogue"
    use_vocal_tags = use_gemini_tts and brief.enable_vocal_tags

    if use_dialogue:
        sys_prompt += (
            "\n\nTWO-SPEAKER DOCUMENTARY FORMAT:\n"
            "Format every spoken line with 'Speaker 1: ' (Main Narrator) or 'Speaker 2: ' "
            "(archival quote, historical log, or second documentary voice). Alternate naturally. No markdown."
        )
    if use_vocal_tags:
        sys_prompt += (
            "\n\nVOCAL TAGS:\n"
            "Sparingly insert natural vocal tags (<short pause>, <long pause>, <breath>) where dramatic pacing fits."
        )
    return sys_prompt


def build_chapter_narration_prompt(
    brief: BriefConfig,
    ch: ChapterOutline,
    rolling_summary: str,
    total_chapters: int,
) -> str:
    """Build the user prompt for generating a single chapter's narration."""
    is_shorts = brief.canvas_format == "portrait" or brief.upload_target == "youtube_shorts"
    storytelling = is_storytelling_4act(brief)

    hook_directive = (
        f"- Opening Hook Angle (use in the very first sentence): {brief.hook_angle}\n"
        if (brief.hook_angle and ch.chapter_number == 1)
        else ""
    )
    shorts_directive = (
        "- SHORTS PACING: Open immediately with an arresting fact or question in the first 3 seconds. Keep every sentence punchy and concise.\n"
        "- SEAMLESS LOOP ENDING: End the final sentence so it bridges grammatically straight back into the opening word at 00:00. NO sign-off, NO 'subscribe', NO spoken CTA.\n"
        if is_shorts
        else ""
    )
    act_block = (
        f"\n{_act_directive_for_chapter(ch.chapter_number, total_chapters)}\n"
        if storytelling
        else ""
    )
    return f"""Write the voice-over narration for Chapter {ch.chapter_number} of "{brief.title}".
Language: {brief.language}
Tone: {brief.tone}
Era context: {brief.era_context}
Target audience: {brief.target_audience}
Previous chapters summary: {rolling_summary}

Current chapter focus:
- Title (DO NOT include this title in output): {ch.title}
- Summary: {ch.summary}
- Target word count: approximately {ch.target_words} words (stay within +/- 10%).
{hook_directive}{shorts_directive}{act_block}
Remember:
- Output ONLY pure spoken paragraphs. No headings, no markdown, no stage cues, no AI clichés.
- Connect smoothly from the previous chapter summary."""


def expand_chapter_narration(
    llm: LLMClient,
    brief: BriefConfig,
    ch: ChapterOutline,
    current_text: str,
    target_words: int,
    sys_prompt: str,
    preserve_vocal_tags: bool = False,
    preserve_speakers: bool = False,
) -> str:
    """Perform 1x substantive expansion pass for a chapter that fell short of long-form word budget."""
    cur_words = len(current_text.split())
    expand_prompt = f"""The following narration for Chapter {ch.chapter_number} ("{ch.title}") is currently {cur_words} words, which is too brief for a 12-15 minute engineering documentary.
Expand it to approximately {target_words} words by deepening:
1. Concrete mechanical details (how forces, pressures, clearances, or materials interact step-by-step),
2. Real-world engineering numbers, tolerances, and Imperial-first measurements (feet, miles, tons, mph, PSI, degrees Fahrenheit),
3. Real historical context or operational case-study specifics.
DO NOT add fluff, filler phrases, or repeat existing sentences. Maintain active voice and crisp spoken rhythm.
Output ONLY the complete expanded spoken paragraphs (no headings, no markdown):

{current_text}"""
    raw_expanded = llm.generate(
        prompt=expand_prompt,
        system_prompt=sys_prompt,
        temperature=0.6,
        json_mode=False,
    )
    return clean_narration_text(
        raw_expanded,
        preserve_vocal_tags=preserve_vocal_tags,
        preserve_speakers=preserve_speakers,
    )


def generate_chapters_narration(
    llm: LLMClient, brief: BriefConfig, outline: OutlineData, fact_block: str = ""
) -> str:
    """Step 2: Sequentially generate clean narration per chapter with rolling context."""
    chapter_texts: list[str] = []
    rolling_summary = "None yet (this is the opening chapter)."

    sys_prompt = build_narration_system_prompt(brief, fact_block=fact_block)
    all_banned = list(dict.fromkeys([*BANNED_CLICHES, *(c.lower().strip() for c in brief.forbidden_cliches if c.strip())]))
    use_gemini_tts = brief.tts_provider == "gemini_tts"
    use_dialogue = use_gemini_tts and brief.tts_mode == "dialogue"
    use_vocal_tags = use_gemini_tts and brief.enable_vocal_tags
    total_chapters = len(outline.chapters)

    for ch in outline.chapters:
        logger.info(
            "Generating narration for Chapter %d/%d: %s (~%d words)...",
            ch.chapter_number,
            total_chapters,
            ch.title,
            ch.target_words,
        )
        prompt = build_chapter_narration_prompt(brief, ch, rolling_summary, total_chapters)
        raw_text = llm.generate(
            prompt=prompt,
            system_prompt=sys_prompt,
            temperature=0.65,
            json_mode=False,
        )
        cleaned = clean_narration_text(
            raw_text,
            preserve_vocal_tags=use_vocal_tags,
            preserve_speakers=use_dialogue,
        )

        lowered = cleaned.lower()
        found_cliches = [c for c in all_banned if c in lowered]
        if found_cliches:
            logger.warning("Detected cliché phrases %s; requesting rewrite...", found_cliches)
            rewrite_prompt = (
                f"Rewrite the following documentary narration to remove these cliché phrases "
                f"{found_cliches}. Keep the same facts and ~{ch.target_words} words. "
                f"Output ONLY pure spoken paragraphs:\n\n{cleaned}"
            )
            cleaned = clean_narration_text(
                llm.generate(
                    prompt=rewrite_prompt,
                    system_prompt=sys_prompt,
                    temperature=0.5,
                    json_mode=False,
                ),
                preserve_vocal_tags=use_vocal_tags,
                preserve_speakers=use_dialogue,
            )

        chapter_texts.append(cleaned)
        rolling_summary = f"{rolling_summary} | Ch.{ch.chapter_number}: {ch.summary}"

    # 1x automatic expansion pass if long-form (>= 720s) script fell under 1,750 words
    eff_sec = _effective_duration_sec(brief)
    total_words = sum(len(t.split()) for t in chapter_texts)
    if (
        not (brief.canvas_format == "portrait" or brief.upload_target == "youtube_shorts")
        and eff_sec >= 720
        and total_words < MIN_LONGFORM_WORDS
        and total_words > 0
    ):
        logger.warning(
            "Long-form script word count %d < %d for target %ds; running 1x automatic expansion pass per Act...",
            total_words,
            MIN_LONGFORM_WORDS,
            eff_sec,
        )
        scale_factor = max(1.15, outline.total_target_words / max(1, total_words))
        expanded_chapters: list[str] = []
        for idx, ch in enumerate(outline.chapters):
            cur_txt = chapter_texts[idx]
            cur_w = len(cur_txt.split())
            desired_w = max(ch.target_words, int(round(cur_w * scale_factor)))
            if cur_w < desired_w:
                expanded = expand_chapter_narration(
                    llm,
                    brief,
                    ch,
                    cur_txt,
                    desired_w,
                    sys_prompt,
                    preserve_vocal_tags=use_vocal_tags,
                    preserve_speakers=use_dialogue,
                )
                if len(expanded.split()) > cur_w:
                    cur_txt = expanded
            expanded_chapters.append(cur_txt)
        chapter_texts = expanded_chapters

    # Separate chapters with triple newline so 00b can distinguish chapter pauses (1.2s) vs paragraph pauses (0.5s)
    # while keeping narasi.txt 100% free of markup or headers.
    return "\n\n\n".join(chapter_texts) + "\n"


def _write_editorial_outputs(episode_dir: Path, brief: BriefConfig, pkg: EditorialScriptPackage) -> None:
    """Persist editorial_script_package.json, outline.json, narasi.txt, and companion_short_script.json."""
    pkg_path = episode_dir / "editorial_script_package.json"
    outline_path = episode_dir / "outline.json"
    narasi_path = episode_dir / "narasi.txt"

    pkg_path.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")
    outline = editorial_package_to_outline(brief, pkg)
    outline_path.write_text(outline.model_dump_json(indent=2), encoding="utf-8")
    narration = editorial_package_to_narration(brief, pkg)
    narasi_path.write_text(narration, encoding="utf-8")
    if brief.upload_target == "youtube_main":
        work_dir = episode_dir / "work"
        work_dir.mkdir(parents=True, exist_ok=True)
        (work_dir / "companion_short_script.json").write_text(
            pkg.companion_short.model_dump_json(indent=2), encoding="utf-8"
        )
    logger.info(
        "Saved Scale & Mechanics package (%d chapters, %d words).",
        len(outline.chapters),
        len(narration.split()),
    )


def run(episode_dir: Path, force: bool = False, script_override: Optional[Path] = None) -> None:
    brief_path = episode_dir / "brief.json"
    outline_path = episode_dir / "outline.json"
    narasi_path = episode_dir / "narasi.txt"

    if not brief_path.exists():
        raise FileNotFoundError(f"brief.json not found at {brief_path}")

    brief = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))

    if script_override is not None:
        override_path = Path(script_override)
        if not override_path.exists():
            raise FileNotFoundError(f"Script override JSON not found: {override_path}")
        pkg = EditorialScriptPackage.model_validate_json(override_path.read_text(encoding="utf-8"))
        actual_long_words = sum(len(s.narration.split()) for s in pkg.long_form.segments)
        actual_short_words = sum(len(b.narration.split()) for b in pkg.companion_short.beats)
        pkg.long_form.total_words = actual_long_words
        pkg.long_form.estimated_duration_sec = max(1, round(actual_long_words / 2.45))
        pkg.companion_short.total_words = actual_short_words
        logger.info(
            "Loaded curated script override from %s (%d long words, %d short words; LLM bypassed).",
            override_path,
            actual_long_words,
            actual_short_words,
        )
        _write_editorial_outputs(episode_dir, brief, pkg)
        return

    if is_scale_mechanics_editorial(brief):
        pkg_path = episode_dir / "editorial_script_package.json"
        pkg_valid = False
        if pkg_path.exists() and not force:
            try:
                EditorialScriptPackage.model_validate_json(pkg_path.read_text(encoding="utf-8"))
                OutlineData.model_validate_json(outline_path.read_text(encoding="utf-8"))
                pkg_valid = narasi_path.exists() and narasi_path.stat().st_size > 0
            except Exception:
                pkg_valid = False

        if pkg_valid and not force:
            logger.info(
                "Idempotent skip: editorial_script_package.json, outline.json, and narasi.txt already exist."
            )
            return

        fact_block = ""
        if brief.enable_fact_grounding:
            facts = build_fact_grounding(brief, episode_dir, force=force)
            fact_block = format_fact_sheet_prompt_block(facts)

        llm = LLMClient()
        logger.info("Using LLM provider: %s (mode: scale_mechanics_editorial)", llm.provider)
        pkg = generate_scale_mechanics_package(llm, brief, fact_block=fact_block)
        _write_editorial_outputs(episode_dir, brief, pkg)
        return

    outline_valid = False
    if outline_path.exists() and not force:
        try:
            outline = OutlineData.model_validate_json(outline_path.read_text(encoding="utf-8"))
            outline_valid = True
        except Exception:
            outline_valid = False

    if outline_valid and narasi_path.exists() and narasi_path.stat().st_size > 0 and not force:
        logger.info("Idempotent skip: outline.json and narasi.txt already exist and are valid.")
        return

    fact_block = ""
    if brief.enable_fact_grounding:
        facts = build_fact_grounding(brief, episode_dir, force=force)
        fact_block = format_fact_sheet_prompt_block(facts)

    llm = LLMClient()
    logger.info("Using LLM provider: %s", llm.provider)

    if not outline_valid or force:
        logger.info("Step 1: Generating outline.json for %s...", brief.episode_id)
        outline = generate_outline(llm, brief, fact_block=fact_block)
        outline_path.write_text(outline.model_dump_json(indent=2), encoding="utf-8")
        logger.info("Saved outline.json (%d chapters).", len(outline.chapters))
    else:
        logger.info("Using existing valid outline.json.")

    if not narasi_path.exists() or narasi_path.stat().st_size == 0 or force:
        logger.info("Step 2: Generating narasi.txt...")
        narration = generate_chapters_narration(llm, brief, outline, fact_block=fact_block)
        narasi_path.write_text(narration, encoding="utf-8")
        word_count = len(narration.split())
        logger.info("Saved narasi.txt (%d words).", word_count)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate outline.json and narasi.txt from brief.json.")
    parser.add_argument("--episode", required=True, type=Path, help="Path to episode directory")
    parser.add_argument("--force", action="store_true", help="Overwrite existing outputs")
    parser.add_argument(
        "--script-override",
        default=None,
        type=Path,
        help="Optional path to curated editorial_script_package.json (bypasses LLM)",
    )
    args = parser.parse_args()

    run(
        args.episode.resolve(),
        force=args.force,
        script_override=args.script_override.resolve() if args.script_override else None,
    )


if __name__ == "__main__":
    main()
