"""Stage 00a: Generate outline.json and clean VO-ready narasi.txt from brief.json."""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.fact_grounder import build_fact_grounding, format_fact_sheet_prompt_block
from src.llm_client import LLMClient
from src.schemas import BriefConfig, OutlineData

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("00a_generate_script")

WORDS_PER_MINUTE = 140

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
]

SYSTEM_PROMPT_NARRATION = """You are a veteran investigative documentary writer (in the style of PBS Frontline, Nova, and classic archival documentaries).
Write crisp, factual, vivid spoken narration meant to be read aloud by a voice-over actor.

STRICT RULES:
1. Output ONLY pure spoken paragraphs. NO chapter titles, NO headings, NO markdown (#, *, **, _, `), NO bullet points, NO stage directions like [pause], [music], (dramatic pause), or "Narrator:".
2. NEVER use AI cliché phrases such as: "In the tapestry of...", "Let's delve into...", "It's not just X, it's Y", "embark on a journey", "testament to", "beacon of hope", "ever-evolving", "game-changer", "unlock the secrets", or "picture this".
3. Use concrete facts, dates, names, mechanisms, and clear cause-and-effect storytelling.
4. Keep sentences natural for spoken delivery—vary sentence length and avoid tongue-twisters.
5. Separate paragraphs with a single blank line."""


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


def generate_outline(llm: LLMClient, brief: BriefConfig, fact_block: str = "") -> OutlineData:
    """Step 1: Generate structured outline.json from brief.json."""
    is_shorts = brief.upload_target == "youtube_shorts"
    if is_shorts:
        total_words = max(95, min(125, round(brief.target_duration_minutes * WORDS_PER_MINUTE)))
        num_chapters = 1
    else:
        total_words = max(140, round(brief.target_duration_minutes * WORDS_PER_MINUTE))
        num_chapters = max(2, min(10, round(brief.target_duration_minutes / 2.0)))
        if brief.target_duration_minutes <= 2.5:
            num_chapters = 2

    hook_line = f"- hook_angle: {brief.hook_angle}\n" if brief.hook_angle else ""
    shorts_rule = (
        "- YOUTUBE SHORTS MODE: Use exactly 1 tight chapter (~95-125 words, <= 50 seconds). "
        "Start immediately with a sharp 3-second hook—NO slow introduction."
        if is_shorts
        else f"- Ensure chronological progression from chapter 1 to chapter {num_chapters}."
    )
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
{shorts_rule}{guardrail_rule}"""
    if fact_block:
        prompt += f"\n\n{fact_block}"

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


def generate_chapters_narration(
    llm: LLMClient, brief: BriefConfig, outline: OutlineData, fact_block: str = ""
) -> str:
    """Step 2: Sequentially generate clean narration per chapter with rolling context."""
    chapter_texts: list[str] = []
    rolling_summary = "None yet (this is the opening chapter)."

    sys_prompt = SYSTEM_PROMPT_NARRATION
    if brief.custom_system_prompt:
        sys_prompt = f"{sys_prompt}\n\nADDITIONAL STYLE DIRECTION:\n{brief.custom_system_prompt.strip()}"
    if brief.forbidden_cliches:
        sys_prompt = f"{sys_prompt}\nALSO FORBIDDEN PHRASES: {', '.join(brief.forbidden_cliches)}"
    if fact_block:
        sys_prompt = f"{sys_prompt}\n\n{fact_block}"

    all_banned = list(dict.fromkeys([*BANNED_CLICHES, *(c.lower().strip() for c in brief.forbidden_cliches if c.strip())]))
    is_shorts = brief.upload_target == "youtube_shorts"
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

    for ch in outline.chapters:
        logger.info(
            "Generating narration for Chapter %d/%d: %s (~%d words)...",
            ch.chapter_number,
            len(outline.chapters),
            ch.title,
            ch.target_words,
        )
        hook_directive = (
            f"- Opening Hook Angle (use in the very first sentence): {brief.hook_angle}\n"
            if (brief.hook_angle and ch.chapter_number == 1)
            else ""
        )
        shorts_directive = (
            "- SHORTS PACING: Open immediately with an arresting fact or question in the first 3 seconds. Keep every sentence punchy and concise.\n"
            + (
                "- RELATED VIDEO CTA: End the final sentence with a natural 1-sentence bridge to the full documentary via YouTube's Related Video button (e.g., 'Full breakdown is linked right below.'). NEVER say 'link in description' or 'link in comments'.\n"
                if brief.companion_of
                else ""
            )
            if is_shorts
            else ""
        )
        prompt = f"""Write the voice-over narration for Chapter {ch.chapter_number} of "{brief.title}".
Language: {brief.language}
Tone: {brief.tone}
Era context: {brief.era_context}
Previous chapters summary: {rolling_summary}

Current chapter focus:
- Title (DO NOT include this title in output): {ch.title}
- Summary: {ch.summary}
- Target word count: approximately {ch.target_words} words (stay within +/- 15%).
{hook_directive}{shorts_directive}
Remember:
- Output ONLY pure spoken paragraphs. No headings, no markdown, no stage cues, no AI clichés.
- Connect smoothly from the previous chapter summary."""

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

    # Separate chapters with triple newline so 00b can distinguish chapter pauses (1.2s) vs paragraph pauses (0.5s)
    # while keeping narasi.txt 100% free of markup or headers.
    return "\n\n\n".join(chapter_texts) + "\n"


def run(episode_dir: Path, force: bool = False) -> None:
    brief_path = episode_dir / "brief.json"
    outline_path = episode_dir / "outline.json"
    narasi_path = episode_dir / "narasi.txt"

    if not brief_path.exists():
        raise FileNotFoundError(f"brief.json not found at {brief_path}")

    brief = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))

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
    args = parser.parse_args()

    run(args.episode.resolve(), force=args.force)


if __name__ == "__main__":
    main()
