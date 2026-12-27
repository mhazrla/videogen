"""Auto-planner for Companion YouTube Shorts derived from a Main Landscape Documentary."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Optional

from src.llm_client import LLMClient
from src.schemas import BriefConfig

logger = logging.getLogger(__name__)


def _extract_episode_prefix(episode_id: str) -> str:
    """Extract a short prefix such as 'ep02' from an episode_id."""
    clean = (episode_id or "").strip()
    m = re.match(r"^(ep\d+)", clean, flags=re.IGNORECASE)
    if m:
        return m.group(1).lower()
    head = clean.split("_", 1)[0]
    head = re.sub(r"[^a-z0-9]", "", head.lower())[:12]
    return head or "ep"


def _slugify(text: str, max_len: int = 24) -> str:
    """Create a filesystem-safe lowercase underscore slug."""
    slug = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    return slug[:max_len].strip("_") or "angle"


def _strip_json_fences(raw: str) -> str:
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip(), flags=re.IGNORECASE)


def _read_main_script_text(main_episode_dir: Path) -> Optional[str]:
    """Read verified main script text if available on disk."""
    candidates = [
        main_episode_dir / "narasi.txt",
        main_episode_dir / "work" / "narasi.txt",
        main_episode_dir / "work" / "script.json",
    ]
    for path in candidates:
        if path.exists() and path.is_file():
            try:
                text = path.read_text(encoding="utf-8").strip()
                if text:
                    return text[:6000]
            except Exception:
                continue
    return None


def _deterministic_fallback_angles(main_brief: BriefConfig, count: int) -> list[dict[str, Any]]:
    """Produce deterministic distinct Shorts angles when LLM is offline or unavailable."""
    base_kws = list(main_brief.search_era_keywords or [main_brief.topic])
    angles: list[dict[str, Any]] = [
        {
            "slug": "core_paradox",
            "title": f"{main_brief.title}: The Impossible Engineering Paradox",
            "topic": (
                f"45-second vertical breakdown of the core mechanical paradox behind {main_brief.title} "
                f"({main_brief.topic[:140]}), ending with a curiosity bridge to the full documentary."
            ),
            "hook_angle": f"How did engineers pull off {main_brief.title} without modern computers?",
            "search_era_keywords": base_kws[:4],
        },
        {
            "slug": "hidden_detail",
            "title": f"{main_brief.title}: The Overlooked Failure Point",
            "topic": (
                f"45-second vertical deep dive into an unexpected structural detail or near-failure in "
                f"{main_brief.title} ({main_brief.topic[:140]}), distinct from the main mechanism."
            ),
            "hook_angle": f"Almost nobody notices the hidden flaw inside {main_brief.title}.",
            "search_era_keywords": base_kws[:4],
        },
    ]
    return angles[: max(0, min(2, count))]


def _parse_llm_angles(raw: str, count: int) -> list[dict[str, Any]]:
    """Parse JSON response from LLM into normalized angle dicts."""
    parsed = json.loads(_strip_json_fences(raw))
    items = parsed.get("shorts", parsed) if isinstance(parsed, dict) else parsed
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for item in items[:count]:
        if isinstance(item, dict) and (item.get("title") or item.get("topic")):
            out.append(item)
    return out


def plan_companion_shorts(
    main_brief: BriefConfig,
    count: int = 1,
    main_script_text: Optional[str] = None,
    llm_client: Optional[LLMClient] = None,
) -> list[BriefConfig]:
    """Design 1-2 distinct Companion YouTube Shorts BriefConfigs for a Main episode."""
    eff_count = max(0, min(2, int(count or 0)))
    if eff_count == 0 or main_brief.upload_target != "youtube_main":
        return []

    angles: list[dict[str, Any]] = []
    fallback = _deterministic_fallback_angles(main_brief, eff_count)

    script_block = (
        f"\nVERIFIED MAIN SCRIPT EXCERPT (stay 100% consistent with these facts/numbers):\n"
        f'"""\n{main_script_text[:4500]}\n"""\n'
        if main_script_text
        else ""
    )

    prompt = f"""Design {eff_count} distinct 45-second YouTube Shorts companion angle(s) for this main documentary:
- Main Episode ID: {main_brief.episode_id}
- Main Title: {main_brief.title}
- Main Topic: {main_brief.topic}
- Language: {main_brief.language}
- Era Context: {main_brief.era_context}
{script_block}
Rules:
- Short #1 must focus on the CORE MECHANICAL PARADOX that triggers maximum curiosity toward the full documentary.
- Short #2 (if requested) must focus on a DIFFERENT unexpected detail, myth, or near-failure (never repeat Short #1).
- Each Short must be tight enough for ~45 seconds (95-125 spoken words) and leave viewers wanting the full breakdown.

Return ONLY valid JSON:
{{
  "shorts": [
    {{
      "slug": "short_2_to_3_word_slug",
      "title": "Punchy Short title",
      "topic": "Focused 1-2 sentence documentary Short topic",
      "hook_angle": "Sharp 3-second opening hook sentence",
      "search_era_keywords": ["keyword 1", "keyword 2", "keyword 3"]
    }}
  ]
}}"""

    try:
        client = llm_client or LLMClient()
        raw = client.generate(
            prompt=prompt,
            system_prompt=(
                "You are a documentary YouTube Shorts strategist. "
                "Output strictly valid JSON without markdown fences."
            ),
            temperature=0.4,
            json_mode=True,
        )
        angles = _parse_llm_angles(raw, eff_count)
    except Exception as exc:
        logger.warning("Companion planner LLM fallback activated: %s", exc)
        angles = []

    # Pad with deterministic fallback if LLM failed or returned fewer angles than requested
    for idx in range(len(angles), eff_count):
        angles.append(fallback[idx])

    prefix = _extract_episode_prefix(main_brief.episode_id)
    planned: list[BriefConfig] = []
    used_slugs: set[str] = set()

    for idx, angle in enumerate(angles[:eff_count], start=1):
        raw_slug = str(angle.get("slug") or angle.get("title") or fallback[idx - 1]["slug"])
        slug = _slugify(raw_slug, max_len=24)
        if slug in used_slugs:
            slug = _slugify(f"{slug}_{idx}", max_len=24)
        used_slugs.add(slug)

        short_ep_id = f"{prefix}_short0{idx}_{slug}"
        short_title = str(angle.get("title") or fallback[idx - 1]["title"]).strip()
        short_topic = str(angle.get("topic") or fallback[idx - 1]["topic"]).strip()
        if len(short_topic) < 5:
            short_topic = fallback[idx - 1]["topic"]

        kws = angle.get("search_era_keywords")
        if not isinstance(kws, list) or not kws:
            kws = list(main_brief.search_era_keywords)
        else:
            kws = [str(k).strip() for k in kws if str(k).strip()] or list(main_brief.search_era_keywords)

        short_brief = BriefConfig(
            episode_id=short_ep_id,
            title=short_title,
            topic=short_topic,
            target_duration_minutes=0.75,
            language=main_brief.language,
            voice=main_brief.voice,
            tone=main_brief.tone,
            era_context=main_brief.era_context,
            search_era_keywords=kws,
            bgm_mood=main_brief.bgm_mood,
            include_subtitles=True,
            canvas_format="portrait",
            upload_target="youtube_shorts",
            style_preset_id=main_brief.style_preset_id,
            custom_system_prompt=main_brief.custom_system_prompt,
            hook_angle=str(angle.get("hook_angle") or fallback[idx - 1]["hook_angle"]).strip(),
            forbidden_cliches=list(main_brief.forbidden_cliches),
            bgm_track=main_brief.bgm_track,
            font_preset=main_brief.font_preset,
            sources_enabled=list(main_brief.sources_enabled),
            burn_subtitles=True,
            include_end_credits=False,
            tts_provider=main_brief.tts_provider,
            tts_mode=main_brief.tts_mode,
            tts_style=main_brief.tts_style,
            speaker_voices=dict(main_brief.speaker_voices),
            enable_vocal_tags=main_brief.enable_vocal_tags,
            tts_fallback_edge=main_brief.tts_fallback_edge,
            visual_guardrail_mode=main_brief.visual_guardrail_mode,
            negative_visual_prompts=list(main_brief.negative_visual_prompts),
            guardrail_sensitivity=main_brief.guardrail_sensitivity,
            audio_mode=main_brief.audio_mode,
            ambient_track=main_brief.ambient_track,
            show_archive_badge=main_brief.show_archive_badge,
            show_chapter_lower_third=False,
            chapter_transition_style="none",
            color_grade_preset=main_brief.color_grade_preset,
            enable_hook_pacing=True,
            enable_stat_callouts=main_brief.enable_stat_callouts,
            enable_auto_sfx=main_brief.enable_auto_sfx,
            enable_room_tone_fallback=main_brief.enable_room_tone_fallback,
            prevent_pillarbox=main_brief.prevent_pillarbox,
            max_aspect_distortion=main_brief.max_aspect_distortion,
            enable_fact_grounding=main_brief.enable_fact_grounding,
            enable_vision_qc=main_brief.enable_vision_qc,
            vision_qc_max_retries=main_brief.vision_qc_max_retries,
            companion_of=main_brief.episode_id,
            portrait_framing="smart_crop_pan",
            enable_motion_diagrams=False,
            motion_diagram_ratio=main_brief.motion_diagram_ratio,
            auto_companion_shorts=0,
        )
        planned.append(short_brief)

    return planned


def create_companion_short_folders(
    main_episode_dir: Path,
    count: int = 1,
    llm_client: Optional[LLMClient] = None,
) -> list[Path]:
    """Create companion Short episode folders and brief.json without overwriting existing ones."""
    main_dir = Path(main_episode_dir).resolve()
    brief_path = main_dir / "brief.json"
    if not brief_path.exists():
        raise FileNotFoundError(f"brief.json not found in {main_dir}")

    main_brief = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))
    if main_brief.upload_target != "youtube_main":
        raise ValueError("Companion Shorts can only be spawned from a youtube_main episode.")

    main_script_text = _read_main_script_text(main_dir)
    short_briefs = plan_companion_shorts(
        main_brief=main_brief,
        count=count,
        main_script_text=main_script_text,
        llm_client=llm_client,
    )

    created: list[Path] = []
    episodes_root = main_dir.parent
    for sb in short_briefs:
        short_dir = episodes_root / sb.episode_id
        short_brief_path = short_dir / "brief.json"
        if short_brief_path.exists():
            logger.info("Skipping existing companion Short brief: %s", short_brief_path)
            continue
        short_dir.mkdir(parents=True, exist_ok=True)
        short_brief_path.write_text(sb.model_dump_json(indent=2), encoding="utf-8")
        created.append(short_dir)
        logger.info("Created companion Short brief: %s", short_brief_path)

    return created
