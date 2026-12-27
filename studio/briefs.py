"""Brief & Prompt Studio: Presets, Style Analyzer, Brief Generator, Voice Preview, & Thumbnail Prompts."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import edge_tts

import studio.config as cfg
from src.llm_client import LLMClient
from src.schemas import BriefConfig

logger = logging.getLogger(__name__)
_LOCK = threading.Lock()

AVAILABLE_VOICES: list[dict[str, str]] = [
    {"id": "en-US-AndrewNeural", "label": "Andrew (US Male, Documentary)", "lang": "en"},
    {"id": "en-US-ChristopherNeural", "label": "Christopher (US Male, Authoritative)", "lang": "en"},
    {"id": "en-US-AriaNeural", "label": "Aria (US Female, Clear)", "lang": "en"},
    {"id": "en-GB-RyanNeural", "label": "Ryan (UK Male, Editorial)", "lang": "en"},
    {"id": "id-ID-ArdiNeural", "label": "Ardi (ID Pria, Narator)", "lang": "id"},
    {"id": "id-ID-GadisNeural", "label": "Gadis (ID Wanita, Narator)", "lang": "id"},
]

BUILTIN_PRESETS: list[dict[str, Any]] = [
    {
        "id": "nostalgia_1960s_us",
        "name": "1960s US Archival Nostalgia",
        "builtin": True,
        "language": "en",
        "voice": "en-US-AndrewNeural",
        "upload_target": "youtube_main",
        "canvas_format": "landscape",
        "target_duration_minutes": 12.0,
        "tone": "warm, reflective mid-century documentary",
        "custom_system_prompt": "Evoke mid-century American engineering and everyday life using concrete sensory details, archival dates, and calm measured pacing.",
        "forbidden_cliches": ["back in the good old days", "in the tapestry of", "simpler times"],
        "burn_subtitles": False,
        "include_end_credits": True,
    },
    {
        "id": "space_archive_doc",
        "name": "Space & Cold War Investigative",
        "builtin": True,
        "language": "en",
        "voice": "en-US-ChristopherNeural",
        "upload_target": "youtube_main",
        "canvas_format": "landscape",
        "target_duration_minutes": 15.0,
        "tone": "serious, investigative aerospace documentary",
        "custom_system_prompt": "Focus on technical precision, telemetry numbers, mission stakes, and human decision-making under pressure.",
        "forbidden_cliches": ["giant leap for mankind cliche", "to boldly go", "let's delve into"],
        "burn_subtitles": False,
        "include_end_credits": True,
    },
    {
        "id": "mystery_folklore_id",
        "name": "Misteri Sejarah & Arsip (ID)",
        "builtin": True,
        "language": "id",
        "voice": "id-ID-ArdiNeural",
        "upload_target": "youtube_main",
        "canvas_format": "landscape",
        "target_duration_minutes": 12.0,
        "tone": "serius, investigatif, dokumenter sejarah Nusantara",
        "custom_system_prompt": "Gunakan Bahasa Indonesia baku yang mengalir alami untuk sulih suara dokumenter. Hindari kata klise seperti 'tak dapat dipungkiri' atau 'mari kita telusuri'.",
        "forbidden_cliches": ["tak dapat dipungkiri", "mari kita telusuri", "di era modern ini"],
        "burn_subtitles": False,
        "include_end_credits": True,
    },
    {
        "id": "shorts_micro_history",
        "name": "Shorts Micro-History (9:16)",
        "builtin": True,
        "language": "en",
        "voice": "en-US-AndrewNeural",
        "upload_target": "youtube_shorts",
        "canvas_format": "portrait",
        "target_duration_minutes": 0.85,
        "tone": "punchy, high-retention 60-second archival story",
        "custom_system_prompt": "Start immediately with a surprising factual hook in the very first sentence. Keep sentences short, vivid, and under 135 words total.",
        "forbidden_cliches": ["did you know that", "in today's video", "wait until the end"],
        "burn_subtitles": True,
        "include_end_credits": False,
    },
    {
        "id": "shorts_mega_engineering",
        "name": "Shorts Mega-Engineering (9:16)",
        "builtin": True,
        "language": "en",
        "voice": "en-US-AndrewNeural",
        "upload_target": "youtube_shorts",
        "canvas_format": "portrait",
        "target_duration_minutes": 0.75,
        "tone": "punchy, authoritative engineering documentary",
        "custom_system_prompt": "Start immediately with a sharp factual hook in the first 3 seconds. Focus strictly on engineering feats, machinery, and scale. Keep under 125 words.",
        "forbidden_cliches": ["did you know that", "in today's video", "wait until the end", "link in description", "link in comments"],
        "burn_subtitles": True,
        "include_end_credits": False,
        "visual_guardrail_mode": "objects_only",
        "guardrail_sensitivity": "strict",
        "audio_mode": "ambient_sfx",
        "speaker_voices": {"Speaker 1": "Charon", "Speaker 2": "Orus"},
        "show_archive_badge": False,
        "show_chapter_lower_third": False,
        "chapter_transition_style": "none",
        "color_grade_preset": "engineering_slate",
        "portrait_framing": "smart_crop_pan",
        "enable_hook_pacing": True,
        "enable_stat_callouts": True,
        "enable_auto_sfx": True,
        "sources_enabled": ["wikimedia", "wikimedia_video", "pexels"],
        "enable_fact_grounding": True,
        "enable_vision_qc": True,
        "enable_motion_diagrams": True,
        "motion_diagram_ratio": 0.45,
    },
    {
        "id": "halal_mega_engineering",
        "name": "Halal Mega-Engineering (Voice Only)",
        "builtin": True,
        "language": "en",
        "voice": "en-US-AndrewNeural",
        "upload_target": "youtube_main",
        "canvas_format": "landscape",
        "target_duration_minutes": 12.0,
        "tone": "authoritative, technical, engineering documentary",
        "custom_system_prompt": "Focus strictly on engineering feats, machinery, architecture, blueprints, and historical logistics.",
        "forbidden_cliches": ["in the tapestry of", "let's delve into"],
        "burn_subtitles": False,
        "include_end_credits": False,
        "visual_guardrail_mode": "halal_modest",
        "guardrail_sensitivity": "strict",
        "audio_mode": "ambient_sfx",
        "speaker_voices": {"Speaker 1": "Charon", "Speaker 2": "Orus"},
        "show_archive_badge": False,
        "show_chapter_lower_third": False,
        "chapter_transition_style": "clean_title_card",
        "color_grade_preset": "engineering_slate",
        "enable_hook_pacing": True,
        "enable_stat_callouts": True,
        "enable_auto_sfx": True,
        "sources_enabled": ["wikimedia", "wikimedia_video", "pexels"],
        "enable_fact_grounding": True,
        "enable_vision_qc": True,
        "enable_motion_diagrams": True,
        "motion_diagram_ratio": 0.55,
    },
    {
        "id": "halal_islamic_science",
        "name": "Halal Islamic Golden Age & Science (Objects Only)",
        "builtin": True,
        "language": "en",
        "voice": "en-US-ChristopherNeural",
        "upload_target": "youtube_main",
        "canvas_format": "landscape",
        "target_duration_minutes": 12.0,
        "tone": "scholarly, respectful historical documentary",
        "custom_system_prompt": "Focus exclusively on manuscripts, astrolabes, architecture, maps, and scientific discoveries.",
        "forbidden_cliches": ["in the tapestry of", "let's delve into"],
        "burn_subtitles": False,
        "include_end_credits": False,
        "visual_guardrail_mode": "objects_only",
        "guardrail_sensitivity": "strict",
        "audio_mode": "ambient_sfx",
        "speaker_voices": {"Speaker 1": "Orus", "Speaker 2": "Alnilam"},
        "show_archive_badge": False,
        "show_chapter_lower_third": False,
        "chapter_transition_style": "clean_title_card",
        "color_grade_preset": "documentary_warm",
        "enable_hook_pacing": True,
        "enable_stat_callouts": True,
        "enable_auto_sfx": True,
        "sources_enabled": ["wikimedia", "wikimedia_video", "pexels"],
        "enable_fact_grounding": True,
        "enable_vision_qc": True,
    },
    {
        "id": "scale_mechanics_editorial",
        "name": "Scale & Mechanics Editorial (6–7m + Short Package)",
        "builtin": True,
        "language": "en",
        "voice": "en-US-AndrewNeural",
        "upload_target": "youtube_main",
        "canvas_format": "landscape",
        "target_duration_minutes": 6.5,
        "narrative_style": "scale_mechanics_editorial",
        "target_audience": "US",
        "unit_system": "imperial_first",
        "tone": "sharp, curious friend explaining unbelievable engineering over coffee",
        "burn_subtitles": False,
        "include_end_credits": False,
        "visual_guardrail_mode": "objects_only",
        "guardrail_sensitivity": "strict",
        "audio_mode": "ambient_sfx",
        "show_archive_badge": False,
        "show_chapter_lower_third": False,
        "chapter_transition_style": "clean_title_card",
        "color_grade_preset": "engineering_slate",
        "enable_hook_pacing": True,
        "enable_stat_callouts": True,
        "enable_auto_sfx": True,
        "enable_fact_grounding": True,
        "enable_vision_qc": True,
        "enable_motion_diagrams": False,
        "sources_enabled": ["wikimedia", "wikimedia_video", "openverse", "pixabay"],
    },
]


def _presets_path() -> Path:
    return cfg.DATA_DIR / "brief_presets.json"


def _history_path() -> Path:
    return cfg.DATA_DIR / "brief_history.json"


def _voice_previews_dir() -> Path:
    return cfg.DATA_DIR / "voice_previews"


def _episodes_dir() -> Path:
    return cfg.PROJECT_ROOT / "episodes"


def _strip_json_fences(raw: str) -> str:
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip(), flags=re.IGNORECASE)


def slugify_episode_id(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", (text or "episode").lower()).strip("_")
    return slug[:40] or f"ep_{uuid.uuid4().hex[:6]}"


def resolve_sources_for_topic(title: str, topic: str, era_context: str) -> list[str]:
    """Select clean archival/stock sources automatically based on topic domain & era."""
    hay = f"{title or ''} {topic or ''} {era_context or ''}".lower()
    sources = ["wikimedia", "wikimedia_video", "openverse", "loc", "pexels"]

    if re.search(
        r"\b(nasa|apollo|saturn\s*v|rocket|spacecraft|space\s+race|aerospace|lunar|shuttle|orbit|astronaut|gemini\s+program|mercury\s+program|esa|hubble|webb|astronomy|cosmos|planet)\b",
        hay,
    ):
        sources.extend(["nasa", "esa"])

    if re.search(
        r"\b(military|naval|navy|aircraft\s+carrier|battleship|submarine|us\s+army\s+corps|army\s+corps\s+of\s+engineers|pentagon|air\s+force|warship|destroyer)\b",
        hay,
    ):
        sources.append("dvids")

    has_us_domain = bool(
        re.search(
            r"\b(usa|u\.s\.|u\.s\.a\.|united\s+states|american|hoover\s+dam|golden\s+gate|tennessee\s+valley|tva|interstate|grand\s+coulee|manhattan|new\s+york|california|detroit|chicago|panama\s+canal)\b",
            hay,
        )
    )
    has_midcentury_era = bool(
        re.search(r"\b(19[2-6]\d|197[0-5]|19[2-7]0s|hoover\s+dam|golden\s+gate|tennessee\s+valley|interstate)\b", hay)
    )
    if has_us_domain and has_midcentury_era:
        sources.append("prelinger")

    return sources


def resolve_target_defaults(
    upload_target: str,
    canvas_format: Optional[str] = None,
    target_duration_minutes: Optional[float] = None,
    target_duration_sec: Optional[int] = None,
    burn_subtitles: Optional[bool] = None,
    include_end_credits: Optional[bool] = None,
) -> dict[str, Any]:
    """Resolve smart defaults for YouTube Main vs YouTube Shorts while allowing manual overrides."""
    is_shorts = upload_target == "youtube_shorts"
    if target_duration_minutes is not None:
        eff_min = float(target_duration_minutes)
        eff_sec = int(round(eff_min * 60.0))
    elif target_duration_sec is not None:
        eff_sec = int(target_duration_sec)
        eff_min = round(eff_sec / 60.0, 4)
    else:
        eff_min = 0.85 if is_shorts else 14.0
        eff_sec = 50 if is_shorts else 840
    return {
        "upload_target": "youtube_shorts" if is_shorts else "youtube_main",
        "canvas_format": canvas_format or ("portrait" if is_shorts else "landscape"),
        "target_duration_minutes": eff_min,
        "target_duration_sec": eff_sec,
        "burn_subtitles": bool(burn_subtitles if burn_subtitles is not None else is_shorts),
        "include_end_credits": bool(
            include_end_credits if include_end_credits is not None else (not is_shorts)
        ),
    }


def list_presets() -> list[dict[str, Any]]:
    custom: list[dict[str, Any]] = []
    with _LOCK:
        path = _presets_path()
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    custom = loaded
            except Exception:
                custom = []
    return [*BUILTIN_PRESETS, *custom]


def get_preset(preset_id: Optional[str]) -> Optional[dict[str, Any]]:
    if not preset_id:
        return None
    for p in list_presets():
        if p.get("id") == preset_id:
            return p
    return None


def save_custom_preset(data: dict[str, Any]) -> dict[str, Any]:
    name = str(data.get("name", "")).strip()
    if not name:
        raise ValueError("Preset name is required.")
    pid = str(data.get("id") or slugify_episode_id(name)).strip()
    if any(b["id"] == pid for b in BUILTIN_PRESETS):
        pid = f"{pid}_{uuid.uuid4().hex[:4]}"

    preset = {
        "id": pid,
        "name": name,
        "builtin": False,
        "language": str(data.get("language", "en")),
        "voice": str(data.get("voice", "en-US-AndrewNeural")),
        "upload_target": str(data.get("upload_target", "youtube_main")),
        "canvas_format": str(data.get("canvas_format", "landscape")),
        "target_duration_minutes": float(data.get("target_duration_minutes", 12.0)),
        "tone": str(data.get("tone", "serious documentary")),
        "custom_system_prompt": str(data.get("custom_system_prompt", "")),
        "forbidden_cliches": list(data.get("forbidden_cliches", [])),
        "burn_subtitles": bool(data.get("burn_subtitles", False)),
        "include_end_credits": bool(data.get("include_end_credits", True)),
    }

    with _LOCK:
        cfg.ensure_data_dir()
        path = _presets_path()
        items: list[dict[str, Any]] = []
        if path.exists():
            try:
                items = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                items = []
        items = [it for it in items if it.get("id") != pid]
        items.append(preset)
        path.write_text(json.dumps(items, indent=2), encoding="utf-8")
    return preset


def delete_custom_preset(preset_id: str) -> bool:
    if any(b["id"] == preset_id for b in BUILTIN_PRESETS):
        raise ValueError("Cannot delete built-in preset.")
    with _LOCK:
        path = _presets_path()
        if not path.exists():
            return False
        items = json.loads(path.read_text(encoding="utf-8"))
        new_items = [it for it in items if it.get("id") != preset_id]
        if len(new_items) == len(items):
            return False
        path.write_text(json.dumps(new_items, indent=2), encoding="utf-8")
        return True


def analyze_reference_style(
    transcript_sample: str,
    llm_client: Optional[LLMClient] = None,
) -> dict[str, Any]:
    """Analyze a reference transcript and extract reusable documentary style instructions."""
    clean = (transcript_sample or "").strip()
    if len(clean) < 30:
        raise ValueError("Transcript sample must be at least 30 characters.")

    prompt = f"""Analyze the writing style of this documentary narration sample and extract a reusable style template:
\"\"\"{clean[:3500]}\"\"\"

Return ONLY valid JSON:
{{
  "suggested_name": "Short preset name",
  "tone": "3-6 word tone description",
  "hook_pattern": "How the narrator opens or hooks attention",
  "pacing_notes": "Sentence length and rhythm observations",
  "custom_system_prompt": "Actionable 2-3 sentence system prompt to replicate this voice without copying text",
  "forbidden_cliches": ["phrase 1", "phrase 2", "phrase 3"]
}}"""

    client = llm_client or LLMClient()
    raw = client.generate(
        prompt=prompt,
        system_prompt="You are a documentary script editor. Output strictly valid JSON.",
        temperature=0.35,
        json_mode=True,
    )
    return json.loads(_strip_json_fences(raw))


def _append_brief_history(entry: dict[str, Any]) -> None:
    with _LOCK:
        cfg.ensure_data_dir()
        path = _history_path()
        items: list[dict[str, Any]] = []
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    items = loaded
            except Exception:
                items = []
        items.insert(0, entry)
        path.write_text(json.dumps(items[:40], indent=2), encoding="utf-8")


def list_brief_history() -> list[dict[str, Any]]:
    with _LOCK:
        path = _history_path()
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []


def generate_brief(
    topic: str,
    episode_id: Optional[str] = None,
    title: Optional[str] = None,
    lang: Optional[str] = None,
    upload_target: str = "youtube_main",
    canvas_format: Optional[str] = None,
    target_duration_minutes: Optional[float] = None,
    target_duration_sec: Optional[int] = None,
    narrative_style: Optional[str] = None,
    target_audience: Optional[str] = None,
    unit_system: Optional[str] = None,
    voice: Optional[str] = None,
    style_preset_id: Optional[str] = None,
    hook_angle: Optional[str] = None,
    era_context: Optional[str] = None,
    search_era_keywords: Optional[list[str]] = None,
    custom_system_prompt: Optional[str] = None,
    forbidden_cliches: Optional[list[str]] = None,
    burn_subtitles: Optional[bool] = None,
    include_end_credits: Optional[bool] = None,
    sources_enabled: Optional[list[str]] = None,
    tts_provider: str = "edge_tts",
    tts_mode: str = "single",
    tts_style: Optional[str] = None,
    speaker_voices: Optional[dict[str, str]] = None,
    enable_vocal_tags: bool = False,
    tts_fallback_edge: bool = True,
    visual_guardrail_mode: Optional[str] = None,
    negative_visual_prompts: Optional[list[str]] = None,
    guardrail_sensitivity: Optional[str] = None,
    audio_mode: Optional[str] = None,
    ambient_track: Optional[str] = None,
    show_archive_badge: Optional[bool] = None,
    show_chapter_lower_third: Optional[bool] = None,
    chapter_transition_style: Optional[str] = None,
    color_grade_preset: Optional[str] = None,
    color_grade: Optional[str] = None,
    enable_hook_pacing: Optional[bool] = None,
    enable_stat_callouts: Optional[bool] = None,
    enable_auto_sfx: Optional[bool] = None,
    enable_room_tone_fallback: Optional[bool] = None,
    enable_fact_grounding: Optional[bool] = None,
    enable_vision_qc: Optional[bool] = None,
    vision_qc_max_retries: Optional[int] = None,
    companion_of: Optional[str] = None,
    portrait_framing: Optional[str] = None,
    enable_motion_diagrams: Optional[bool] = None,
    motion_diagram_ratio: Optional[float] = None,
    auto_companion_shorts: int = 0,
    auto_select_sources: Optional[bool] = None,
    create_episode: bool = True,
    llm_client: Optional[LLMClient] = None,
) -> dict[str, Any]:
    """Generate a validated BriefConfig (enriching metadata via Gemini if needed) and optionally create episode folder."""
    clean_topic = (topic or "").strip()
    if len(clean_topic) < 5:
        raise ValueError("Topic must be at least 5 characters.")

    preset = get_preset(style_preset_id)
    eff_target = upload_target or (preset.get("upload_target") if preset else "youtube_main")
    resolved = resolve_target_defaults(
        upload_target=eff_target,
        canvas_format=canvas_format or (preset.get("canvas_format") if preset else None),
        target_duration_minutes=(
            target_duration_minutes
            if target_duration_minutes is not None
            else (preset.get("target_duration_minutes") if preset else None)
        ),
        target_duration_sec=(
            target_duration_sec
            if target_duration_sec is not None
            else (preset.get("target_duration_sec") if preset else None)
        ),
        burn_subtitles=burn_subtitles if burn_subtitles is not None else (preset.get("burn_subtitles") if preset else None),
        include_end_credits=(
            include_end_credits
            if include_end_credits is not None
            else (preset.get("include_end_credits") if preset else None)
        ),
    )

    eff_lang = lang or (preset.get("language") if preset else "en")
    eff_voice = voice or (preset.get("voice") if preset else ("id-ID-ArdiNeural" if eff_lang == "id" else "en-US-AndrewNeural"))
    eff_tone = preset.get("tone") if preset else "serious, investigative documentary"
    eff_sys_prompt = custom_system_prompt if custom_system_prompt is not None else (preset.get("custom_system_prompt") if preset else None)
    eff_cliches = forbidden_cliches if forbidden_cliches is not None else (preset.get("forbidden_cliches", []) if preset else [])
    eff_guardrail = visual_guardrail_mode or (preset.get("visual_guardrail_mode") if preset else None) or "off"
    eff_sens = guardrail_sensitivity or (preset.get("guardrail_sensitivity") if preset else None) or "standard"
    eff_audio_mode = audio_mode or (preset.get("audio_mode") if preset else None) or "bgm"
    eff_spk_voices = speaker_voices or (preset.get("speaker_voices") if preset else None) or {"Speaker 1": "Charon", "Speaker 2": "Leda"}
    eff_show_badge = show_archive_badge if show_archive_badge is not None else (preset.get("show_archive_badge", True) if preset else True)
    eff_show_lower = show_chapter_lower_third if show_chapter_lower_third is not None else (preset.get("show_chapter_lower_third", True) if preset else True)
    eff_ch_style = chapter_transition_style or (preset.get("chapter_transition_style") if preset else None) or "lower_third"
    eff_grade = color_grade_preset or color_grade or (preset.get("color_grade_preset") if preset else None) or "none"
    eff_hook_pacing = enable_hook_pacing if enable_hook_pacing is not None else bool(preset.get("enable_hook_pacing", False) if preset else False)
    eff_stat_callouts = enable_stat_callouts if enable_stat_callouts is not None else bool(preset.get("enable_stat_callouts", False) if preset else False)
    eff_auto_sfx = enable_auto_sfx if enable_auto_sfx is not None else bool(preset.get("enable_auto_sfx", False) if preset else False)
    eff_room_tone = enable_room_tone_fallback if enable_room_tone_fallback is not None else bool(preset.get("enable_room_tone_fallback", True) if preset else True)

    # Enrich title, era_context, search_era_keywords, hook_angle via Gemini if not all provided
    if not title or not era_context or not search_era_keywords:
        prompt = f"""Create documentary brief metadata in JSON for:
- Topic: {clean_topic}
- Language: {eff_lang}
- Upload Target: {resolved['upload_target']}
- Existing Title (keep if non-empty): {title or ""}

Return ONLY valid JSON:
{{
  "title": "Compelling documentary title",
  "era_context": "Historical era & visual environment (e.g. 1960s NASA Cape Kennedy)",
  "search_era_keywords": ["archival query 1", "archival query 2", "archival query 3", "archival query 4"],
  "hook_angle": "Sharp 1-sentence opening hook"
}}"""
        client = llm_client or LLMClient()
        raw = client.generate(
            prompt=prompt,
            system_prompt="You are a documentary producer. Output strictly valid JSON.",
            temperature=0.45,
            json_mode=True,
        )
        enriched = json.loads(_strip_json_fences(raw))
        title = title or enriched.get("title") or clean_topic[:60]
        era_context = era_context or enriched.get("era_context") or clean_topic
        search_era_keywords = search_era_keywords or enriched.get("search_era_keywords") or [clean_topic]
        hook_angle = hook_angle or enriched.get("hook_angle")

    eff_auto_shorts = (
        max(0, min(2, int(auto_companion_shorts or 0)))
        if resolved["upload_target"] == "youtube_main"
        else 0
    )

    eff_auto_sources = (
        bool(auto_select_sources)
        if auto_select_sources is not None
        else bool((preset or {}).get("auto_select_sources", True))
    )
    if sources_enabled is not None and auto_select_sources is None:
        eff_sources = list(sources_enabled)
    elif eff_auto_sources:
        eff_sources = resolve_sources_for_topic(title or "", clean_topic, era_context or "")
    elif sources_enabled is not None:
        eff_sources = list(sources_enabled)
    else:
        eff_sources = list((preset or {}).get("sources_enabled") or ["wikimedia", "wikimedia_video", "pexels"])

    eff_narrative_style = narrative_style or (preset.get("narrative_style") if preset else None) or (
        "explainer" if resolved["upload_target"] == "youtube_shorts" else "storytelling_4act"
    )
    eff_target_audience = target_audience or (preset.get("target_audience") if preset else None) or "US"
    eff_unit_system = unit_system or (preset.get("unit_system") if preset else None) or "imperial_first"

    ep_id = slugify_episode_id(episode_id or title or clean_topic)
    brief = BriefConfig(
        episode_id=ep_id,
        title=title,
        topic=clean_topic,
        target_duration_minutes=resolved["target_duration_minutes"],
        target_duration_sec=resolved["target_duration_sec"],
        narrative_style=eff_narrative_style,
        target_audience=eff_target_audience,
        unit_system=eff_unit_system,
        language=eff_lang,
        voice=eff_voice,
        tone=eff_tone,
        era_context=era_context,
        search_era_keywords=list(search_era_keywords),
        canvas_format=resolved["canvas_format"],
        upload_target=resolved["upload_target"],
        style_preset_id=style_preset_id,
        custom_system_prompt=eff_sys_prompt,
        hook_angle=hook_angle,
        forbidden_cliches=eff_cliches,
        sources_enabled=eff_sources,
        auto_select_sources=eff_auto_sources,
        burn_subtitles=resolved["burn_subtitles"],
        include_end_credits=resolved["include_end_credits"],
        tts_provider=tts_provider,
        tts_mode=tts_mode,
        tts_style=tts_style,
        speaker_voices=eff_spk_voices,
        enable_vocal_tags=enable_vocal_tags,
        tts_fallback_edge=tts_fallback_edge,
        visual_guardrail_mode=eff_guardrail,
        negative_visual_prompts=negative_visual_prompts or [],
        guardrail_sensitivity=eff_sens,
        audio_mode=eff_audio_mode,
        ambient_track=ambient_track,
        show_archive_badge=eff_show_badge,
        show_chapter_lower_third=eff_show_lower,
        chapter_transition_style=eff_ch_style,
        color_grade_preset=eff_grade,
        enable_hook_pacing=eff_hook_pacing,
        enable_stat_callouts=eff_stat_callouts,
        enable_auto_sfx=eff_auto_sfx,
        enable_room_tone_fallback=eff_room_tone,
        enable_fact_grounding=(
            enable_fact_grounding
            if enable_fact_grounding is not None
            else bool((preset or {}).get("enable_fact_grounding", False))
        ),
        enable_vision_qc=(
            enable_vision_qc
            if enable_vision_qc is not None
            else bool((preset or {}).get("enable_vision_qc", False))
        ),
        vision_qc_max_retries=(
            vision_qc_max_retries
            if vision_qc_max_retries is not None
            else int((preset or {}).get("vision_qc_max_retries", 1))
        ),
        companion_of=companion_of or None,
        portrait_framing=portrait_framing or (preset or {}).get("portrait_framing", "smart_crop_pan"),
        enable_motion_diagrams=(
            enable_motion_diagrams
            if enable_motion_diagrams is not None
            else bool((preset or {}).get("enable_motion_diagrams", False))
        ),
        motion_diagram_ratio=max(
            0.10,
            min(
                0.45,
                float(motion_diagram_ratio)
                if motion_diagram_ratio is not None
                else float((preset or {}).get("motion_diagram_ratio", 0.25)),
            ),
        ),
        auto_companion_shorts=eff_auto_shorts,
    )

    brief_path: Optional[Path] = None
    companion_dirs: list[Path] = []
    if create_episode:
        ep_dir = _episodes_dir() / brief.episode_id
        ep_dir.mkdir(parents=True, exist_ok=True)
        brief_path = ep_dir / "brief.json"
        brief_path.write_text(brief.model_dump_json(indent=2), encoding="utf-8")
        if eff_auto_shorts > 0:
            from src.companion_planner import create_companion_short_folders

            companion_dirs = create_companion_short_folders(
                main_episode_dir=ep_dir,
                count=eff_auto_shorts,
                llm_client=llm_client,
            )

    result = {
        "brief": brief.model_dump(),
        "episode_dir": str(brief_path.parent) if brief_path else None,
        "brief_path": str(brief_path) if brief_path else None,
        "companion_episode_dirs": [str(p) for p in companion_dirs],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _append_brief_history(result)
    return result


def generate_thumbnail_prompts(
    topic: str,
    title: str = "",
    canvas_format: str = "landscape",
    style_notes: str = "",
    count: int = 4,
    llm_client: Optional[LLMClient] = None,
) -> dict[str, Any]:
    """Generate thumbnail/cover prompts compatible with Google Flow AI / image generators."""
    aspect = "9:16 vertical cover" if canvas_format == "portrait" else "16:9 cinematic thumbnail"
    prompt = f"""Generate {count} high-CTR archival documentary {aspect} image prompts for:
- Title: {title or topic}
- Topic: {topic}
- Visual Style Notes: {style_notes or "Dramatic archival photography lighting, high contrast, authentic historical mood, no text clutter"}

Return ONLY valid JSON:
{{
  "prompts": [
    {{
      "variant": 1,
      "concept": "Short concept label",
      "prompt": "Detailed visual generation prompt specifying subject, lighting, era-authentic lens/film look, composition, and negative space",
      "aspect_ratio": "{'9:16' if canvas_format == 'portrait' else '16:9'}"
    }}
  ]
}}"""
    client = llm_client or LLMClient()
    raw = client.generate(
        prompt=prompt,
        system_prompt="You are a YouTube documentary thumbnail art director. Output strictly valid JSON.",
        temperature=0.6,
        json_mode=True,
    )
    parsed = json.loads(_strip_json_fences(raw))
    prompts = parsed.get("prompts", [])
    txt_export = "\n\n".join(
        f"[{p.get('variant', i+1)}] {p.get('concept', '')} ({p.get('aspect_ratio', '')})\n{p.get('prompt', '')}"
        for i, p in enumerate(prompts)
    )
    flow_json = {
        "aspect_ratio": "9:16" if canvas_format == "portrait" else "16:9",
        "prompts": [p.get("prompt", "") for p in prompts if p.get("prompt")],
    }
    return {
        "aspect_ratio": flow_json["aspect_ratio"],
        "prompts": prompts,
        "txt_export": txt_export,
        "flow_json": flow_json,
    }


async def _synth_preview(text: str, voice: str, out_mp3: Path) -> None:
    await edge_tts.Communicate(text=text, voice=voice).save(str(out_mp3))


def generate_voice_preview(
    voice: str,
    lang: str = "en",
    provider: str = "edge_tts",
    tts_style: Optional[str] = None,
) -> Path:
    """Render and cache a short 3-5s voice sample in data/voice_previews/ (MP3 or WAV)."""
    out_dir = _voice_previews_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    sample = (
        "Pada Juli 1969, ruang kendali misi menghadapi alarm kritis beberapa detik sebelum pendaratan."
        if lang.lower().startswith("id") or voice.startswith("id-")
        else "In July 1969, mission control faced a critical computer alarm seconds before lunar touchdown."
    )

    if provider == "gemini_tts":
        from studio.gemini_pool import get_pool, pcm_to_wav_bytes

        style_tag = re.sub(r"[^a-zA-Z0-9]", "", (tts_style or "")[:16]) or "default"
        safe_voice = re.sub(r"[^a-zA-Z0-9_-]", "_", voice)
        out_wav = out_dir / f"gemini_{safe_voice}_{style_tag}.wav"
        if out_wav.exists() and out_wav.stat().st_size > 1000:
            return out_wav
        pcm = get_pool().generate_tts_pcm(
            text=sample,
            voice_name=voice,
            tts_mode="single",
            tts_style=tts_style,
        )
        out_wav.write_bytes(pcm_to_wav_bytes(pcm, sample_rate=24000))
        return out_wav

    safe_voice = re.sub(r"[^a-zA-Z0-9_-]", "_", voice)
    out_mp3 = out_dir / f"{safe_voice}.mp3"
    if out_mp3.exists() and out_mp3.stat().st_size > 1000:
        return out_mp3
    asyncio.run(_synth_preview(sample, voice, out_mp3))
    return out_mp3


def list_episodes() -> list[dict[str, Any]]:
    ep_root = _episodes_dir()
    if not ep_root.exists():
        return []
    items: list[dict[str, Any]] = []
    for d in sorted(ep_root.iterdir()):
        brief_file = d / "brief.json"
        if not d.is_dir() or not brief_file.exists():
            continue
        try:
            brief = BriefConfig.model_validate_json(brief_file.read_text(encoding="utf-8"))
            items.append(
                {
                    "episode_id": brief.episode_id,
                    "title": brief.title,
                    "upload_target": brief.upload_target,
                    "canvas_format": brief.canvas_format,
                    "companion_of": brief.companion_of,
                    "target_duration_minutes": brief.target_duration_minutes,
                    "has_narasi": (d / "narasi.txt").exists(),
                    "has_vo": (d / "vo.wav").exists(),
                    "has_visual_plan": (d / "visual_plan.json").exists(),
                    "has_final_video": (d / "final_output.mp4").exists(),
                }
            )
        except Exception as exc:
            logger.warning("Skipping invalid brief in %s: %s", d.name, exc)
    return items
