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


def collect_unique_attributions(plan: VisualPlan) -> list[dict[str, str]]:
    """Collect unique public domain attributions from vault/media/*.meta.json."""
    vault_media = cfg.PROJECT_ROOT / "vault" / "media"
    seen: set[str] = set()
    items: list[dict[str, str]] = []
    for beat in plan.beats:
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
    for raw in tags:
        t = re.sub(r"\s+", " ", str(raw)).strip().strip(",")
        if not t or t.lower() in {k.lower() for k in kept}:
            continue
        candidate = ", ".join([*kept, t])
        if len(candidate) <= 500:
            kept.append(t)
        else:
            break
    return kept, ", ".join(kept)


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
    attributions = collect_unique_attributions(plan)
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

Return ONLY valid JSON:
{{
  "titles": ["Title 1", "Title 2", "Title 3", "Title 4", "Title 5"],
  "seo_intro": "{'2-sentence punchy Shorts caption' if is_shorts else '2-paragraph engaging SEO description hook'}",
  "hashtags": ["#Shorts", "#History", "#Documentary"],
  "tags": ["tag1", "tag2", "tag3", "tag4", "tag5", "tag6", "tag7", "tag8"],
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

    kept_tags, tags_csv = clamp_tags_500([str(t) for t in llm_data.get("tags", [])])
    seo_intro = str(llm_data.get("seo_intro", brief.topic)).strip()
    pinned_comment = str(llm_data.get("pinned_comment", "")).strip()

    attr_lines = [
        f"- {a['source_name']} | {a['title']} (by {a['creator']}) — {a['license']} | {a['url']}"
        for a in attributions
    ]
    attr_block = "\n".join(attr_lines) if attr_lines else "- Public domain archival sources."

    if is_shorts:
        full_description = f"{seo_intro}\n\n{' '.join(hashtags)}"
        pinned_with_credits = f"{pinned_comment}\n\nArchival Sources:\n{attr_block}"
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
