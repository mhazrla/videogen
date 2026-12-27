"""LLM client abstraction supporting Studio Gemini Pool, .env Gemini API, and local Ollama."""

from __future__ import annotations

import logging
import os
import time
from typing import Optional

import requests
from dotenv import load_dotenv
from google import genai
from google.genai import types

logger = logging.getLogger(__name__)


class LLMClient:
    """Unified LLM client prioritizing studio.gemini_pool, with .env Gemini & Ollama fallback."""

    def __init__(self, provider: Optional[str] = None) -> None:
        load_dotenv()
        self.provider = (provider or os.getenv("LLM_PROVIDER", "gemini")).strip().lower()
        self.gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip()
        self.gemini_model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
        self.ollama_base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").strip().rstrip("/")
        self.ollama_model = os.getenv("OLLAMA_MODEL", "llama3.1:8b").strip()
        self._use_pool = False

        if self.provider == "gemini":
            try:
                from studio.gemini_pool import get_pool

                if get_pool().has_enabled_keys():
                    self._use_pool = True
                    logger.info("LLMClient configured to use Studio Gemini Key Pool.")
                    return
            except Exception as exc:
                logger.debug("Studio Gemini pool unavailable (%s); checking .env.", exc)

            if not self.gemini_api_key or self.gemini_api_key == "your_gemini_api_key_here":
                if self._is_ollama_reachable():
                    logger.warning(
                        "GEMINI_API_KEY not configured in .env; falling back to local Ollama (%s).",
                        self.ollama_model,
                    )
                    self.provider = "ollama"
                else:
                    raise RuntimeError(
                        "No enabled keys in data/gemini_keys.json, GEMINI_API_KEY is not set in .env, "
                        "and local Ollama is not reachable."
                    )

    def _is_ollama_reachable(self) -> bool:
        try:
            resp = requests.get(f"{self.ollama_base_url}/api/tags", timeout=2.0)
            return resp.status_code == 200
        except requests.RequestException:
            return False

    def generate(
        self,
        prompt: str,
        system_prompt: str = "",
        temperature: float = 0.7,
        json_mode: bool = False,
        max_retries: int = 3,
        model_override: Optional[str] = None,
    ) -> str:
        """Generate text (or JSON string) from the configured LLM provider with retries."""
        if self.provider == "gemini" and self._use_pool:
            from studio.gemini_pool import get_pool

            return get_pool().generate(
                prompt=prompt,
                system_prompt=system_prompt,
                temperature=temperature,
                json_mode=json_mode,
                model_override=model_override,
            )

        last_error: Optional[Exception] = None
        for attempt in range(1, max_retries + 1):
            try:
                if self.provider == "gemini":
                    return self._call_gemini(prompt, system_prompt, temperature, json_mode)
                if self.provider == "ollama":
                    return self._call_ollama(prompt, system_prompt, temperature, json_mode)
                raise ValueError(f"Unsupported LLM_PROVIDER: {self.provider!r}")
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "LLM call failed (provider=%s, attempt=%d/%d): %s",
                    self.provider,
                    attempt,
                    max_retries,
                    exc,
                )
                if attempt < max_retries:
                    time.sleep(2.0 * attempt)

        raise RuntimeError(f"LLM generation failed after {max_retries} attempts: {last_error}")

    def _call_gemini(
        self, prompt: str, system_prompt: str, temperature: float, json_mode: bool
    ) -> str:
        client = genai.Client(api_key=self.gemini_api_key)
        config_kwargs: dict = {"temperature": temperature}
        if system_prompt:
            config_kwargs["system_instruction"] = system_prompt
        if json_mode:
            config_kwargs["response_mime_type"] = "application/json"

        response = client.models.generate_content(
            model=self.gemini_model,
            contents=prompt,
            config=types.GenerateContentConfig(**config_kwargs),
        )
        text = (response.text or "").strip()
        if not text:
            raise RuntimeError("Gemini returned an empty response.")
        return text

    def _call_ollama(
        self, prompt: str, system_prompt: str, temperature: float, json_mode: bool
    ) -> str:
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload: dict = {
            "model": self.ollama_model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature},
        }
        if json_mode:
            payload["format"] = "json"

        resp = requests.post(
            f"{self.ollama_base_url}/api/chat",
            json=payload,
            timeout=180,
        )
        resp.raise_for_status()
        data = resp.json()
        text = (data.get("message", {}).get("content") or "").strip()
        if not text:
            raise RuntimeError("Ollama returned an empty response.")
        return text
