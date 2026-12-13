"""Wikipedia Fact-Grounding module: fetches verified historical/technical facts before script generation."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from src.schemas import BriefConfig

logger = logging.getLogger("fact_grounder")

WIKIPEDIA_API_URL = "https://en.wikipedia.org/w/api.php"
WIKIPEDIA_USER_AGENT = (
    "VideogenDocumentaryStudio/1.0 (https://github.com/local/videogen; documentary-research)"
)

_FACT_NUMBER_RE = re.compile(
    r"\b(\d[\d,\.]*\s*(?:million|billion|thousand)?\s*"
    r"(?:feet|foot|meters?|kilometers?|km|miles?|tons?|gallons?|liters?|pounds?|lbs|"
    r"percent|%|years?|months?|days?|locks?|gates?|pumps?|engines?|megawatts?|psi|mph))\b",
    re.IGNORECASE,
)
_FACT_YEAR_RE = re.compile(r"\b(1[5-9]\d{2}|20[0-2]\d)\b")
_GLOSSARY_TERM_RE = re.compile(r"\b([A-Z][a-zA-Z0-9\-]+(?:\s+[A-Z][a-zA-Z0-9\-]+){1,3})\b")


def _extract_verified_numbers(text: str, limit: int = 25) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for m in _FACT_NUMBER_RE.finditer(text):
        val = re.sub(r"\s+", " ", m.group(1)).strip()
        key = val.lower()
        if key not in seen:
            seen.add(key)
            found.append(val)
            if len(found) >= limit:
                return found
    for m in _FACT_YEAR_RE.finditer(text):
        yr = m.group(1)
        if yr not in seen:
            seen.add(yr)
            found.append(yr)
            if len(found) >= limit:
                break
    return found


def _extract_glossary(text: str, headings: list[str], limit: int = 15) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()
    for h in headings:
        clean_h = h.strip()
        if clean_h and len(clean_h) >= 4 and clean_h.lower() not in seen:
            seen.add(clean_h.lower())
            terms.append(clean_h)
            if len(terms) >= limit:
                return terms
    for m in _GLOSSARY_TERM_RE.finditer(text):
        term = m.group(1).strip()
        if term.lower() not in seen and len(term) >= 5:
            seen.add(term.lower())
            terms.append(term)
            if len(terms) >= limit:
                break
    return terms


def _extract_key_facts(text: str, limit: int = 12) -> list[str]:
    sentences = re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", text).strip())
    facts: list[str] = []
    for s in sentences:
        s_clean = s.strip()
        if len(s_clean) < 35 or len(s_clean) > 260:
            continue
        if _FACT_NUMBER_RE.search(s_clean) or _FACT_YEAR_RE.search(s_clean):
            facts.append(s_clean)
            if len(facts) >= limit:
                break
    if len(facts) < 4:
        for s in sentences:
            s_clean = s.strip()
            if 40 <= len(s_clean) <= 240 and s_clean not in facts:
                facts.append(s_clean)
                if len(facts) >= min(limit, 6):
                    break
    return facts


def fetch_wikipedia_facts(
    query: str,
    max_articles: int = 3,
    timeout_sec: float = 12.0,
) -> dict[str, Any]:
    """Query Wikipedia REST/Action API and extract structured facts without requiring an API key."""
    headers = {"User-Agent": WIKIPEDIA_USER_AGENT}
    search_resp = requests.get(
        WIKIPEDIA_API_URL,
        params={
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srlimit": max_articles,
            "format": "json",
        },
        headers=headers,
        timeout=timeout_sec,
    )
    search_resp.raise_for_status()
    hits = search_resp.json().get("query", {}).get("search", [])
    if not hits:
        return {
            "sources": [],
            "key_facts": [],
            "verified_numbers": [],
            "technical_glossary": [],
            "context_excerpt": "",
        }

    titles = [h["title"] for h in hits[:max_articles] if h.get("title")]
    ext_resp = requests.get(
        WIKIPEDIA_API_URL,
        params={
            "action": "query",
            "prop": "extracts",
            "explaintext": "1",
            "exchars": "6500",
            "titles": "|".join(titles),
            "format": "json",
        },
        headers=headers,
        timeout=timeout_sec,
    )
    ext_resp.raise_for_status()
    pages = ext_resp.json().get("query", {}).get("pages", {})

    sources: list[dict[str, str]] = []
    combined_extracts: list[str] = []
    headings: list[str] = []
    for page in pages.values():
        ptitle = page.get("title", "")
        extract = (page.get("extract") or "").strip()
        if not ptitle or not extract:
            continue
        sources.append(
            {
                "title": ptitle,
                "url": f"https://en.wikipedia.org/wiki/{ptitle.replace(' ', '_')}",
            }
        )
        for m in re.finditer(r"^==+\s*([^=]+?)\s*==+$", extract, flags=re.MULTILINE):
            h_txt = m.group(1).strip()
            if h_txt.lower() not in ("see also", "references", "external links", "notes", "bibliography"):
                headings.append(h_txt)
        clean_extract = re.sub(r"^==+.*?==+$", "", extract, flags=re.MULTILINE)
        combined_extracts.append(clean_extract.strip())

    full_text = "\n\n".join(combined_extracts)
    return {
        "sources": sources,
        "key_facts": _extract_key_facts(full_text),
        "verified_numbers": _extract_verified_numbers(full_text),
        "technical_glossary": _extract_glossary(full_text, headings),
        "context_excerpt": re.sub(r"\s+", " ", full_text).strip()[:1800],
    }


def build_fact_grounding(
    brief: BriefConfig,
    episode_dir: Path,
    force: bool = False,
) -> dict[str, Any]:
    """Build or load episodes/<ep>/facts.json from Wikipedia with safe offline fallback."""
    facts_path = episode_dir / "facts.json"
    if facts_path.exists() and not force:
        try:
            existing = json.loads(facts_path.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and "topic" in existing:
                logger.info("Loaded cached fact grounding from %s", facts_path.name)
                return existing
        except Exception:
            pass

    query = f"{brief.title} {brief.topic}".strip()
    try:
        extracted = fetch_wikipedia_facts(query=query, max_articles=3)
    except Exception as exc:
        logger.warning("Wikipedia fact-grounding failed (%s); continuing without external facts.", exc)
        extracted = {
            "sources": [],
            "key_facts": [],
            "verified_numbers": [],
            "technical_glossary": [],
            "context_excerpt": "",
        }

    payload = {
        "episode_id": brief.episode_id,
        "topic": brief.topic,
        "query": query,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        **extracted,
    }
    facts_path.parent.mkdir(parents=True, exist_ok=True)
    facts_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    logger.info(
        "Saved facts.json (%d sources, %d key_facts, %d verified_numbers).",
        len(payload["sources"]),
        len(payload["key_facts"]),
        len(payload["verified_numbers"]),
    )
    return payload


def format_fact_sheet_prompt_block(facts: dict[str, Any]) -> str:
    """Format verified facts into a compact prompt directive for 00a_generate_script.py."""
    key_facts = facts.get("key_facts") or []
    numbers = facts.get("verified_numbers") or []
    glossary = facts.get("technical_glossary") or []
    excerpt = (facts.get("context_excerpt") or "").strip()
    if not (key_facts or numbers or excerpt):
        return ""

    lines = ["VERIFIED FACT SHEET (DO NOT HALLUCINATE NUMBERS/DATES):"]
    if numbers:
        lines.append(f"- Verified numbers/dates: {', '.join(numbers[:18])}")
    if glossary:
        lines.append(f"- Key technical terms: {', '.join(glossary[:12])}")
    if key_facts:
        lines.append("- Verified facts:")
        for kf in key_facts[:8]:
            lines.append(f"  * {kf}")
    elif excerpt:
        lines.append(f"- Context summary: {excerpt[:900]}")
    return "\n".join(lines)
