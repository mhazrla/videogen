"""Hybrid Niche & Topic Research: Autocomplete, Seasonal Calendar, & Gemini Opportunity Scoring."""

from __future__ import annotations

import json
import logging
import re
import threading
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional

import requests

import studio.config as cfg
from src.llm_client import LLMClient

logger = logging.getLogger(__name__)
_HISTORY_LOCK = threading.Lock()
MAX_HISTORY_ITEMS = 40

HISTORICAL_CALENDAR: dict[int, list[dict[str, str]]] = {
    1: [
        {"month": "January", "theme": "Early Spaceflight & Apollo 1 Legacy (Jan 27, 1967)", "era": "1960s NASA Space Race"},
        {"month": "January", "theme": "Gold Rush Discovery at Sutter's Mill (Jan 24, 1848)", "era": "19th century American West"},
    ],
    2: [
        {"month": "February", "theme": "First American in Orbit: John Glenn & Friendship 7 (Feb 20, 1962)", "era": "1960s Mercury Program"},
        {"month": "February", "theme": "Antarctic Exploration & Endurance Expeditions", "era": "Early 20th century polar expeditions"},
    ],
    3: [
        {"month": "March", "theme": "First Human Spacewalk: Alexei Leonov (Mar 18, 1965)", "era": "1960s Soviet Space Program"},
        {"month": "March", "theme": "Telephone Patent & Early Telecommunications (Mar 7, 1876)", "era": "Late 19th century industrial"},
    ],
    4: [
        {"month": "April", "theme": "Titanic Maiden Voyage & Maritime Safety (Apr 15, 1912)", "era": "Edwardian 1910s maritime"},
        {"month": "April", "theme": "Apollo 13 Crisis & Mission Control Engineering (Apr 11-17, 1970)", "era": "1970s NASA Apollo"},
    ],
    5: [
        {"month": "May", "theme": "Transcontinental Railroad Golden Spike (May 10, 1869)", "era": "19th century American railroads"},
        {"month": "May", "theme": "Lindbergh Solo Transatlantic Flight (May 20, 1927)", "era": "1920s Golden Age of Aviation"},
    ],
    6: [
        {"month": "June", "theme": "D-Day Normandy Landings Logistics (Jun 6, 1944)", "era": "World War II 1940s"},
        {"month": "June", "theme": "ENIAC & Early Computing Milestones", "era": "1940s-1950s early computers"},
    ],
    7: [
        {"month": "July", "theme": "Apollo 11 Moon Landing & Human Computers (Jul 20, 1969)", "era": "1960s NASA Apollo 11"},
        {"month": "July", "theme": "Atomic Age & Trinity Test History (Jul 16, 1945)", "era": "1940s Manhattan Project"},
    ],
    8: [
        {"month": "August", "theme": "Voyager Golden Record Launch (Aug 20, 1977)", "era": "1970s NASA deep space"},
        {"month": "August", "theme": "Panama Canal Opening & Engineering (Aug 15, 1914)", "era": "1910s civil engineering"},
    ],
    9: [
        {"month": "September", "theme": "End of WWII & Post-War Industrial Boom (Sep 2, 1945)", "era": "1940s-1950s post-war"},
        {"month": "September", "theme": "First Transatlantic Telegraph & Cable Laying", "era": "19th century Victorian tech"},
    ],
    10: [
        {"month": "October", "theme": "Sputnik 1 & Dawn of the Space Age (Oct 4, 1957)", "era": "1950s Cold War Space Race"},
        {"month": "October", "theme": "Wall Street Crash of 1929 (Oct 29, 1929)", "era": "1920s-1930s Great Depression"},
    ],
    11: [
        {"month": "November", "theme": "Fall of the Berlin Wall (Nov 9, 1989)", "era": "1980s Cold War Europe"},
        {"month": "November", "theme": "Discovery of Tutankhamun's Tomb (Nov 4, 1922)", "era": "1920s Egyptology"},
    ],
    12: [
        {"month": "December", "theme": "Wright Brothers First Powered Flight (Dec 17, 1903)", "era": "1900s early aviation"},
        {"month": "December", "theme": "Apollo 8 Earthrise & Lunar Orbit (Dec 24, 1968)", "era": "1960s NASA Apollo"},
    ],
}


def _history_path() -> Path:
    return cfg.DATA_DIR / "trends_history.json"


def _strip_json_fences(raw: str) -> str:
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip(), flags=re.IGNORECASE)


def parse_youtube_autocomplete(payload: Any) -> list[str]:
    """Parse Firefox/YouTube suggest JSON array: [query, [suggestions...]]."""
    if isinstance(payload, list) and len(payload) >= 2 and isinstance(payload[1], list):
        return [str(s).strip() for s in payload[1] if str(s).strip()]
    return []


def fetch_autocomplete_suggestions(seed: str, lang: str = "en") -> list[str]:
    """Fetch public YouTube autocomplete suggestions with safe timeout and offline fallback."""
    clean_seed = (seed or "").strip()
    if not clean_seed:
        return []

    queries = [clean_seed]
    if lang.lower().startswith("id"):
        queries.append(f"{clean_seed} sejarah")
        queries.append(f"{clean_seed} dokumenter")
    else:
        queries.append(f"{clean_seed} documentary")
        queries.append(f"{clean_seed} history")

    suggestions: list[str] = []
    seen: set[str] = set()
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) DocuStudio/1.0"}

    for q in queries:
        try:
            resp = requests.get(
                "https://suggestqueries.google.com/complete/search",
                params={"client": "firefox", "ds": "yt", "hl": lang, "q": q},
                headers=headers,
                timeout=4.0,
            )
            resp.raise_for_status()
            parsed = parse_youtube_autocomplete(resp.json())
            for item in parsed:
                low = item.lower()
                if low not in seen:
                    seen.add(low)
                    suggestions.append(item)
        except Exception as exc:
            logger.debug("Autocomplete fetch skipped for %r: %s", q, exc)
    return suggestions[:18]


def get_upcoming_seasonal_hooks(
    ref_date: Optional[date] = None, months_ahead: int = 3
) -> list[dict[str, str]]:
    """Return historical/seasonal hooks for the next 1-3 months."""
    today = ref_date or date.today()
    hooks: list[dict[str, str]] = []
    for offset in range(1, max(1, months_ahead) + 1):
        month_num = ((today.month - 1 + offset) % 12) + 1
        hooks.extend(HISTORICAL_CALENDAR.get(month_num, []))
    return hooks


def list_trends_history() -> list[dict[str, Any]]:
    with _HISTORY_LOCK:
        path = _history_path()
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []


def _save_history_item(entry: dict[str, Any]) -> None:
    with _HISTORY_LOCK:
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
        items = items[:MAX_HISTORY_ITEMS]
        path.write_text(json.dumps(items, indent=2), encoding="utf-8")


def delete_trend_history_item(item_id: str) -> bool:
    with _HISTORY_LOCK:
        path = _history_path()
        if not path.exists():
            return False
        try:
            items = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return False
        new_items = [it for it in items if it.get("id") != item_id]
        if len(new_items) == len(items):
            return False
        path.write_text(json.dumps(new_items, indent=2), encoding="utf-8")
        return True


def run_trend_research(
    seed: str,
    lang: str = "en",
    target: str = "youtube_main",
    competitor_notes: str = "",
    job_ctx: Any = None,
    llm_client: Optional[LLMClient] = None,
) -> dict[str, Any]:
    """Run hybrid niche/topic discovery and score ideas with Gemini."""
    clean_seed = (seed or "").strip()
    if not clean_seed:
        raise ValueError("Seed keyword cannot be empty.")

    if job_ctx:
        job_ctx.log(f"Mengumpulkan sinyal autocomplete YouTube untuk '{clean_seed}' ({lang})...")
        job_ctx.set_progress(15)
    autocomplete = fetch_autocomplete_suggestions(clean_seed, lang=lang)

    if job_ctx:
        job_ctx.log(f"Memuat kalender momentum sejarah 1-3 bulan ke depan ({len(autocomplete)} sinyal autocomplete)...")
        job_ctx.set_progress(30)
    seasonal = get_upcoming_seasonal_hooks(months_ahead=3)

    target_instruction = {
        "youtube_main": "Focus on long-form documentary ideas (10-18 minutes) for youtube_main.",
        "youtube_shorts": "Focus on high-retention vertical documentary ideas (45-58 seconds, ~0.8 min) for youtube_shorts.",
        "both": "Provide a balanced mix of youtube_main (10-18 min) and youtube_shorts (0.8 min) ideas.",
    }.get(target, "Focus on youtube_main.")

    prompt = f"""You are a Documentary YouTube Strategist & Archival Producer.
Generate 5 high-opportunity documentary topic ideas based on:
- Seed Topic: {clean_seed}
- Language: {lang}
- Upload Target Preference: {target} ({target_instruction})
- YouTube Autocomplete Signals: {json.dumps(autocomplete)}
- Upcoming Historical/Seasonal Hooks (next 1-3 months): {json.dumps(seasonal)}
- Optional Competitor / Studio Notes: {competitor_notes.strip() or "None"}

Return ONLY valid JSON with this exact structure:
{{
  "ideas": [
    {{
      "title": "Compelling documentary title",
      "topic": "2-sentence angle and narrative arc",
      "ctr_score": 88,
      "archive_score": 92,
      "copyright_risk": "low",
      "recommended_target": "youtube_main",
      "recommended_duration_minutes": 12.0,
      "hook_angle": "Opening 3-second hook idea",
      "era_context": "Specific historical era and visual setting",
      "search_era_keywords": ["keyword 1", "keyword 2", "keyword 3"],
      "reasoning": "Why this scores well for CTR and Wikimedia/Prelinger public domain availability"
    }}
  ]
}}

Rules:
- Score `archive_score` (1-100) honestly based on whether Wikimedia Commons photos and Internet Archive Prelinger 1920s-1980s footage exist for that topic.
- `copyright_risk` must be "low", "medium", or "high".
- `recommended_target` must be "youtube_main" or "youtube_shorts".
- If `recommended_target` is "youtube_shorts", set `recommended_duration_minutes` between 0.75 and 0.9."""

    if job_ctx:
        job_ctx.log("Menghubungi Gemini Pool untuk Opportunity & Archive Scoring...")
        job_ctx.set_progress(55)

    client = llm_client or LLMClient()
    raw_json = client.generate(
        prompt=prompt,
        system_prompt="You are a YouTube documentary strategist. Output strictly valid JSON.",
        temperature=0.5,
        json_mode=True,
    )
    parsed = json.loads(_strip_json_fences(raw_json))
    ideas = parsed.get("ideas", [])
    if not isinstance(ideas, list) or not ideas:
        raise RuntimeError("LLM returned no topic ideas.")

    record: dict[str, Any] = {
        "id": uuid.uuid4().hex[:10],
        "type": "research",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "seed": clean_seed,
        "lang": lang,
        "target": target,
        "autocomplete_signals": autocomplete,
        "seasonal_hooks": seasonal,
        "ideas": ideas,
    }
    _save_history_item(record)

    if job_ctx:
        job_ctx.log(f"Selesai: {len(ideas)} ide topik tersimpan ke trends_history.json.")
        job_ctx.set_progress(100)
    return record


def run_niche_check(
    niche: str,
    lang: str = "en",
    job_ctx: Any = None,
    llm_client: Optional[LLMClient] = None,
) -> dict[str, Any]:
    """Deep-dive feasibility & archive-availability analysis for a specific niche."""
    clean_niche = (niche or "").strip()
    if not clean_niche:
        raise ValueError("Niche query cannot be empty.")

    if job_ctx:
        job_ctx.log(f"Mengumpulkan sinyal pencarian untuk niche '{clean_niche}'...")
        job_ctx.set_progress(25)
    autocomplete = fetch_autocomplete_suggestions(clean_niche, lang=lang)

    prompt = f"""Analyze the following YouTube documentary niche for a zero-subscription public-domain archival pipeline (Wikimedia Commons + Internet Archive Prelinger):
- Niche: {clean_niche}
- Language: {lang}
- Autocomplete Signals: {json.dumps(autocomplete)}

Return ONLY valid JSON matching this schema:
{{
  "niche": "{clean_niche}",
  "overall_score": 84,
  "archive_strength": "strong",
  "copyright_risk": "low",
  "recommended_target": "youtube_main",
  "competition_gap": "2-sentence analysis of underserved angles",
  "archive_assessment": "2-sentence assessment of Wikimedia Commons & Prelinger footage availability",
  "episode_angles": [
    {{
      "title": "Episode title",
      "topic": "Episode angle",
      "recommended_target": "youtube_main",
      "recommended_duration_minutes": 14.0,
      "hook_angle": "Opening hook",
      "era_context": "Era & visual setting",
      "search_era_keywords": ["kw1", "kw2", "kw3"]
    }}
  ]
}}"""

    if job_ctx:
        job_ctx.log("Menganalisa kelayakan niche & kekuatan arsip via Gemini...")
        job_ctx.set_progress(60)

    client = llm_client or LLMClient()
    raw_json = client.generate(
        prompt=prompt,
        system_prompt="You are a YouTube documentary niche analyst. Output strictly valid JSON.",
        temperature=0.45,
        json_mode=True,
    )
    analysis = json.loads(_strip_json_fences(raw_json))

    record: dict[str, Any] = {
        "id": uuid.uuid4().hex[:10],
        "type": "niche_check",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "niche": clean_niche,
        "lang": lang,
        "autocomplete_signals": autocomplete,
        "analysis": analysis,
    }
    _save_history_item(record)

    if job_ctx:
        job_ctx.log("Niche check selesai dan tersimpan ke riwayat.")
        job_ctx.set_progress(100)
    return record
