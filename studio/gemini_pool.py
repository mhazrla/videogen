"""Multi-Gemini API Key Pool with Priority Failover, Round-Robin, Cooldown, & Model Fallback."""

from __future__ import annotations

import base64
import io
import logging
import os
import re
import threading
import time
import wave
from typing import Any, Callable, Optional

import requests
from dotenv import load_dotenv
from google import genai
from google.genai import types

from studio.config import (
    get_raw_enabled_keys,
    get_raw_key_by_id,
    list_keys,
    load_settings,
)

logger = logging.getLogger(__name__)
DEFAULT_COOLDOWN_SEC = 60


def pcm_to_wav_bytes(
    pcm_bytes: bytes,
    sample_rate: int = 24000,
    channels: int = 1,
    sample_width: int = 2,
) -> bytes:
    """Wrap raw 24kHz 16-bit signed LE mono PCM bytes into a valid WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sample_width)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def _classify_error(exc: Exception) -> str:
    msg = str(exc).lower()
    if any(tok in msg for tok in ("401", "403", "api_key_invalid", "permission_denied", "unauthenticated")):
        return "invalid_key"
    if any(tok in msg for tok in ("429", "resource_exhausted", "quota", "rate limit", "too many requests")):
        return "cooldown"
    if any(tok in msg for tok in ("500", "502", "503", "504", "timeout", "timed out", "unavailable")):
        return "cooldown"
    if any(tok in msg for tok in ("404", "not_found", "is not supported", "no longer available")):
        return "model_not_found"
    return "transient"


class GeminiKeyPool:
    """Thread-safe pool managing multiple Gemini API keys and model fallbacks."""

    def __init__(self, caller: Optional[Callable[..., str]] = None) -> None:
        self._lock = threading.Lock()
        self._cooldown_until: dict[str, float] = {}
        self._invalid_keys: dict[str, str] = {}
        self._stats: dict[str, dict[str, Any]] = {}
        self._rr_cursor: int = 0
        self._caller = caller or self._default_gemini_call

    @staticmethod
    def _default_gemini_call(
        api_key: str,
        model: str,
        prompt: str,
        system_prompt: str,
        temperature: float,
        json_mode: bool,
    ) -> str:
        client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=60000))
        config_kwargs: dict[str, Any] = {"temperature": temperature}
        if system_prompt:
            config_kwargs["system_instruction"] = system_prompt
        if json_mode:
            config_kwargs["response_mime_type"] = "application/json"

        resp = client.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(**config_kwargs),
        )
        text = (resp.text or "").strip()
        if not text:
            raise RuntimeError("Gemini returned an empty response.")
        return text

    @staticmethod
    def _default_vision_call(
        api_key: str,
        model: str,
        prompt: str,
        image_bytes: bytes,
        mime_type: str,
        system_prompt: str,
        temperature: float,
        json_mode: bool,
    ) -> str:
        client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=60000))
        config_kwargs: dict[str, Any] = {"temperature": temperature}
        if system_prompt:
            config_kwargs["system_instruction"] = system_prompt
        if json_mode:
            config_kwargs["response_mime_type"] = "application/json"

        contents = [
            types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
            prompt,
        ]
        resp = client.models.generate_content(
            model=model,
            contents=contents,
            config=types.GenerateContentConfig(**config_kwargs),
        )
        text = (resp.text or "").strip()
        if not text:
            raise RuntimeError("Gemini Vision returned an empty response.")
        if json_mode:
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE).strip()
        return text

    def has_enabled_keys(self) -> bool:
        return len(get_raw_enabled_keys()) > 0

    def reset_runtime_state(self, key_id: Optional[str] = None) -> None:
        with self._lock:
            if key_id:
                self._cooldown_until.pop(key_id, None)
                self._invalid_keys.pop(key_id, None)
            else:
                self._cooldown_until.clear()
                self._invalid_keys.clear()

    def _ordered_candidates(self) -> list[dict[str, Any]]:
        keys = get_raw_enabled_keys()
        if not keys:
            return []
        settings = load_settings()
        mode = settings.get("routing_mode", "priority_failover")
        now = time.time()

        with self._lock:
            available = [
                k
                for k in keys
                if k["id"] not in self._invalid_keys
                and self._cooldown_until.get(k["id"], 0.0) <= now
            ]
            if not available:
                # If all keys are on cooldown (not permanently invalid), try the one whose cooldown expires soonest
                non_invalid = [k for k in keys if k["id"] not in self._invalid_keys]
                if non_invalid:
                    non_invalid.sort(key=lambda k: self._cooldown_until.get(k["id"], 0.0))
                    return non_invalid
                return []

            if mode == "round_robin":
                start = self._rr_cursor % len(available)
                self._rr_cursor += 1
                return available[start:] + available[:start]
            return available

    @staticmethod
    def _is_transient_overload(exc: Optional[Exception]) -> bool:
        if exc is None:
            return False
        s = str(exc).upper()
        return any(tok in s for tok in ("503", "504", "UNAVAILABLE", "DEADLINE_EXCEEDED")) and "429" not in s

    def generate(
        self,
        prompt: str,
        system_prompt: str = "",
        temperature: float = 0.7,
        json_mode: bool = False,
        model_override: Optional[str] = None,
    ) -> str:
        settings = load_settings()
        cooldown_sec = int(settings.get("cooldown_seconds", 60))
        models = [settings.get("primary_model", "gemini-3.5-flash-lite")] + [
            m for m in settings.get("fallback_models", []) if m
        ]
        if model_override:
            models = [model_override] + models
        # Deduplicate while preserving order
        models = list(dict.fromkeys(models))

        last_err: Optional[Exception] = None
        for round_idx in range(3):
            candidates = self._ordered_candidates()
            if not candidates:
                if round_idx == 0:
                    raise RuntimeError("No valid/enabled Gemini keys available in pool.")
                break

            round_cooled: list[str] = []
            for key_entry in candidates:
                kid = key_entry["id"]
                klabel = key_entry.get("label", kid)
                raw_key = key_entry["api_key"]
                key_model = str(key_entry.get("model") or "").strip()
                key_models = list(dict.fromkeys(([key_model] if key_model else []) + models))

                for model_name in key_models:
                    try:
                        result = self._caller(
                            raw_key,
                            model_name,
                            prompt,
                            system_prompt,
                            temperature,
                            json_mode,
                        )
                        with self._lock:
                            st = self._stats.setdefault(
                                kid, {"success_count": 0, "error_count": 0, "last_error": ""}
                            )
                            st["success_count"] += 1
                            st["last_error"] = ""
                        return result
                    except Exception as exc:
                        last_err = exc
                        kind = _classify_error(exc)
                        logger.warning(
                            "Gemini pool key=%s model=%s failed (%s): %s",
                            klabel,
                            model_name,
                            kind,
                            exc,
                        )
                        with self._lock:
                            st = self._stats.setdefault(
                                kid, {"success_count": 0, "error_count": 0, "last_error": ""}
                            )
                            st["error_count"] += 1
                            st["last_error"] = str(exc)[:180]

                        if kind == "model_not_found":
                            continue
                        if kind == "cooldown" and "503" in str(exc) and model_name != key_models[-1]:
                            # Model overloaded (503): try next fallback model before cooling down key
                            continue
                        if kind == "invalid_key":
                            with self._lock:
                                self._invalid_keys[kid] = "Invalid or unauthorized key (401/403)"
                            break
                        if kind == "cooldown":
                            with self._lock:
                                self._cooldown_until[kid] = time.time() + cooldown_sec
                            round_cooled.append(kid)
                            break
                        # Transient error: try next key
                        break

            if round_idx < 2 and self._is_transient_overload(last_err):
                logger.warning("Gemini API transient overload (503/504); sleeping 8s before retry round %d/3...", round_idx + 2)
                time.sleep(8.0)
                with self._lock:
                    for cid in round_cooled:
                        self._cooldown_until.pop(cid, None)
                continue
            break

        raise RuntimeError(f"All Gemini pool keys/models exhausted. Last error: {last_err}")

    def generate_vision(
        self,
        prompt: str,
        image_bytes: bytes,
        mime_type: str = "image/jpeg",
        system_prompt: str = "",
        temperature: float = 0.2,
        json_mode: bool = True,
    ) -> str:
        """Multimodal Vision call using the same key rotation, cooldown, and model fallback."""
        settings = load_settings()
        cooldown_sec = int(settings.get("cooldown_seconds", DEFAULT_COOLDOWN_SEC))
        models = [settings.get("primary_model", "gemini-3.5-flash-lite")] + [
            m for m in settings.get("fallback_models", []) if m
        ]
        models = list(dict.fromkeys(models))

        last_err: Optional[Exception] = None
        for round_idx in range(3):
            candidates = self._ordered_candidates()
            if not candidates:
                env_key = os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()
                if env_key:
                    candidates = [{"id": "env", "label": "env", "api_key": env_key}]
                elif round_idx == 0:
                    raise RuntimeError("No valid/enabled Gemini keys available in pool or .env.")
                else:
                    break

            round_cooled: list[str] = []
            for key_entry in candidates:
                kid = key_entry["id"]
                klabel = key_entry.get("label", kid)
                raw_key = key_entry["api_key"]
                key_model = str(key_entry.get("model") or "").strip()
                key_models = list(dict.fromkeys(([key_model] if key_model else []) + models))
                for model_name in key_models:
                    try:
                        result = self._default_vision_call(
                            raw_key,
                            model_name,
                            prompt,
                            image_bytes,
                            mime_type,
                            system_prompt,
                            temperature,
                            json_mode,
                        )
                        with self._lock:
                            st = self._stats.setdefault(
                                kid, {"success_count": 0, "error_count": 0, "last_error": ""}
                            )
                            st["success_count"] += 1
                            st["last_error"] = ""
                        return result
                    except Exception as exc:
                        last_err = exc
                        kind = _classify_error(exc)
                        logger.warning(
                            "Gemini Vision key=%s model=%s failed (%s): %s",
                            klabel,
                            model_name,
                            kind,
                            exc,
                        )
                        with self._lock:
                            st = self._stats.setdefault(
                                kid, {"success_count": 0, "error_count": 0, "last_error": ""}
                            )
                            st["error_count"] += 1
                            st["last_error"] = str(exc)[:180]
                        if kind == "model_not_found":
                            continue
                        if kind == "cooldown" and "503" in str(exc) and model_name != key_models[-1]:
                            continue
                        if kind == "invalid_key":
                            with self._lock:
                                self._invalid_keys[kid] = "Invalid key (401/403)"
                            break
                        if kind == "cooldown":
                            with self._lock:
                                self._cooldown_until[kid] = time.time() + cooldown_sec
                            round_cooled.append(kid)
                            break
                        break

            if round_idx < 2 and self._is_transient_overload(last_err):
                logger.warning("Gemini Vision transient overload (503/504); sleeping 8s before retry round %d/3...", round_idx + 2)
                time.sleep(8.0)
                with self._lock:
                    for cid in round_cooled:
                        self._cooldown_until.pop(cid, None)
                continue
            break

        raise RuntimeError(f"All Gemini Vision keys/models exhausted. Last error: {last_err}")

    @staticmethod
    def _default_tts_call(
        api_key: str,
        model: str,
        parts: list[dict[str, Any]],
        speech_config: dict[str, Any],
    ) -> bytes:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        payload = {
            "contents": [{"parts": parts}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": speech_config,
            },
        }
        resp = requests.post(
            url,
            params={"key": api_key},
            json=payload,
            timeout=120,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"{resp.status_code} {resp.text[:240]}")
        data = resp.json()
        resp_parts = (
            data.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [])
        )
        for part in resp_parts:
            inline = part.get("inlineData") or {}
            b64 = inline.get("data")
            if b64:
                return base64.b64decode(b64)
        raise RuntimeError("Gemini TTS returned no inlineData audio.")

    def generate_tts_pcm(
        self,
        text: str,
        voice_name: str = "Charon",
        tts_mode: str = "single",
        speaker_voices: Optional[dict[str, str]] = None,
        tts_style: Optional[str] = None,
        tts_caller: Optional[Callable[..., bytes]] = None,
    ) -> bytes:
        """Generate 24kHz 16-bit mono PCM audio via Gemini Multi-Key Pool (or .env fallback)."""
        from src.tts_parser import parse_script_turns

        settings = load_settings()
        tts_model = settings.get("gemini_tts_model", "gemini-3.8-flash-tts")
        cooldown_sec = int(settings.get("cooldown_seconds", 60))

        if tts_mode == "dialogue" and speaker_voices and len(speaker_voices) >= 2:
            speakers = list(speaker_voices.items())[:2]
            speech_config: dict[str, Any] = {
                "multiSpeakerVoiceConfig": {
                    "speakerVoiceConfigs": [
                        {
                            "speaker": spk,
                            "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": vname}},
                        }
                        for spk, vname in speakers
                    ]
                }
            }
            _, turns = parse_script_turns(text)
            parts: list[dict[str, Any]] = [
                {
                    "text": t["text"],
                    "speechMetadata": {"speaker": t["speaker"]},
                }
                for t in turns
            ] or [{"text": text, "speechMetadata": {"speaker": speakers[0][0]}}]
        else:
            speech_config = {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_name}}
            }
            styled_text = (
                f"Audio style: {tts_style.strip()}\n\n{text}"
                if (tts_style and tts_style.strip())
                else text
            )
            parts = [{"text": styled_text}]

        candidates = self._ordered_candidates()
        if not candidates:
            load_dotenv()
            env_key = os.getenv("GEMINI_API_KEY", "").strip()
            if env_key and env_key != "your_gemini_api_key_here":
                candidates = [{"id": "__env__", "label": ".env GEMINI_API_KEY", "api_key": env_key}]
            else:
                raise RuntimeError("No enabled Gemini keys in pool or .env for TTS.")

        fn = tts_caller or self._default_tts_call
        last_err: Optional[Exception] = None

        for key_entry in candidates:
            kid = key_entry["id"]
            klabel = key_entry.get("label", kid)
            try:
                pcm = fn(key_entry["api_key"], tts_model, parts, speech_config)
                if kid != "__env__":
                    with self._lock:
                        st = self._stats.setdefault(
                            kid, {"success_count": 0, "error_count": 0, "last_error": ""}
                        )
                        st["success_count"] += 1
                        st["last_error"] = ""
                return pcm
            except Exception as exc:
                last_err = exc
                kind = _classify_error(exc)
                logger.warning("Gemini TTS key=%s model=%s failed (%s): %s", klabel, tts_model, kind, exc)
                if kid != "__env__":
                    with self._lock:
                        st = self._stats.setdefault(
                            kid, {"success_count": 0, "error_count": 0, "last_error": ""}
                        )
                        st["error_count"] += 1
                        st["last_error"] = str(exc)[:180]
                    if kind == "invalid_key":
                        with self._lock:
                            self._invalid_keys[kid] = "Invalid or unauthorized key (401/403)"
                    elif kind == "cooldown":
                        with self._lock:
                            self._cooldown_until[kid] = time.time() + cooldown_sec
                continue

        raise RuntimeError(f"All Gemini TTS keys exhausted ({tts_model}). Last error: {last_err}")

    def test_key_health(self, key_id: str) -> dict[str, Any]:
        entry = get_raw_key_by_id(key_id)
        if not entry:
            raise KeyError(f"Key id {key_id!r} not found.")

        settings = load_settings()
        model_name = str(entry.get("model") or "").strip() or settings.get("primary_model", "gemini-3.5-flash-lite")
        t0 = time.perf_counter()
        try:
            reply = self._caller(
                entry["api_key"],
                model_name,
                "Reply with exactly: OK",
                "",
                0.0,
                False,
            )
            latency_ms = int(round((time.perf_counter() - t0) * 1000))
            self.reset_runtime_state(key_id)
            return {
                "ok": True,
                "key_id": key_id,
                "model": model_name,
                "latency_ms": latency_ms,
                "message": f"Healthy ({reply[:30]})",
            }
        except Exception as exc:
            latency_ms = int(round((time.perf_counter() - t0) * 1000))
            kind = _classify_error(exc)
            if kind == "invalid_key":
                with self._lock:
                    self._invalid_keys[key_id] = "Invalid or unauthorized key (401/403)"
            return {
                "ok": False,
                "key_id": key_id,
                "model": model_name,
                "latency_ms": latency_ms,
                "message": f"{kind}: {str(exc)[:160]}",
            }

    def get_pool_status(self) -> list[dict[str, Any]]:
        """Return masked key list enriched with runtime health/cooldown status."""
        keys = list_keys(masked=True)
        now = time.time()
        with self._lock:
            for item in keys:
                kid = item["id"]
                st = self._stats.get(kid, {"success_count": 0, "error_count": 0, "last_error": ""})
                item["success_count"] = st["success_count"]
                item["error_count"] = st["error_count"]
                item["last_error"] = st["last_error"]
                if not item.get("enabled", True):
                    item["runtime_status"] = "disabled"
                    item["cooldown_remaining_sec"] = 0
                elif kid in self._invalid_keys:
                    item["runtime_status"] = "invalid"
                    item["cooldown_remaining_sec"] = 0
                elif self._cooldown_until.get(kid, 0.0) > now:
                    item["runtime_status"] = "cooldown"
                    item["cooldown_remaining_sec"] = int(round(self._cooldown_until[kid] - now))
                else:
                    item["runtime_status"] = "ready"
                    item["cooldown_remaining_sec"] = 0
        return keys


_GLOBAL_POOL: Optional[GeminiKeyPool] = None


def get_pool() -> GeminiKeyPool:
    global _GLOBAL_POOL
    if _GLOBAL_POOL is None:
        _GLOBAL_POOL = GeminiKeyPool()
    return _GLOBAL_POOL
