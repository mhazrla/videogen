"""Multi-Channel Brand Profiles & 1-Click Niche Presets (profiles/*.json)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROFILES_DIR = PROJECT_ROOT / "profiles"


class ChannelProfile(BaseModel):
    """Reusable channel brand configuration stored as profiles/<id>.json."""

    id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    font_preset: Optional[str] = Field(default=None)
    accent_color: str = Field(default="#F59E0B")
    motion_diagram_ratio: float = Field(default=0.55, ge=0.10, le=0.70)
    enable_motion_diagrams: bool = Field(default=True)
    vignette_intensity: float = Field(default=0.20, ge=0.0, le=0.50)
    ambience_style: str = Field(default="dark_doc_drone")
    objects_only: bool = Field(default=True)
    sources_enabled: list[str] = Field(
        default_factory=lambda: ["wikimedia", "wikimedia_video", "openverse", "pexels"]
    )
    watermark_logo: Optional[str] = Field(default=None)
    export_capcut_draft: bool = Field(default=True)
    color_grade_preset: str = Field(default="engineering_slate")
    enable_hero_parallax: bool = Field(default=True)
    subtitle_font: str = Field(default="Montserrat")
    subtitle_accent_color: str = Field(default="#F59E0B")
    subtitle_highlight_enabled: bool = Field(default=True)
    subtitle_bg_pill: bool = Field(default=True)
    capcut_include_subtitles: Optional[bool] = Field(default=None)
    subtitle_highlight_mode: Optional[str] = Field(default=None)
    tts_provider: Literal["edge_tts", "gemini_tts", "kokoro"] = Field(default="edge_tts")
    tts_voice: str = Field(default="blend:am_michael:0.70,am_fenrir:0.30")
    tts_speed: float = Field(default=0.96, ge=0.5, le=2.0)
    narrative_style: Literal["storytelling_4act", "explainer"] = Field(default="storytelling_4act")
    target_audience: str = Field(default="US")
    unit_system: Literal["imperial_first", "metric_first"] = Field(default="imperial_first")
    target_duration_sec: int = Field(default=840, ge=30, le=7200)


NICHE_ONE_CLICK_PRESETS: list[dict[str, Any]] = [
    {
        "id": "niche_mega_engineering",
        "name": "Mega-Engineering & Infrastruktur",
        "description": "Wikimedia + Wikimedia Video + Openverse + Pexels | Remotion ON | Objects Only ON",
        "sources_enabled": ["wikimedia", "wikimedia_video", "openverse", "pexels"],
        "enable_motion_diagrams": True,
        "motion_diagram_ratio": 0.55,
        "visual_guardrail_mode": "objects_only",
        "objects_only": True,
        "color_grade_preset": "engineering_slate",
        "audio_mode": "ambient_sfx",
        "ambience_style": "dark_doc_drone",
        "enable_hero_parallax": True,
    },
    {
        "id": "niche_science_astronomy",
        "name": "Sains & Astronomi",
        "description": "NASA + ESA + Wikimedia + Pexels | Remotion ON",
        "sources_enabled": ["nasa", "esa", "wikimedia", "pexels"],
        "enable_motion_diagrams": True,
        "motion_diagram_ratio": 0.30,
        "visual_guardrail_mode": "objects_only",
        "objects_only": True,
        "color_grade_preset": "engineering_slate",
        "audio_mode": "ambient_sfx",
        "ambience_style": "cosmic_sub_drone",
        "enable_hero_parallax": True,
    },
    {
        "id": "niche_history_archive",
        "name": "Sejarah & Arsip",
        "description": "Library of Congress + Wikimedia + Openverse + Smithsonian | Sepia/Film Look",
        "sources_enabled": ["loc", "wikimedia", "openverse", "smithsonian"],
        "enable_motion_diagrams": False,
        "motion_diagram_ratio": 0.20,
        "visual_guardrail_mode": "halal_modest",
        "objects_only": False,
        "color_grade_preset": "archival_film",
        "audio_mode": "ambient_sfx",
        "ambience_style": "archival_room_tone",
        "enable_hero_parallax": True,
    },
    {
        "id": "niche_nature_deep_ocean",
        "name": "Alam & Laut Dalam",
        "description": "Wikimedia + Pexels + Openverse | Ambience Ocean/Deep",
        "sources_enabled": ["wikimedia", "pexels", "openverse"],
        "enable_motion_diagrams": True,
        "motion_diagram_ratio": 0.22,
        "visual_guardrail_mode": "objects_only",
        "objects_only": True,
        "color_grade_preset": "documentary_warm",
        "audio_mode": "ambient_sfx",
        "ambience_style": "ocean_deep_drone",
        "enable_hero_parallax": True,
    },
    {
        "id": "niche_general_essay",
        "name": "Esai Umum / Dokumenter",
        "description": "Wikimedia + Pexels + Openverse + Custom Clips",
        "sources_enabled": ["wikimedia", "pexels", "openverse", "local_clips"],
        "enable_motion_diagrams": True,
        "motion_diagram_ratio": 0.25,
        "visual_guardrail_mode": "halal_modest",
        "objects_only": False,
        "color_grade_preset": "documentary_warm",
        "audio_mode": "ambient_sfx",
        "ambience_style": "dark_doc_drone",
        "enable_hero_parallax": True,
    },
]


def _slug(raw: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", (raw or "profile").strip().lower()).strip("_") or "profile"


def _ensure_default_profiles(profiles_dir: Path = PROFILES_DIR) -> None:
    profiles_dir.mkdir(parents=True, exist_ok=True)
    if any(profiles_dir.glob("*.json")):
        return
    default_p = ChannelProfile(
        id="mega_engineering_main",
        name="Mega-Engineering Documentary (Default)",
    )
    (profiles_dir / f"{default_p.id}.json").write_text(default_p.model_dump_json(indent=2), encoding="utf-8")


def list_profiles(profiles_dir: Path = PROFILES_DIR) -> list[dict[str, Any]]:
    _ensure_default_profiles(profiles_dir)
    items: list[dict[str, Any]] = []
    for p in sorted(profiles_dir.glob("*.json")):
        try:
            prof = ChannelProfile.model_validate_json(p.read_text(encoding="utf-8"))
            items.append(prof.model_dump())
        except Exception:
            continue
    return items


def get_profile(profile_id: str, profiles_dir: Path = PROFILES_DIR) -> dict[str, Any]:
    _ensure_default_profiles(profiles_dir)
    p = profiles_dir / f"{_slug(profile_id)}.json"
    if not p.exists():
        raise FileNotFoundError(f"Profile not found: {profile_id}")
    return ChannelProfile.model_validate_json(p.read_text(encoding="utf-8")).model_dump()


def save_profile(data: dict[str, Any], profiles_dir: Path = PROFILES_DIR) -> dict[str, Any]:
    profiles_dir.mkdir(parents=True, exist_ok=True)
    pid = _slug(str(data.get("id") or data.get("name") or "profile"))
    payload = {**data, "id": pid}
    prof = ChannelProfile.model_validate(payload)
    out_p = profiles_dir / f"{prof.id}.json"
    out_p.write_text(prof.model_dump_json(indent=2), encoding="utf-8")
    return prof.model_dump()


def duplicate_profile(
    profile_id: str,
    new_name: Optional[str] = None,
    profiles_dir: Path = PROFILES_DIR,
) -> dict[str, Any]:
    orig = get_profile(profile_id, profiles_dir=profiles_dir)
    copy_name = new_name or f"{orig['name']} (Copy)"
    copy_id = _slug(f"{orig['id']}_copy")
    counter = 2
    while (profiles_dir / f"{copy_id}.json").exists():
        copy_id = _slug(f"{orig['id']}_copy_{counter}")
        counter += 1
    orig["id"] = copy_id
    orig["name"] = copy_name
    return save_profile(orig, profiles_dir=profiles_dir)


def delete_profile(profile_id: str, profiles_dir: Path = PROFILES_DIR) -> bool:
    p = profiles_dir / f"{_slug(profile_id)}.json"
    if not p.exists():
        return False
    p.unlink()
    return True


def export_profile_json(profile_id: str, profiles_dir: Path = PROFILES_DIR) -> str:
    return json.dumps(get_profile(profile_id, profiles_dir=profiles_dir), indent=2)


def import_profile_json(raw_json: str, profiles_dir: Path = PROFILES_DIR) -> dict[str, Any]:
    data = json.loads(raw_json)
    if not isinstance(data, dict):
        raise ValueError("Imported profile JSON must be an object")
    return save_profile(data, profiles_dir=profiles_dir)


def list_niche_presets() -> list[dict[str, Any]]:
    return [dict(item) for item in NICHE_ONE_CLICK_PRESETS]
