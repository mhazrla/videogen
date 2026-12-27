"""Deterministic Single JSON Prompt Pack (work/editorial_asset_prompts.json) & CLI ingest helpers."""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from src.thumbnail_composer import build_episode_thumbnail

ART_DIRECTION = {
    "style": "Matte Dark Architectural Editorial (National Geographic / DK cutaway print)",
    "background_hex": "#12151C",
    "accent_hex": "#E85D2A",
    "negative_rules": "ZERO text, ZERO labels, ZERO numbers, ZERO arrows, ZERO watermarks, ZERO neon glow",
}

_CAMERA_CMD_RE = re.compile(
    r"\b(?:fast|slow|smooth|steady|tight|wide|dramatic|vertical|horizontal)?\s*"
    r"(?:downward|upward|inward|outward|leftward|rightward)?\s*"
    r"(?:panning|pan|zooming|zoom\s+in|zoom\s+out|zoom|dolly|tilt|tracking\s+shot)\s*"
    r"(?:across|along|down|up|into|onto|toward|towards|over|to|on|at)?\b",
    re.IGNORECASE,
)


def _load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _clean_sentence(text: str) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip())
    s = re.sub(r"\.{2,}", ".", s)
    return s.rstrip(" .")


def _strip_camera_commands(text: str) -> str:
    cleaned = _CAMERA_CMD_RE.sub(" ", text or "")
    cleaned = re.sub(r"\b(?:on|across|along|of)\s+the\s+architectural\s+shaft\s+cutaway\s+(?:showing|spanning)\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.;:-")
    return cleaned


def _zone_rank(desc: str) -> int:
    low = desc.lower()
    if any(k in low for k in ("top", "roof", "machine room", "pulley", "sheave", "hitch", "motor", "upper")):
        return 0
    if any(k in low for k in ("pit", "bottom", "buffer", "spring", "base", "lowest", "foundation")):
        return 3
    if any(k in low for k in ("governor", "jaw", "wedge", "brake", "clamp", "latch", "flyweight", "mechanism", "rail")):
        return 2
    return 1


def _summarize_cutaway_zones(segments: list[dict[str, Any]], topic: str) -> str:
    raw_dirs = [
        str(s.get("visual_direction") or "").strip()
        for s in segments
        if isinstance(s, dict) and s.get("visual_type") == "cutaway_pan" and s.get("visual_direction")
    ]
    seen_norm: set[str] = set()
    zones: list[tuple[int, int, str]] = []
    for idx, raw in enumerate(raw_dirs):
        stripped = _clean_sentence(_strip_camera_commands(raw))
        if not stripped:
            continue
        norm = re.sub(r"[^a-z0-9]+", " ", stripped.lower()).strip()
        if not norm or norm in seen_norm:
            continue
        seen_norm.add(norm)
        zones.append((_zone_rank(stripped), idx, stripped))

    if not zones:
        return f"Continuous vertical structural cross-section of {topic} from top machine room to bottom pit"

    zones.sort(key=lambda item: (item[0], item[1]))
    phrases = [z[2][0].lower() + z[2][1:] if len(z[2]) > 1 else z[2].lower() for z in zones]
    return "From top to bottom: " + "; ".join(phrases)


def _static_pre_action_scene(vdir: str) -> str:
    cleaned = _clean_sentence(vdir)
    if not cleaned:
        return "Tight architectural framing inside the dark shaft just before the mechanical climax"
    return f"Static pre-climax framing poised just before motion begins: {cleaned}"


def build_editorial_prompt_pack(episode_dir: Path) -> Path:
    """Build or refresh work/editorial_asset_prompts.json deterministically (0 LLM calls)."""
    ep_dir = Path(episode_dir).resolve()
    pkg = _load_json(ep_dir / "editorial_script_package.json")
    bp = _load_json(ep_dir / "work" / "render_blueprint.json")
    brief = _load_json(ep_dir / "brief.json")

    ep_id = str(bp.get("episode_id") or brief.get("episode_id") or ep_dir.name)
    title = str(
        (pkg.get("long_form") or {}).get("selected_title")
        or bp.get("title")
        or brief.get("title")
        or ep_id
    )
    topic = str((pkg.get("fact_sheet") or {}).get("topic") or brief.get("topic") or title)

    segments = (pkg.get("long_form") or {}).get("segments") or []

    bp_beats = bp.get("beats") or []
    beats_by_seg: dict[str, list[dict[str, Any]]] = {}
    for b in bp_beats:
        sid = str(b.get("segment_id") or "")
        if sid:
            beats_by_seg.setdefault(sid, []).append(b)

    # 1. Master cutaway (9:16 tall architectural cross-section)
    cutaway_segs = [
        str(s.get("segment_id") or s.get("id"))
        for s in segments
        if s.get("visual_type") == "cutaway_pan"
    ]
    cutaway_rel = "assets/cutaway/master_cutaway.png"
    cutaway_exists = (ep_dir / cutaway_rel).exists()
    cutaway_zones = _summarize_cutaway_zones(segments, topic)
    cutaway_prompt = _clean_sentence(
        f"{ART_DIRECTION['style']}. Single continuous vertical orthographic cross-section, NO split panels, NO collage frames. "
        f"Tall 9:16 architectural cutaway of {topic} on matte dark slate background {ART_DIRECTION['background_hex']}, "
        f"brushed steel and concrete structural layers with burnt-orange highlight accent {ART_DIRECTION['accent_hex']} on the active safety mechanism. "
        f"{cutaway_zones}. "
        f"Strict constraint: {ART_DIRECTION['negative_rules']}"
    ) + "."

    # 2. Hero clips (16:9 Veo 3.1 start frame + motion prompt)
    hero_clips: list[dict[str, Any]] = []
    seen_hero: set[str] = set()
    for s in segments:
        if s.get("visual_type") != "hero_clip":
            continue
        sid = str(s.get("segment_id") or s.get("id") or "")
        if not sid or sid in seen_hero:
            continue
        seen_hero.add(sid)

        seg_beats = beats_by_seg.get(sid, [])
        beat_indices = [int(b["beat_index"]) for b in seg_beats if "beat_index" in b]
        target_dur = round(sum(float(b.get("duration_sec", 0.0)) for b in seg_beats), 2)
        if target_dur <= 0:
            target_dur = 6.0
        veo_sec = min(8, max(1, round(target_dur)))

        vdir = _clean_sentence(str(s.get("visual_direction") or f"Dramatic mechanical close-up for {topic}"))
        narration = str(s.get("narration") or "").strip()
        exp_rel = f"assets/hero/{sid}.mp4"
        exists = (ep_dir / exp_rel).exists()

        start_frame_prompt = _clean_sentence(
            f"Photorealistic 16:9 cinematic documentary still frame for {topic}. "
            f"{_static_pre_action_scene(vdir)}. "
            f"Moody architectural lighting on dark matte slate {ART_DIRECTION['background_hex']}, "
            f"subtle warm amber rim light {ART_DIRECTION['accent_hex']}, crisp metallic texture, shallow depth of field, 35mm anamorphic lens. "
            f"{ART_DIRECTION['negative_rules']}"
        ) + "."

        motion_prompt = _clean_sentence(
            f"Smooth, physically accurate {veo_sec}-second cinematic documentary action and camera motion: {vdir}. "
            f"Controlled mechanical movement, steady micro-dolly push-in, realistic metal weight and inertia, "
            f"no morphing, no text overlays, 24fps filmic motion blur"
        ) + "."

        hero_clips.append(
            {
                "slot_id": sid,
                "asset_kind": "video_veo",
                "aspect_ratio": "16:9",
                "target_duration_sec": target_dur,
                "beat_indices": beat_indices,
                "expected_path": exp_rel,
                "exists": exists,
                "narration": narration,
                "start_frame_prompt": start_frame_prompt,
                "motion_prompt": motion_prompt,
            }
        )

    # 3. Thumbnail base (16:9) + final overlay metadata (no title or core_paradox)
    packaging = pkg.get("packaging") or {}
    thumb_concept = packaging.get("thumbnail_concept") or {}
    if isinstance(thumb_concept, dict):
        thumb_scene = _clean_sentence(
            str(
                thumb_concept.get("single_scene")
                or thumb_concept.get("focal_element")
                or f"Dramatic close-up of {topic}"
            )
        )
        focal_contrast = _clean_sentence(str(thumb_concept.get("focal_contrast") or ""))
        overlay_text = str(thumb_concept.get("thumbnail_text") or packaging.get("thumbnail_text") or "STILL SAFE?")
    else:
        thumb_scene = _clean_sentence(str(thumb_concept or f"Dramatic close-up of {topic}"))
        focal_contrast = ""
        overlay_text = str(packaging.get("thumbnail_text") or "STILL SAFE?")

    thumb_rel = "assets/thumbnail_base.png"
    thumb_final_rel = "assets/thumbnail_final.png"
    contrast_clause = f" Focal contrast: {focal_contrast}." if focal_contrast else ""
    thumb_prompt = _clean_sentence(
        f"High-contrast 16:9 photographic scene: {thumb_scene}.{contrast_clause} "
        f"Composition rule: keep the upper-left 35% of the frame clean dark negative space ({ART_DIRECTION['background_hex']}) "
        f"for later typography, subject lit sharply on the right/center with crisp metallic highlights and subtle {ART_DIRECTION['accent_hex']} rim light. "
        f"Strict constraint: {ART_DIRECTION['negative_rules']}"
    ) + "."

    pack = {
        "episode_id": ep_id,
        "title": title,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "art_direction": ART_DIRECTION,
        "prompts": {
            "master_cutaway": {
                "slot_id": "master_cutaway",
                "asset_kind": "image",
                "aspect_ratio": "9:16",
                "expected_path": cutaway_rel,
                "exists": cutaway_exists,
                "covered_segments": cutaway_segs,
                "image_prompt": cutaway_prompt,
            },
            "hero_clips": hero_clips,
            "thumbnail": {
                "slot_id": "thumbnail_base",
                "asset_kind": "image",
                "aspect_ratio": "16:9",
                "expected_path": thumb_rel,
                "final_output_path": thumb_final_rel,
                "exists": (ep_dir / thumb_rel).exists(),
                "overlay_text": overlay_text,
                "image_prompt": thumb_prompt,
            },
        },
    }

    out_path = ep_dir / "work" / "editorial_asset_prompts.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(pack, indent=2, ensure_ascii=False), encoding="utf-8")
    return out_path


def format_prompts_terminal(
    pack: dict[str, Any],
    slot: Optional[str] = None,
    only_missing: bool = False,
) -> str:
    """Render editorial_asset_prompts.json in a clean copy-pasteable CLI format."""
    prompts = pack.get("prompts") or {}
    items: list[dict[str, Any]] = []
    mc = prompts.get("master_cutaway")
    if isinstance(mc, dict):
        items.append(mc)
    for hc in prompts.get("hero_clips") or []:
        if isinstance(hc, dict):
            items.append(hc)
    th = prompts.get("thumbnail")
    if isinstance(th, dict):
        items.append(th)

    if slot:
        items = [it for it in items if str(it.get("slot_id")) == slot]
    if only_missing:
        items = [it for it in items if not bool(it.get("exists"))]

    lines: list[str] = [
        f"=== EDITORIAL ASSET PROMPTS: {pack.get('episode_id')} ===",
        f"Title: {pack.get('title')}",
        f"Style: {(pack.get('art_direction') or {}).get('style', '')}",
        "",
    ]
    if not items:
        lines.append("(No matching slots found.)")
        return "\n".join(lines)

    for it in items:
        status = "READY" if it.get("exists") else "MISSING"
        sid = it.get("slot_id")
        kind = it.get("asset_kind")
        ar = it.get("aspect_ratio")
        dur = it.get("target_duration_sec")
        dur_str = f" | duration={dur}s" if dur else ""
        lines.append(f"[{status}] {sid} ({kind}, {ar}{dur_str}) -> {it.get('expected_path')}")
        if dur and float(dur) > 9.0:
            lines.append(
                f"  [WARNING] target_duration_sec ({dur}s) > 9.0s (Veo 3.1 max ~8s); consider splitting beat to cutaway_pan."
            )
        if it.get("narration"):
            lines.append(f"  Narration: {it['narration']}")
        if it.get("image_prompt"):
            lines.append("  IMAGE PROMPT:")
            lines.append(f"  {it['image_prompt']}")
        if it.get("start_frame_prompt"):
            lines.append("  START FRAME PROMPT:")
            lines.append(f"  {it['start_frame_prompt']}")
        if it.get("motion_prompt"):
            lines.append("  MOTION PROMPT:")
            lines.append(f"  {it['motion_prompt']}")
        if it.get("overlay_text"):
            lines.append(f"  THUMBNAIL OVERLAY TEXT: {it['overlay_text']} -> {it.get('final_output_path')}")
        lines.append("")
    return "\n".join(lines)


def _slot_expected_rel_path(pack: dict[str, Any], slot_id: str) -> Optional[str]:
    prompts = pack.get("prompts") or {}
    mc = prompts.get("master_cutaway") or {}
    if mc.get("slot_id") == slot_id:
        return mc.get("expected_path")
    th = prompts.get("thumbnail") or {}
    if th.get("slot_id") == slot_id:
        return th.get("expected_path")
    for hc in prompts.get("hero_clips") or []:
        if hc.get("slot_id") == slot_id:
            return hc.get("expected_path")
    if slot_id.startswith("S"):
        return f"assets/hero/{slot_id}.mp4"
    if slot_id == "master_cutaway":
        return "assets/cutaway/master_cutaway.png"
    if slot_id == "thumbnail_base":
        return "assets/thumbnail_base.png"
    return None


def ingest_editorial_assets(
    episode_dir: Path,
    mappings: dict[str, Path],
) -> dict[str, Any]:
    """Copy downloaded assets into expected slot paths and sync prompt pack + render_blueprint.json."""
    ep_dir = Path(episode_dir).resolve()
    prompts_path = ep_dir / "work" / "editorial_asset_prompts.json"
    if not prompts_path.exists():
        build_editorial_prompt_pack(ep_dir)
    pack = _load_json(prompts_path)

    ingested: list[dict[str, str]] = []
    thumbnail_final: Optional[Path] = None

    for slot_id, src_path in mappings.items():
        src = Path(src_path).expanduser().resolve()
        if not src.exists():
            raise FileNotFoundError(f"Source file for slot '{slot_id}' not found: {src}")
        exp_rel = _slot_expected_rel_path(pack, slot_id)
        if not exp_rel:
            raise ValueError(f"Unknown slot_id: {slot_id!r}")
        dst = (ep_dir / exp_rel).resolve()
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src != dst:
            if dst.suffix.lower() == ".png" and src.suffix.lower() in {".jpg", ".jpeg", ".webp"}:
                from PIL import Image

                with Image.open(src) as im:
                    im.save(dst, format="PNG")
            else:
                shutil.copy2(src, dst)
        ingested.append({"slot_id": slot_id, "src": str(src), "dst": str(dst)})
        if slot_id == "thumbnail_base":
            thumbnail_final = build_episode_thumbnail(ep_dir)

    # Refresh prompt pack exists flags
    refreshed_pack_path = build_editorial_prompt_pack(ep_dir)

    # Refresh render_blueprint.json if present
    bp_path = ep_dir / "work" / "render_blueprint.json"
    if bp_path.exists() and (ep_dir / "visual_plan.json").exists():
        from src.render_blueprint import sync_blueprint_to_visual_plan

        sync_blueprint_to_visual_plan(ep_dir)

    return {
        "episode_id": ep_dir.name,
        "ingested": ingested,
        "prompts_path": str(refreshed_pack_path),
        "thumbnail_final": str(thumbnail_final) if thumbnail_final else None,
    }
