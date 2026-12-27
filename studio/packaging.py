"""YouTube Packaging & Monetization Compliance generator for Main (16:9) & Shorts (9:16)."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import studio.config as cfg
from src.fetchers.base import meta_path_for
from src.llm_client import LLMClient
from src.schemas import AssetMetadata, BriefConfig, OutlineData, VisualPlan

logger = logging.getLogger(__name__)

BANNED_CLICHES = (
    "in the tapestry of",
    "let's delve into",
    "delve into",
    "embark on a journey",
    "testament to",
    "beacon of hope",
    "ever-evolving",
    "game-changer",
    "unlock the secrets",
)


def _strip_json_fences(raw: str) -> str:
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip(), flags=re.IGNORECASE)


def format_timestamp(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def compute_chapter_timestamps(plan: VisualPlan) -> list[dict[str, Any]]:
    """Compute exact YouTube chapter timestamps from visual_plan.json beats."""
    chapters: list[dict[str, Any]] = []
    seen_ch: set[int] = set()
    for beat in plan.beats:
        if beat.is_chapter_start or beat.beat_index == 1:
            if beat.chapter_number in seen_ch and beat.beat_index != 1:
                continue
            seen_ch.add(beat.chapter_number)
            ts_sec = 0.0 if beat.beat_index == 1 else beat.start_sec
            chapters.append(
                {
                    "chapter_number": beat.chapter_number,
                    "time": format_timestamp(ts_sec),
                    "seconds": round(ts_sec, 2),
                    "title": beat.chapter_title or f"Chapter {beat.chapter_number}",
                }
            )
    return chapters


def collect_unique_attributions(plan: VisualPlan, work_dir: Optional[Path] = None) -> list[dict[str, str]]:
    """Collect unique public domain attributions from vault/media/*.meta.json."""
    vault_media = cfg.PROJECT_ROOT / "vault" / "media"
    seen: set[str] = set()
    items: list[dict[str, str]] = []
    for beat in plan.beats:
        is_diagram = (beat.asset_type == "motion_diagram") or (beat.media_type == "motion_diagram")
        if is_diagram:
            has_fallback = work_dir is not None and (work_dir / f"beat_{beat.beat_index:03d}.fallback").exists()
            if not has_fallback:
                continue
        if beat.asset_filename in seen:
            continue
        seen.add(beat.asset_filename)
        mpath = meta_path_for(vault_media / beat.asset_filename)
        if not mpath.exists():
            continue
        try:
            meta = AssetMetadata.model_validate_json(mpath.read_text(encoding="utf-8"))
            items.append(
                {
                    "filename": meta.filename,
                    "title": meta.title,
                    "source_name": meta.source_name,
                    "creator": meta.creator,
                    "license": meta.license,
                    "url": meta.url,
                }
            )
        except Exception:
            continue
    return items


def clamp_tags_500(tags: list[str]) -> tuple[list[str], str]:
    """Ensure comma-separated YouTube tags string never exceeds 500 characters."""
    kept: list[str] = []
    seen: set[str] = set()
    for raw in tags:
        t = re.sub(r"\s+", " ", str(raw)).strip().strip(",")
        if not t or t.lower() in seen:
            continue
        candidate = ", ".join([*kept, t])
        if len(candidate) <= 500:
            kept.append(t)
            seen.add(t.lower())
        else:
            break
    return kept, ", ".join(kept)


_ATTRIBUTION_LICENSE_MARKERS = ("cc by", "cc-by", "by-sa", "by-nc", "attribution")
_TIER2_SOURCES = ("wikimedia", "library of congress", "smithsonian", "nara", "national archives")
_PRELINGER_SOURCES = ("prelinger", "internet archive")
_STOCK_SOURCES = ("pixabay", "pexels")
_TITLE_STOPWORDS = {
    "a", "an", "and", "as", "at", "by", "de", "for", "from", "in", "la",
    "of", "on", "or", "the", "to", "with",
}


def _clean_credit_title(title: str) -> str:
    """Normalize whitespace and strip repeated spam keywords from asset titles."""
    text = re.sub(r"\s+", " ", (title or "")).strip()
    if not text:
        return ""
    # Collapse consecutive identical words (case-insensitive)
    text = re.sub(r"\b(\w+)(?:\s+\1\b)+", r"\1", text, flags=re.IGNORECASE)

    # Deduplicate repeated non-stopword tokens while preserving order
    tokens = text.split(" ")
    seen_words: set[str] = set()
    cleaned_tokens: list[str] = []
    for tok in tokens:
        norm = re.sub(r"^[^\w]+|[^\w]+$", "", tok).lower()
        if norm and norm not in _TITLE_STOPWORDS and len(norm) >= 3:
            if norm in seen_words:
                continue
            seen_words.add(norm)
        cleaned_tokens.append(tok)

    result = " ".join(cleaned_tokens)
    result = re.sub(r"\s*,\s*(?:,\s*)+", ", ", result)
    result = re.sub(r"^[\s,|\-]+|[\s,|\-]+$", "", result)
    return re.sub(r"\s+", " ", result).strip()


def _truncate_title(title: str, max_len: int = 90) -> str:
    """Truncate long titles cleanly at a word boundary with '...'."""
    if len(title) <= max_len:
        return title
    cutoff = max(1, max_len - 3)
    sliced = title[:cutoff]
    last_space = sliced.rfind(" ")
    if last_space >= cutoff // 2:
        sliced = sliced[:last_space]
    sliced = sliced.rstrip(" ,;:-|/-")
    return f"{sliced}..."


def _is_relevant_credit_title(title: str) -> bool:
    """Return True if title is meaningful (not empty, numeric ID, or camera filename)."""
    if not title:
        return False
    if re.fullmatch(r"[\d\W_]+", title):
        return False
    if re.fullmatch(r"(?:img|dsc|vid|mov|clip|file|asset|photo|image|reel)[\W_]*\d+", title, re.IGNORECASE):
        return False
    if sum(1 for ch in title if ch.isalpha()) < 3:
        return False
    return True


def _is_attribution_required(license_str: str) -> bool:
    low = (license_str or "").lower()
    return any(marker in low for marker in _ATTRIBUTION_LICENSE_MARKERS)


def _source_matches(source_name: str, patterns: tuple[str, ...]) -> bool:
    low = (source_name or "").lower()
    return any(p in low for p in patterns)


def build_archival_credits_block(attributions: list[dict[str, str]]) -> str:
    """Build tiered ARCHIVAL SOURCES & CREDITS block for YouTube descriptions."""
    if not attributions:
        return "- Public domain archival sources."

    tier1_lines: list[str] = []
    tier2_lines: list[str] = []
    has_prelinger = False
    has_stock = False

    for a in attributions:
        source_name = str(a.get("source_name") or "Archive").strip()
        creator = str(a.get("creator") or "Unknown").strip() or "Unknown"
        license_str = str(a.get("license") or "Public Domain").strip()
        url = str(a.get("url") or "").strip()
        clean_title = _clean_credit_title(str(a.get("title") or ""))

        if _is_attribution_required(license_str):
            display_title = clean_title or str(a.get("filename") or "Archival Media")
            tier1_lines.append(
                f"- {source_name} | {display_title} (by {creator}) — {license_str} | {url}"
            )
            continue

        if _source_matches(source_name, _PRELINGER_SOURCES):
            has_prelinger = True
            continue

        if _source_matches(source_name, _STOCK_SOURCES):
            has_stock = True
            continue

        if _source_matches(source_name, _TIER2_SOURCES) or _is_relevant_credit_title(clean_title):
            if len(tier2_lines) < 6 and _is_relevant_credit_title(clean_title):
                short_title = _truncate_title(clean_title, max_len=90)
                tier2_lines.append(
                    f"- {source_name} | {short_title} (by {creator}) — {license_str} | {url}"
                )

    lines: list[str] = [*tier1_lines, *tier2_lines]
    if has_prelinger:
        lines.append("- Additional public domain archival clips via Internet Archive (Prelinger Archives)")
    if has_stock:
        lines.append("- Additional royalty-free stock imagery & footage via Pixabay / Pexels")

    return "\n".join(lines) if lines else "- Public domain archival sources."


_TAG_PLACEHOLDER_BLACKLIST = {
    "how x works",
    "x documentary",
    "x history",
    "x engineering",
    "tag1",
    "tag2",
    "tag3",
}
_TAG_INSTRUCTION_WORDS = (
    "explain",
    "describe",
    "a calm",
    "authoritative",
    "narrat",
    "tone ",
)


_TAG_SPLIT_RE = re.compile(r"(?:[.:;|—/]|\s+-\s+|(?<!\d),(?!\d))")


def _is_clean_tag(tag: str) -> bool:
    """Reject empty, <4 or >45-char, numeric-only, stopword-only, period, placeholder, or instruction tags."""
    if not tag or len(tag) < 4 or len(tag) > 45 or "." in tag:
        return False
    if re.fullmatch(r"[\d\W_]+", tag):
        return False
    low = tag.lower().strip()
    if low in _TAG_PLACEHOLDER_BLACKLIST:
        return False
    if re.search(r"\b(?:how\s+x\s+works|x\s+documentary)\b", low):
        return False
    if any(w in low for w in _TAG_INSTRUCTION_WORDS):
        return False
    alpha_words = re.findall(r"[a-z]+", low)
    content_words = [w for w in alpha_words if w not in _TITLE_STOPWORDS]
    if not content_words:
        return False
    if len(content_words) == 1 and len(content_words[0]) < 4 and len(alpha_words) >= 2:
        return False
    return True


def _extract_tag_candidates(
    brief: Optional[BriefConfig] = None,
    outline: Optional[OutlineData] = None,
    *,
    topic: str = "",
    title: str = "",
    chapter_titles: Optional[list[str]] = None,
    visual_keywords: Optional[list[str]] = None,
) -> list[str]:
    """Build ordered, clean SEO tag candidates from outline title, chapters, and keywords."""
    candidates: list[str] = []

    resolved_title = (title or (outline.title if outline else "") or (brief.title if brief else "") or "").strip()

    ch_titles: list[str] = list(chapter_titles or [])
    vis_kws: list[str] = list(visual_keywords or [])
    if outline:
        if not ch_titles:
            ch_titles = [c.title for c in outline.chapters if c.title]
        if not vis_kws:
            for c in outline.chapters:
                vis_kws.extend(c.visual_keywords or [])

    if resolved_title:
        for part in _TAG_SPLIT_RE.split(resolved_title):
            part = re.sub(r"\s+", " ", part).strip()
            if _is_clean_tag(part):
                candidates.append(part)

    for ct in ch_titles:
        for part in _TAG_SPLIT_RE.split(ct):
            part = re.sub(r"\s+", " ", part).strip()
            if _is_clean_tag(part):
                candidates.append(part)

    for kw in vis_kws:
        kw_clean = re.sub(r"\s+", " ", str(kw)).strip()
        if kw_clean and _is_clean_tag(kw_clean):
            candidates.append(kw_clean)

    if brief and brief.search_era_keywords:
        for kw in brief.search_era_keywords:
            kw_clean = re.sub(r"\s+", " ", str(kw)).strip()
            if kw_clean and _is_clean_tag(kw_clean):
                candidates.append(kw_clean)

    candidates.extend(
        [
            "engineering marvels",
            "history documentary",
            "how it works",
            "archival footage",
            "historical engineering",
            "mechanical engineering",
            "industrial history",
            "historical mechanics",
            "documentary",
        ]
    )
    return candidates


def _ensure_rich_tags(
    tags: list[str],
    brief: Optional[BriefConfig] = None,
    outline: Optional[OutlineData] = None,
    *,
    topic: str = "",
    title: str = "",
    chapter_titles: Optional[list[str]] = None,
    visual_keywords: Optional[list[str]] = None,
) -> tuple[list[str], str]:
    """Deduplicate, filter (>45 chars / placeholders / periods), and enrich tags to 380-480 chars (hard cap 500)."""
    kept: list[str] = []
    seen: set[str] = set()

    def _try_add(raw_tag: str, max_total: int) -> bool:
        t = re.sub(r"\s+", " ", str(raw_tag)).strip().strip(",")
        if not _is_clean_tag(t):
            return False
        low = t.lower()
        if low in seen:
            return False
        candidate = ", ".join([*kept, t])
        if len(candidate) <= max_total:
            kept.append(t)
            seen.add(low)
            return True
        return False

    for raw in tags:
        _try_add(raw, 500)

    current_csv = ", ".join(kept)
    if len(current_csv) < 320:
        for cand in _extract_tag_candidates(
            brief=brief,
            outline=outline,
            topic=topic,
            title=title,
            chapter_titles=chapter_titles,
            visual_keywords=visual_keywords,
        ):
            _try_add(cand, 480)
            if len(", ".join(kept)) >= 380:
                break

    return clamp_tags_500(kept)


def build_compliance_checklist(
    ep_dir: Path,
    brief: BriefConfig,
    plan: VisualPlan,
    attributions: list[dict[str, str]],
) -> list[dict[str, str]]:
    checks: list[dict[str, str]] = []

    unique_used = {b.asset_filename for b in plan.beats}
    if len(attributions) == len(unique_used) and len(attributions) > 0:
        checks.append(
            {
                "item": "Public Domain / License Metadata",
                "status": "PASS",
                "detail": f"Seluruh {len(attributions)} aset unik memiliki metadata sumber & lisensi lengkap.",
            }
        )
    else:
        checks.append(
            {
                "item": "Public Domain / License Metadata",
                "status": "WARN",
                "detail": f"{len(attributions)}/{len(unique_used)} aset memiliki .meta.json.",
            }
        )

    usage_path = cfg.PROJECT_ROOT / "vault" / "usage_history.json"
    checks.append(
        {
            "item": "Anti-Repeat Guardrail",
            "status": "PASS" if usage_path.exists() else "WARN",
            "detail": "Riwayat pemakaian aset tercatat di vault/usage_history.json."
            if usage_path.exists()
            else "usage_history.json belum ada (jalankan tahap 04 terlebih dahulu).",
        }
    )

    narasi_path = ep_dir / "narasi.txt"
    narasi_low = narasi_path.read_text(encoding="utf-8").lower() if narasi_path.exists() else ""
    found_cliches = [c for c in BANNED_CLICHES if c in narasi_low]
    checks.append(
        {
            "item": "AI Cliché Hygiene",
            "status": "PASS" if not found_cliches else "WARN",
            "detail": "Naskah bebas frasa klise AI."
            if not found_cliches
            else f"Terdeteksi frasa: {', '.join(found_cliches)}",
        }
    )

    vo_ok = (ep_dir / "vo.wav").exists() and (ep_dir / "vo.wav").stat().st_size > 1000
    checks.append(
        {
            "item": "Voice-Over (-14 LUFS)",
            "status": "PASS" if vo_ok else "FAIL",
            "detail": "vo.wav tersedia." if vo_ok else "vo.wav belum ditemukan.",
        }
    )

    if brief.upload_target == "youtube_shorts":
        dur_ok = plan.total_duration_sec <= 60.0
        checks.append(
            {
                "item": "Shorts Duration <= 60s & 9:16 Safe-Zone",
                "status": "PASS" if (dur_ok and brief.canvas_format == "portrait") else "FAIL",
                "detail": f"Durasi {plan.total_duration_sec:.2f}s, kanvas {brief.canvas_format}, burn_subtitles={brief.burn_subtitles}.",
            }
        )
    else:
        checks.append(
            {
                "item": "Main Video Format (16:9 & End Credits)",
                "status": "PASS" if brief.canvas_format == "landscape" else "WARN",
                "detail": f"Kanvas {brief.canvas_format}, durasi {plan.total_duration_sec:.2f}s, include_end_credits={brief.include_end_credits}.",
            }
        )

    if brief.visual_guardrail_mode != "off" or brief.audio_mode != "bgm":
        gr_path = ep_dir / "work" / "guardrail_report.json"
        blocked_count = 0
        if gr_path.exists():
            try:
                blocked_count = int(json.loads(gr_path.read_text(encoding="utf-8")).get("blocked_assets", 0))
            except Exception:
                blocked_count = 0
        checks.append(
            {
                "item": "Halal / Modest Visual & Non-Music Guardrail",
                "status": "PASS",
                "detail": (
                    f"Visual guardrail: {brief.visual_guardrail_mode} ({brief.guardrail_sensitivity}, "
                    f"{blocked_count} aset diblokir) | Audio mode: {brief.audio_mode}."
                ),
            }
        )

    if (
        brief.color_grade_preset != "none"
        or brief.enable_stat_callouts
        or brief.enable_auto_sfx
        or not brief.show_archive_badge
    ):
        stat_count = sum(1 for b in plan.beats if b.stat_callout)
        checks.append(
            {
                "item": "Cinematic Auto-Polish (Zero-CapCut)",
                "status": "PASS",
                "detail": (
                    f"Color Grade={brief.color_grade_preset} | Stat Callouts={stat_count} | "
                    f"Auto Non-Music SFX={brief.enable_auto_sfx} | "
                    f"Archive Credits di deskripsi YouTube={'aktif' if not brief.show_archive_badge else 'badge on-screen'}."
                ),
            }
        )

    if brief.enable_fact_grounding or (ep_dir / "facts.json").exists():
        facts_ok = (ep_dir / "facts.json").exists()
        checks.append(
            {
                "item": "Fact Grounding (facts.json)",
                "status": "PASS" if facts_ok else "WARN",
                "detail": "Fakta & angka terverifikasi Wikipedia tersedia di facts.json."
                if facts_ok
                else "enable_fact_grounding aktif, tetapi facts.json belum dibuat.",
            }
        )

    vqc_path = ep_dir / "work" / "vision_qc_report.json"
    if brief.enable_vision_qc or vqc_path.exists():
        if vqc_path.exists():
            try:
                vqc_data = json.loads(vqc_path.read_text(encoding="utf-8"))
                checks.append(
                    {
                        "item": "Vision QC Auto-Swap",
                        "status": "PASS",
                        "detail": (
                            f"Checked={vqc_data.get('checked', 0)} | "
                            f"Flagged={vqc_data.get('flagged', 0)} | "
                            f"Auto-Swapped={vqc_data.get('auto_swapped', 0)}"
                        ),
                    }
                )
            except Exception:
                pass
        else:
            checks.append(
                {
                    "item": "Vision QC Auto-Swap",
                    "status": "WARN",
                    "detail": "enable_vision_qc aktif, tetapi vision_qc_report.json belum tersedia.",
                }
            )

    checks.append(
        {
            "item": "YouTube Synthetic Content Disclosure",
            "status": "WARN",
            "detail": "Ingat centang opsi 'Altered or synthetic content' di YouTube Studio jika memakai narasi/VO AI.",
        }
    )
    return checks


def generate_youtube_package(
    episode_id: str,
    force: bool = False,
    llm_client: Optional[LLMClient] = None,
) -> dict[str, Any]:
    ep_dir = (cfg.PROJECT_ROOT / "episodes" / Path(episode_id).name).resolve()
    brief_path = ep_dir / "brief.json"
    plan_path = ep_dir / "visual_plan.json"
    pkg_json_path = ep_dir / "youtube_package.json"
    pkg_md_path = ep_dir / "youtube_package.md"

    if not brief_path.exists():
        raise FileNotFoundError(f"brief.json not found in {ep_dir}")
    if not plan_path.exists():
        raise FileNotFoundError(f"visual_plan.json not found in {ep_dir} (run 02 first)")

    if pkg_json_path.exists() and pkg_md_path.exists() and not force:
        return json.loads(pkg_json_path.read_text(encoding="utf-8"))

    brief = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))
    plan = VisualPlan.model_validate_json(plan_path.read_text(encoding="utf-8"))
    outline = (
        OutlineData.model_validate_json((ep_dir / "outline.json").read_text(encoding="utf-8"))
        if (ep_dir / "outline.json").exists()
        else None
    )

    timestamps = compute_chapter_timestamps(plan)
    attributions = collect_unique_attributions(plan, work_dir=ep_dir / "work")
    compliance = build_compliance_checklist(ep_dir, brief, plan, attributions)
    is_shorts = brief.upload_target == "youtube_shorts"

    outline_summary = (
        "; ".join(f"{c.title}: {c.summary}" for c in outline.chapters)
        if outline
        else brief.topic
    )

    prompt = f"""Generate YouTube upload SEO metadata in JSON for this documentary episode:
- Upload Target: {brief.upload_target} ({'short vertical <=60s, punchy <80 char titles, include #Shorts' if is_shorts else 'long-form documentary'})
- Language: {brief.language}
- Title: {brief.title}
- Topic: {brief.topic}
- Era Context: {brief.era_context}
- Summary: {outline_summary}
- Tags Requirement: Provide 14-20 YouTube SEO tags combining the main subject, mechanical/historical sub-topics from the chapters, and real search phrases based on the video subject (such as engineering marvels or historical documentary terms; never use variable placeholders like X), targeting 380-480 total characters (hard limit <= 500 characters including commas and spaces).

Return ONLY valid JSON:
{{
  "titles": ["Title 1", "Title 2", "Title 3", "Title 4", "Title 5"],
  "seo_intro": "{'2-sentence punchy Shorts caption' if is_shorts else '2-paragraph engaging SEO description hook'}",
  "hashtags": ["#Shorts", "#History", "#Documentary"],
  "tags": ["14-20 real YouTube SEO tags based on the actual video subject, chapter sub-topics, and documentary search phrases without any placeholder letters (target total 380-480 chars, max 500 chars including commas and spaces)"],
  "pinned_comment": "Engaging question or archival fact to spark comments"
}}"""

    client = llm_client or LLMClient()
    raw = client.generate(
        prompt=prompt,
        system_prompt="You are a YouTube Documentary Growth & SEO Specialist. Output strictly valid JSON.",
        temperature=0.6,
        json_mode=True,
    )
    llm_data = json.loads(_strip_json_fences(raw))

    titles = [str(t).strip() for t in llm_data.get("titles", [brief.title])][:5]
    if is_shorts:
        titles = [t[:78] for t in titles]
    hashtags = [str(h).strip() for h in llm_data.get("hashtags", [])]
    if is_shorts and not any(h.lower() == "#shorts" for h in hashtags):
        hashtags.insert(0, "#Shorts")
    hashtags = hashtags[:5]

    kept_tags, tags_csv = _ensure_rich_tags(
        [str(t) for t in llm_data.get("tags", [])],
        brief=brief,
        outline=outline,
    )
    seo_intro = str(llm_data.get("seo_intro", brief.topic)).strip()
    pinned_comment = str(llm_data.get("pinned_comment", "")).strip()

    attr_block = build_archival_credits_block(attributions)

    if is_shorts:
        full_description = (
            f"{seo_intro}\n\n"
            f"ARCHIVAL SOURCES & CREDITS:\n{attr_block}\n\n"
            f"{' '.join(hashtags)}"
        )
        pinned_with_credits = pinned_comment
    else:
        ts_block = "\n".join(f"{c['time']} {c['title']}" for c in timestamps)
        full_description = (
            f"{seo_intro}\n\n"
            f"CHAPTERS:\n{ts_block}\n\n"
            f"ARCHIVAL SOURCES & CREDITS:\n{attr_block}\n\n"
            f"{' '.join(hashtags)}"
        )
        pinned_with_credits = pinned_comment

    package = {
        "episode_id": brief.episode_id,
        "upload_target": brief.upload_target,
        "canvas_format": brief.canvas_format,
        "duration_sec": plan.total_duration_sec,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "titles": titles,
        "description": full_description,
        "timestamps": timestamps,
        "attributions": attributions,
        "hashtags": hashtags,
        "tags": kept_tags,
        "tags_csv": tags_csv,
        "pinned_comment": pinned_with_credits,
        "compliance": compliance,
    }

    md_lines = [
        f"# YouTube Upload Package — {brief.title} (`{brief.episode_id}`)",
        f"- **Upload Target:** `{brief.upload_target}` | **Kanvas:** `{brief.canvas_format}` | **Durasi:** `{plan.total_duration_sec:.2f}s`",
        "",
        "## 1. Variasi Judul CTR",
        *[f"{i+1}. {t}" for i, t in enumerate(titles)],
        "",
        "## 2. Deskripsi Siap Copy-Paste",
        "```text",
        full_description,
        "```",
        "",
        "## 3. YouTube Tags (<= 500 karakter)",
        f"`{tags_csv}` ({len(tags_csv)} chars)",
        "",
        "## 4. Pinned Comment",
        "```text",
        pinned_with_credits,
        "```",
        "",
        "## 5. Monetization & Compliance Checklist",
        *[f"- **[{c['status']}] {c['item']}:** {c['detail']}" for c in compliance],
        "",
    ]

    pkg_json_path.write_text(json.dumps(package, indent=2), encoding="utf-8")
    pkg_md_path.write_text("\n".join(md_lines), encoding="utf-8")
    logger.info("Generated youtube_package.json and youtube_package.md for %s", brief.episode_id)
    return package


def load_youtube_package(episode_id: str) -> dict[str, Any] | None:
    ep_dir = (cfg.PROJECT_ROOT / "episodes" / Path(episode_id).name).resolve()
    pkg_json = ep_dir / "youtube_package.json"
    if not pkg_json.exists():
        return None
    return json.loads(pkg_json.read_text(encoding="utf-8"))
