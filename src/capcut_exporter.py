"""CapCut PC Draft Exporter: generates self-contained multi-track draft_content.json & draft_meta_info.json."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

from src.audio_mastering import build_3layer_audio_master
from src.cinematic_polish import ensure_soft_vignette_overlay
from src.editorial_router import clamp_hud_text
from src.font_manager import get_font_family_name, get_subtitle_font
from src.overlay_builder import resolve_canvas_size
from src.schemas import BriefConfig, VisualPlan
from src.subtitle_styler import (
    build_capcut_richtext_spans,
    build_karaoke_capcut_styles,
    build_karaoke_chunks,
    hex_to_rgb_float,
    load_or_estimate_word_timestamps,
    wrap_subtitle_lines,
)

try:
    import pysrt
except Exception:
    pysrt = None

logger = logging.getLogger("src.capcut_exporter")

US_PER_SEC = 1_000_000


def _uid() -> str:
    return str(uuid.uuid4()).upper()


def _to_us(sec: float) -> int:
    return max(0, int(round(float(sec) * US_PER_SEC)))


def _slugify(raw: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "_", (raw or "episode").strip()).strip("_")
    return s[:48] or "episode"


def _copy_or_hardlink(src: Path, dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and dst.stat().st_size == src.stat().st_size:
        return dst
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)
    return dst


def _default_segment_fields(
    material_id: str,
    start_us: int,
    dur_us: int,
    src_dur_us: int,
    x_pos: float = 0.0,
    y_pos: float = 0.0,
    is_text: bool = False,
    render_index: int = 0,
) -> dict[str, Any]:
    return {
        "id": _uid(),
        "material_id": material_id,
        "source_timerange": None if is_text else {"start": 0, "duration": max(1, src_dur_us)},
        "target_timerange": {"start": max(0, start_us), "duration": max(1, dur_us)},
        "speed": 1.0,
        "volume": 1.0,
        "visible": True,
        "render_index": render_index,
        "extra_material_refs": [],
        "clip": {
            "alpha": 1.0,
            "flip": {"horizontal": False, "vertical": False},
            "rotation": 0.0,
            "scale": {"x": 1.0, "y": 1.0},
            "transform": {"x": x_pos, "y": y_pos},
        },
    }


def _make_text_material(
    text: str,
    font_size: float = 10.0,
    mat_type: str = "subtitle",
    alignment: int = 1,
    styles: list[dict[str, Any]] | None = None,
    font_path: str = "",
    letter_spacing: float = 0.0,
    line_max_width: float = 0.78,
    background_alpha: float = 0.0,
    background_color: str = "",
    background_style: int = 0,
    background_round_radius: float = 0.0,
    has_shadow: bool = True,
    shadow_alpha: float = 0.85,
    shadow_color: str = "#000000",
    shadow_distance: float = 4.0,
    shadow_smoothing: float = 0.35,
) -> dict[str, Any]:
    mid = _uid()
    resolved_styles = styles or [
        {
            "fill": {
                "alpha": 1.0,
                "content": {
                    "render_type": "solid",
                    "solid": {"alpha": 1.0, "color": [0.97, 0.98, 0.99]},
                },
            },
            "font": {"id": "", "path": font_path},
            "strokes": [
                {
                    "alpha": 1.0,
                    "content": {
                        "render_type": "solid",
                        "solid": {"alpha": 1.0, "color": [0.04, 0.06, 0.10]},
                    },
                    "width": 0.05,
                }
            ],
            "range": [0, len(text)],
            "size": font_size,
            "useLetterColor": True,
        }
    ]
    content_obj = {
        "styles": resolved_styles,
        "text": text,
    }
    fonts_list = (
        [
            {
                "id": _uid(),
                "resource_id": "",
                "third_resource_id": "",
                "category_id": "",
                "category_name": "",
                "source_platform": 0,
                "path": font_path,
                "effect_id": "",
                "title": get_font_family_name(Path(font_path)) if font_path else "",
                "team_id": "",
                "file_uri": "",
                "request_id": "",
            }
        ]
        if font_path
        else []
    )
    return {
        "id": mid,
        "type": mat_type,
        "add_type": 1 if mat_type == "subtitle" else 0,
        "alignment": alignment,
        "background_alpha": background_alpha,
        "background_color": background_color,
        "background_style": background_style,
        "background_round_radius": background_round_radius,
        "background_width": 0.14,
        "background_height": 0.14,
        "base_content": "",
        "border_alpha": 0.85,
        "border_color": "#0A0F1A",
        "border_width": 0.05,
        "check_flag": 39,
        "content": json.dumps(content_obj, ensure_ascii=False),
        "font_name": get_font_family_name(Path(font_path)) if font_path else "",
        "font_path": font_path,
        "font_size": font_size,
        "fonts": fonts_list,
        "force_apply_line_max_width": True,
        "global_alpha": 1.0,
        "has_shadow": has_shadow,
        "is_rich_text": False,
        "letter_spacing": letter_spacing,
        "line_feed": 1,
        "line_max_width": line_max_width,
        "line_spacing": 0.22,
        "recognize_text": text if mat_type == "subtitle" else "",
        "shadow_alpha": shadow_alpha,
        "shadow_angle": -45.0,
        "shadow_color": shadow_color,
        "shadow_distance": shadow_distance,
        "shadow_smoothing": shadow_smoothing,
        "text_alpha": 1.0,
        "text_color": "#f7f9fc",
        "text_size": 30,
        "typesetting": 0,
        "use_effect_default_color": False,
    }


def _resolve_typography_options(brief: BriefConfig) -> dict[str, Any]:
    """Load subtitle typography preferences from matching ChannelProfile if available."""
    opts: dict[str, Any] = {
        "subtitle_font": brief.font_preset or "Montserrat",
        "subtitle_accent_color": "#F59E0B",
        "subtitle_highlight_enabled": True,
        "subtitle_bg_pill": True,
    }
    try:
        from studio.profiles import PROFILES_DIR, ChannelProfile

        candidates = []
        if brief.style_preset_id:
            candidates.append(PROFILES_DIR / f"{brief.style_preset_id}.json")
        candidates.append(PROFILES_DIR / "mega_engineering_main.json")
        for cand in candidates:
            if cand.exists():
                prof = ChannelProfile.model_validate_json(cand.read_text(encoding="utf-8"))
                opts["subtitle_font"] = brief.font_preset or prof.subtitle_font
                opts["subtitle_accent_color"] = prof.subtitle_accent_color
                opts["subtitle_highlight_enabled"] = prof.subtitle_highlight_enabled
                opts["subtitle_bg_pill"] = prof.subtitle_bg_pill
                break
    except Exception:
        pass
    return opts


def export_capcut_draft(
    episode_dir: Path,
    copy_to_capcut: bool = False,
    capcut_projects_root: Path | None = None,
    include_subtitles: bool | None = None,
    subtitle_mode: str | None = None,
) -> dict[str, Any]:
    """Export an episode into a self-contained CapCut PC Draft folder."""
    ep_dir = episode_dir.resolve()
    brief_path = ep_dir / "brief.json"
    plan_path = ep_dir / "visual_plan.json"
    vo_wav = ep_dir / "vo.wav"
    srt_path = ep_dir / "narasi.srt"
    work_dir = ep_dir / "work"

    if not brief_path.exists() or not plan_path.exists():
        raise FileNotFoundError(f"Missing brief.json or visual_plan.json in {ep_dir}")

    brief = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))
    plan = VisualPlan.model_validate_json(plan_path.read_text(encoding="utf-8"))
    width, height = resolve_canvas_size(brief.canvas_format)

    slug = _slugify(brief.episode_id)
    draft_dir = ep_dir / "capcut_draft" / slug
    media_dir = draft_dir / "media"
    media_dir.mkdir(parents=True, exist_ok=True)

    # Bundle readable fonts into media/fonts/ for CapCut PC
    typo_opts = _resolve_typography_options(brief)
    semi_src = get_subtitle_font("semibold", family=typo_opts["subtitle_font"])
    bold_src = get_subtitle_font("bold", family=typo_opts["subtitle_font"])
    draft_fonts_dir = media_dir / "fonts"
    semi_dst = _copy_or_hardlink(semi_src, draft_fonts_dir / semi_src.name)
    bold_dst = _copy_or_hardlink(bold_src, draft_fonts_dir / bold_src.name)
    base_font_posix = semi_dst.as_posix()
    bold_font_posix = bold_dst.as_posix()
    accent_rgb = hex_to_rgb_float(typo_opts["subtitle_accent_color"])
    is_portrait = height > width

    # Ensure 3-layer audio & global vignette exist
    total_dur = max(1.0, float(plan.total_duration_sec))
    audio_layers: dict[str, Any] = {}
    if vo_wav.exists():
        audio_layers = build_3layer_audio_master(
            ep_dir,
            vo_wav,
            duration_sec=total_dur,
            beats=[b.model_dump() for b in plan.beats],
        )

    vignette_src = ensure_soft_vignette_overlay(brief.canvas_format)
    vignette_dst = _copy_or_hardlink(vignette_src, media_dir / vignette_src.name)

    video_materials: list[dict[str, Any]] = []
    audio_materials: list[dict[str, Any]] = []
    text_materials: list[dict[str, Any]] = []

    main_video_segments: list[dict[str, Any]] = []
    overlay_video_segments: list[dict[str, Any]] = []
    subtitle_segments: list[dict[str, Any]] = []
    badge_chapter_segments: list[dict[str, Any]] = []
    hud_overlay_segments: list[dict[str, Any]] = []

    # 1. Track Video 1 (Main): beat clips + optional end_credits.mp4
    for beat in plan.beats:
        clip_src = work_dir / f"beat_{beat.beat_index:03d}.mp4"
        if not clip_src.exists():
            raise FileNotFoundError(f"Missing beat clip for CapCut export: {clip_src}")
        clip_dst = _copy_or_hardlink(clip_src, media_dir / clip_src.name)
        dur_us = _to_us(beat.duration_sec)
        start_us = _to_us(beat.start_sec)
        mat_id = _uid()
        video_materials.append(
            {
                "id": mat_id,
                "type": "video",
                "path": f"##_draftpath_placeholder_0E685133-18CE-45ED-8CB8-2904A212EC80_##/media/{clip_dst.name}",
                "local_path": str(clip_dst.resolve()),
                "material_name": clip_dst.name,
                "width": width,
                "height": height,
                "duration": dur_us,
            }
        )
        main_video_segments.append(_default_segment_fields(mat_id, start_us, dur_us, dur_us))

        if beat.hud_text and beat.visual_type != "minimal_hud_stat":
            hud_label = clamp_hud_text(beat.hud_text, max_words=4)
            if hud_label:
                hmat = _make_text_material(
                    hud_label,
                    font_size=5.2 if not is_portrait else 6.0,
                    mat_type="text",
                    alignment=2 if not is_portrait else 0,
                    font_path=bold_font_posix,
                    letter_spacing=0.08,
                    background_alpha=0.55,
                    background_color="#0F1115",
                    background_style=1,
                    background_round_radius=0.10,
                )
                text_materials.append(hmat)
                hud_overlay_segments.append(
                    _default_segment_fields(
                        hmat["id"],
                        start_us,
                        dur_us,
                        dur_us,
                        x_pos=0.68 if not is_portrait else -0.52,
                        y_pos=0.82 if not is_portrait else 0.72,
                        is_text=True,
                        render_index=14008,
                    )
                )

        # Track Text 2: archive badge (only if beat MP4 didn't already burn it in) + editorial chapter card (Ch 02+)
        is_diag = beat.asset_type == "motion_diagram" or beat.media_type == "motion_diagram"
        if not is_diag and not brief.show_archive_badge and beat.source_badge_text:
            label = beat.source_badge_text.strip()
            if not label.lower().startswith("source:"):
                label = f"Source: {label}"
            tmat = _make_text_material(
                label,
                font_size=4.8,
                mat_type="text",
                alignment=2,
                font_path=base_font_posix,
                background_alpha=0.45,
                background_color="#080D16",
                background_style=1,
                background_round_radius=0.14,
            )
            text_materials.append(tmat)
            badge_chapter_segments.append(
                _default_segment_fields(
                    tmat["id"],
                    start_us,
                    dur_us,
                    dur_us,
                    x_pos=0.58,
                    y_pos=-0.88,
                    is_text=True,
                    render_index=14005,
                )
            )
        # Skip Chapter 01 at 00:00 so the opening 3-5s visual hook stays clean
        if beat.is_chapter_start and beat.chapter_number >= 2 and beat.chapter_title:
            short_title = " ".join(beat.chapter_title.strip().split()[:5]).upper()
            ch_prefix = f"{beat.chapter_number:02d}  "
            ch_txt = f"{ch_prefix}{short_title}"
            ch_size = 6.0 if not is_portrait else 7.0
            ch_styles = [
                {
                    "fill": {
                        "alpha": 1.0,
                        "content": {
                            "render_type": "solid",
                            "solid": {"alpha": 1.0, "color": list(accent_rgb)},
                        },
                    },
                    "font": {"id": "", "path": bold_font_posix},
                    "strokes": [
                        {
                            "alpha": 1.0,
                            "content": {
                                "render_type": "solid",
                                "solid": {"alpha": 1.0, "color": [0.04, 0.06, 0.10]},
                            },
                            "width": 0.05,
                        }
                    ],
                    "range": [0, len(ch_prefix)],
                    "size": ch_size,
                    "useLetterColor": True,
                },
                {
                    "fill": {
                        "alpha": 1.0,
                        "content": {
                            "render_type": "solid",
                            "solid": {"alpha": 1.0, "color": [0.97, 0.98, 0.99]},
                        },
                    },
                    "font": {"id": "", "path": base_font_posix},
                    "strokes": [
                        {
                            "alpha": 1.0,
                            "content": {
                                "render_type": "solid",
                                "solid": {"alpha": 1.0, "color": [0.04, 0.06, 0.10]},
                            },
                            "width": 0.05,
                        }
                    ],
                    "range": [len(ch_prefix), len(ch_txt)],
                    "size": ch_size,
                    "useLetterColor": True,
                },
            ]
            tmat_ch = _make_text_material(
                ch_txt,
                font_size=ch_size,
                mat_type="text",
                alignment=0,
                styles=ch_styles,
                font_path=bold_font_posix,
                letter_spacing=0.10,
                line_max_width=0.72,
                background_alpha=0.55,
                background_color="#080D16",
                background_style=1,
                background_round_radius=0.12,
            )
            text_materials.append(tmat_ch)
            ch_dur_us = min(max(dur_us, _to_us(3.0)), _to_us(3.0))
            badge_chapter_segments.append(
                _default_segment_fields(
                    tmat_ch["id"],
                    start_us,
                    ch_dur_us,
                    ch_dur_us,
                    x_pos=-0.76,
                    y_pos=0.78,
                    is_text=True,
                    render_index=14010,
                )
            )

    end_credits_src = work_dir / "end_credits.mp4"
    main_end_us = _to_us(total_dur)
    if brief.include_end_credits and end_credits_src.exists():
        ec_dst = _copy_or_hardlink(end_credits_src, media_dir / end_credits_src.name)
        ec_dur_us = _to_us(7.0)
        ec_id = _uid()
        video_materials.append(
            {
                "id": ec_id,
                "type": "video",
                "path": f"##_draftpath_placeholder_0E685133-18CE-45ED-8CB8-2904A212EC80_##/media/{ec_dst.name}",
                "local_path": str(ec_dst.resolve()),
                "material_name": ec_dst.name,
                "width": width,
                "height": height,
                "duration": ec_dur_us,
            }
        )
        main_video_segments.append(_default_segment_fields(ec_id, main_end_us, ec_dur_us, ec_dur_us))

    # 2. Track Video 2 (Overlay): soft_vignette_dark_18.png
    vig_id = _uid()
    video_materials.append(
        {
            "id": vig_id,
            "type": "photo",
            "path": f"##_draftpath_placeholder_0E685133-18CE-45ED-8CB8-2904A212EC80_##/media/{vignette_dst.name}",
            "local_path": str(vignette_dst.resolve()),
            "material_name": vignette_dst.name,
            "width": width,
            "height": height,
            "duration": main_end_us,
        }
    )
    overlay_video_segments.append(_default_segment_fields(vig_id, 0, main_end_us, main_end_us))

    # 3. Track Text 1 (Subtitles): follow 16:9 vs 9:16 policy (False default for 16:9, True karaoke default for 9:16)
    resolved_include_subs = (
        include_subtitles
        if include_subtitles is not None
        else (bool(brief.capcut_include_subtitles) if brief.capcut_include_subtitles is not None else is_portrait)
    )
    resolved_sub_mode = (
        subtitle_mode
        or brief.subtitle_highlight_mode
        or ("karaoke" if is_portrait else "keyword")
    )
    sub_size = 8.5 if is_portrait else 5.5
    sub_y = -0.58 if is_portrait else -0.84
    bg_pill = bool(typo_opts["subtitle_bg_pill"])

    if resolved_include_subs:
        if resolved_sub_mode == "karaoke":
            words = load_or_estimate_word_timestamps(ep_dir)
            frames = build_karaoke_chunks(
                words,
                max_words=4,
                max_chars_per_line=20 if is_portrait else 38,
                max_lines=2,
            )
            prev_end_us = 0
            for frame in frames:
                st_us = max(prev_end_us, _to_us(frame["start"]))
                en_us = max(st_us + 20_000, _to_us(frame["end"]))
                prev_end_us = en_us
                dur_us = en_us - st_us
                sub_styles = build_karaoke_capcut_styles(
                    frame,
                    font_size=sub_size,
                    base_font_path=base_font_posix,
                    bold_font_path=bold_font_posix,
                    accent_rgb=accent_rgb,
                )
                tmat = _make_text_material(
                    frame["text"],
                    font_size=sub_size,
                    mat_type="subtitle",
                    alignment=1,
                    styles=sub_styles,
                    font_path=base_font_posix,
                    line_max_width=0.78,
                    background_alpha=0.45 if bg_pill else 0.0,
                    background_color="#080D16" if bg_pill else "",
                    background_style=1 if bg_pill else 0,
                    background_round_radius=0.18 if bg_pill else 0.0,
                    has_shadow=True,
                    shadow_alpha=0.85,
                    shadow_color="#000000",
                    shadow_distance=4.0,
                    shadow_smoothing=0.35,
                )
                text_materials.append(tmat)
                subtitle_segments.append(
                    _default_segment_fields(
                        tmat["id"],
                        st_us,
                        dur_us,
                        dur_us,
                        x_pos=0.0,
                        y_pos=sub_y,
                        is_text=True,
                        render_index=14000,
                    )
                )
        elif srt_path.exists() and pysrt is not None:
            try:
                subs = pysrt.open(str(srt_path), encoding="utf-8")
                hl_enabled = bool(typo_opts["subtitle_highlight_enabled"]) and resolved_sub_mode != "plain"
                for sub in subs:
                    wrapped = wrap_subtitle_lines(sub.text or "", brief.canvas_format)
                    if not wrapped:
                        continue
                    st_sec = sub.start.ordinal / 1000.0
                    en_sec = sub.end.ordinal / 1000.0
                    mid_sec = 0.5 * (st_sec + en_sec)
                    anchor_phrase = None
                    for b in plan.beats:
                        if b.start_sec <= mid_sec <= b.end_sec and b.anchor_phrase:
                            anchor_phrase = b.anchor_phrase
                            break
                    st_us = _to_us(st_sec)
                    en_us = _to_us(en_sec)
                    dur_us = max(100_000, en_us - st_us)
                    sub_styles = build_capcut_richtext_spans(
                        wrapped,
                        font_size=sub_size,
                        base_font_path=base_font_posix,
                        bold_font_path=bold_font_posix,
                        accent_rgb=accent_rgb,
                        anchor_phrase=anchor_phrase,
                        highlight_enabled=hl_enabled,
                    )
                    tmat = _make_text_material(
                        wrapped,
                        font_size=sub_size,
                        mat_type="subtitle",
                        alignment=1,
                        styles=sub_styles,
                        font_path=base_font_posix,
                        line_max_width=0.78,
                        background_alpha=0.45 if bg_pill else 0.0,
                        background_color="#080D16" if bg_pill else "",
                        background_style=1 if bg_pill else 0,
                        background_round_radius=0.18 if bg_pill else 0.0,
                        has_shadow=True,
                        shadow_alpha=0.85,
                        shadow_color="#000000",
                        shadow_distance=4.0,
                        shadow_smoothing=0.35,
                    )
                    text_materials.append(tmat)
                    subtitle_segments.append(
                        _default_segment_fields(
                            tmat["id"],
                            st_us,
                            dur_us,
                            dur_us,
                            x_pos=0.0,
                            y_pos=sub_y,
                            is_text=True,
                            render_index=14000,
                        )
                    )
            except Exception as exc:
                logger.warning("Failed to parse subtitles for CapCut draft (%s)", exc)

    # 4. Track Audio 1..4 (VO, Sub-Ambience, SFX Transitions, SFX Chapters)
    audio_tracks: list[dict[str, Any]] = []
    audio_specs = [
        ("VO Master (-18 LUFS)", audio_layers.get("vo_m4a"), 1.0),
        ("Sub-Ambience Bed", audio_layers.get("ambience_m4a"), 1.0),
        ("SFX Transitions (cos)", audio_layers.get("sfx_transitions_m4a"), 1.0),
        ("SFX Chapters (chapt)", audio_layers.get("sfx_chapters_m4a"), 1.0),
    ]
    if audio_layers.get("sfx_editorial_m4a"):
        audio_specs.append(("SFX Editorial Cues", audio_layers.get("sfx_editorial_m4a"), 1.0))
    for track_name, src_obj, vol in audio_specs:
        if not src_obj:
            audio_tracks.append({"id": _uid(), "type": "audio", "name": track_name, "segments": []})
            continue
        src_p = Path(src_obj)
        if not src_p.exists():
            audio_tracks.append({"id": _uid(), "type": "audio", "name": track_name, "segments": []})
            continue
        dst_p = _copy_or_hardlink(src_p, media_dir / src_p.name)
        amat_id = _uid()
        audio_materials.append(
            {
                "id": amat_id,
                "type": "extract_music",
                "name": dst_p.name,
                "path": f"##_draftpath_placeholder_0E685133-18CE-45ED-8CB8-2904A212EC80_##/media/{dst_p.name}",
                "local_path": str(dst_p.resolve()),
                "duration": main_end_us,
            }
        )
        seg = _default_segment_fields(amat_id, 0, main_end_us, main_end_us)
        seg["volume"] = vol
        audio_tracks.append({"id": _uid(), "type": "audio", "name": track_name, "segments": [seg]})

    tracks = [
        {"id": _uid(), "type": "video", "name": "Video 1 (Main)", "segments": main_video_segments},
        {"id": _uid(), "type": "video", "name": "Video 2 (Vignette Overlay)", "segments": overlay_video_segments},
    ]
    if resolved_include_subs:
        tracks.append({"id": _uid(), "type": "text", "name": "Text 1 (Subtitles)", "segments": subtitle_segments})
    if hud_overlay_segments:
        tracks.append({"id": _uid(), "type": "text", "name": "Text 2 (Editorial HUD)", "segments": hud_overlay_segments})
    tracks.append({"id": _uid(), "type": "text", "name": "Text 2 (Badges & Chapters)", "segments": badge_chapter_segments})
    tracks.extend(audio_tracks)

    draft_id = _uid()
    total_timeline_us = main_end_us + (_to_us(7.0) if (brief.include_end_credits and end_credits_src.exists()) else 0)

    draft_content = {
        "id": draft_id,
        "version": 360000,
        "fps": 30.0,
        "duration": total_timeline_us,
        "canvas_config": {"width": width, "height": height, "ratio": "9:16" if height > width else "16:9"},
        "materials": {
            "videos": video_materials,
            "audios": audio_materials,
            "texts": text_materials,
        },
        "tracks": tracks,
    }

    now_us = int(time.time() * US_PER_SEC)
    draft_meta_info = {
        "draft_id": draft_id,
        "draft_name": brief.title[:80],
        "draft_fold_path": str(draft_dir.resolve()),
        "draft_root_path": str(draft_dir.parent.resolve()),
        "tm_draft_create": now_us,
        "tm_draft_modified": now_us,
        "tm_duration": total_timeline_us,
        "draft_materials_copied_info": [],
        "cloud_package_completed_time": "",
    }

    content_path = draft_dir / "draft_content.json"
    meta_path = draft_dir / "draft_meta_info.json"
    content_path.write_text(json.dumps(draft_content, indent=2, ensure_ascii=False), encoding="utf-8")
    meta_path.write_text(json.dumps(draft_meta_info, indent=2, ensure_ascii=False), encoding="utf-8")

    copied_to: str | None = None
    if copy_to_capcut:
        root = capcut_projects_root
        if root is None:
            local_app = os.getenv("LOCALAPPDATA", "")
            if local_app:
                root = Path(local_app) / "CapCut" / "User Data" / "Projects" / "com.lveditor.draft"
        if root and root.exists():
            dest_proj = root / slug
            if dest_proj.exists():
                shutil.rmtree(dest_proj)
            shutil.copytree(draft_dir, dest_proj)
            copied_to = str(dest_proj)
            logger.info("Copied CapCut draft to %s", dest_proj)
        else:
            logger.warning("CapCut projects folder not found (%s); kept local draft at %s", root, draft_dir)

    logger.info("Exported CapCut draft -> %s (%d media files)", draft_dir, len(list(media_dir.iterdir())))
    return {
        "draft_dir": str(draft_dir),
        "draft_content_json": str(content_path),
        "draft_meta_info_json": str(meta_path),
        "media_dir": str(media_dir),
        "media_count": len(list(media_dir.iterdir())),
        "copied_to_capcut": copied_to,
    }
