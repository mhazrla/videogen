"""Studio configuration, settings persistence, and masked multi-key Gemini storage."""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
GEMINI_KEYS_PATH = DATA_DIR / "gemini_keys.json"
STUDIO_SETTINGS_PATH = DATA_DIR / "studio_settings.json"
JOBS_PATH = DATA_DIR / "jobs.json"

_LOCK = threading.Lock()

DEFAULT_SETTINGS: dict[str, Any] = {
    "routing_mode": "priority_failover",  # "priority_failover" | "round_robin"
    "primary_model": "gemini-3.5-flash-lite",
    "fallback_models": ["gemini-2.0-flash", "gemini-2.5-flash"],
    "gemini_tts_model": os.getenv("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts"),
    "cooldown_seconds": 60,
    "theme": "dark",
}

GEMINI_VOICES_FEMALE: tuple[str, ...] = (
    "Zephyr", "Kore", "Leda", "Aoede", "Callirrhoe", "Autonoe", "Despina",
    "Erinome", "Laomedeia", "Achernar", "Gacrux", "Pulcherrima", "Vindemiatrix", "Sulafat",
)
GEMINI_VOICES_MALE: tuple[str, ...] = (
    "Puck", "Charon", "Fenrir", "Orus", "Enceladus", "Iapetus", "Umbriel", "Algieba",
    "Algenib", "Rasalgethi", "Alnilam", "Schedar", "Achird", "Zubenelgenubi", "Sadachbia", "Sadaltager",
)
GEMINI_VOICES_ALL: list[dict[str, str]] = [
    *[{"id": v, "label": f"{v} (Female)", "gender": "female"} for v in GEMINI_VOICES_FEMALE],
    *[{"id": v, "label": f"{v} (Male)", "gender": "male"} for v in GEMINI_VOICES_MALE],
]
GEMINI_VOCAL_TAGS: list[str] = [
    "<short pause>", "<long pause>", "<breath>", "<chuckle>", "<sigh>", "<gasp>", "<laugh>", "|mhm|", "|yeah|"
]
TTS_STYLE_PRESETS: list[dict[str, str]] = [
    {"id": "1960s_doc", "label": "1960s Documentary", "style": "Calm, authoritative 1960s archival documentary narrator, measured pacing"},
    {"id": "dramatic_shorts", "label": "Dramatic Shorts Hook", "style": "Urgent, gripping investigative storytelling with crisp pauses"},
    {"id": "warm_story", "label": "Warm Storytelling", "style": "Warm, reflective historical storyteller, natural conversational cadence"},
]


def ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def mask_api_key(key: str) -> str:
    """Return a safely masked representation of an API key."""
    s = (key or "").strip()
    if len(s) <= 8:
        return "****"
    return f"{s[:4]}...{s[-4:]}"


def load_settings() -> dict[str, Any]:
    load_dotenv()
    with _LOCK:
        ensure_data_dir()
        base = dict(DEFAULT_SETTINGS)
        env_tts = os.getenv("GEMINI_TTS_MODEL", "").strip()
        if env_tts:
            base["gemini_tts_model"] = env_tts
        if not STUDIO_SETTINGS_PATH.exists():
            return base
        try:
            data = json.loads(STUDIO_SETTINGS_PATH.read_text(encoding="utf-8"))
            base.update(data)
            return base
        except Exception:
            return base


def save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        ensure_data_dir()
        current = dict(DEFAULT_SETTINGS)
        if STUDIO_SETTINGS_PATH.exists():
            try:
                current.update(json.loads(STUDIO_SETTINGS_PATH.read_text(encoding="utf-8")))
            except Exception:
                pass
        for k in ("routing_mode", "primary_model", "fallback_models", "gemini_tts_model", "cooldown_seconds", "theme"):
            if k in updates:
                current[k] = updates[k]
        STUDIO_SETTINGS_PATH.write_text(json.dumps(current, indent=2), encoding="utf-8")
        return current


def _load_keys_raw() -> list[dict[str, Any]]:
    ensure_data_dir()
    if not GEMINI_KEYS_PATH.exists():
        return []
    try:
        data = json.loads(GEMINI_KEYS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_keys_raw(keys: list[dict[str, Any]]) -> None:
    ensure_data_dir()
    GEMINI_KEYS_PATH.write_text(json.dumps(keys, indent=2), encoding="utf-8")


def list_keys(masked: bool = True) -> list[dict[str, Any]]:
    with _LOCK:
        keys = _load_keys_raw()
        result: list[dict[str, Any]] = []
        for item in sorted(keys, key=lambda x: (int(x.get("priority", 10)), x.get("created_at", ""))):
            entry = dict(item)
            if masked:
                entry["api_key_masked"] = mask_api_key(entry.pop("api_key", ""))
            result.append(entry)
        return result


def get_raw_enabled_keys() -> list[dict[str, Any]]:
    """Internal helper returning enabled keys with raw api_key. Never expose via HTTP."""
    with _LOCK:
        keys = _load_keys_raw()
        enabled = [dict(k) for k in keys if k.get("enabled", True) and k.get("api_key")]
        enabled.sort(key=lambda x: (int(x.get("priority", 10)), x.get("created_at", "")))
        return enabled


def get_raw_key_by_id(key_id: str) -> dict[str, Any] | None:
    with _LOCK:
        for k in _load_keys_raw():
            if k.get("id") == key_id:
                return dict(k)
        return None


def add_key(
    label: str,
    api_key: str,
    priority: int = 10,
    enabled: bool = True,
    model: str = "",
) -> dict[str, Any]:
    clean_key = (api_key or "").strip()
    if not clean_key:
        raise ValueError("API key cannot be empty.")
    clean_label = (label or "").strip() or "Gemini Key"
    clean_model = (model or "").strip()

    with _LOCK:
        keys = _load_keys_raw()
        new_entry = {
            "id": uuid.uuid4().hex[:12],
            "label": clean_label,
            "api_key": clean_key,
            "priority": int(priority),
            "enabled": bool(enabled),
            "model": clean_model,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        keys.append(new_entry)
        _save_keys_raw(keys)
        out = dict(new_entry)
        out["api_key_masked"] = mask_api_key(out.pop("api_key"))
        return out


def update_key(key_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
    with _LOCK:
        keys = _load_keys_raw()
        for idx, item in enumerate(keys):
            if item.get("id") == key_id:
                if "label" in updates and str(updates["label"]).strip():
                    item["label"] = str(updates["label"]).strip()
                if "priority" in updates:
                    item["priority"] = int(updates["priority"])
                if "enabled" in updates:
                    item["enabled"] = bool(updates["enabled"])
                if "api_key" in updates and str(updates["api_key"]).strip():
                    item["api_key"] = str(updates["api_key"]).strip()
                if "model" in updates:
                    item["model"] = str(updates["model"] or "").strip()
                keys[idx] = item
                _save_keys_raw(keys)
                out = dict(item)
                out["api_key_masked"] = mask_api_key(out.pop("api_key", ""))
                return out
        return None


def delete_key(key_id: str) -> bool:
    with _LOCK:
        keys = _load_keys_raw()
        new_keys = [k for k in keys if k.get("id") != key_id]
        if len(new_keys) == len(keys):
            return False
        _save_keys_raw(new_keys)
        return True
