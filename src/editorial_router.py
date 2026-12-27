"""Editorial Visual & Audio Router for Scale & Mechanics Editorial mode (80/20 workflow)."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Optional

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from src.ffmpeg_utils import detect_best_h264_encoder, run_ffmpeg_with_hw_fallback
from src.font_manager import get_subtitle_font
from src.overlay_builder import resolve_canvas_size
from src.schemas import BriefConfig, OutlineData

logger = logging.getLogger("src.editorial_router")

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".webm")
AUDIO_EXTS = (".wav", ".mp3", ".m4a", ".ogg", ".flac")

_MATTE_BG = (15, 17, 21)       # #0F1115
_BORDER_INK = (45, 55, 72)     # subtle slate border
_ACCENT_AMBER = (217, 119, 6)  # #D97706 single muted amber accent
_TEXT_WHITE = (241, 245, 249)  # #F1F5F9
_TEXT_MUTED = (148, 163, 184)  # #94A3B8


def is_editorial_mode(
    brief: Optional[BriefConfig] = None,
    outline: Optional[OutlineData] = None,
) -> bool:
    """Return True when Scale & Mechanics Editorial mode is active."""
    if brief is not None and brief.narrative_style == "scale_mechanics_editorial":
        return True
    if outline is not None and (outline.editorial_mode or outline.disable_remotion_diagrams):
        return True
    return False


def align_beats_to_editorial_segments_monotonic(
    beats: list[Any],
    segs: list[Any],
) -> list[Any]:
    """Map ordered Whisper beats to ordered editorial_segments strictly monotonically (non-decreasing)."""
    if not beats or not segs:
        return []
    n_segs = len(segs)
    seg_w = [max(1, len(str(getattr(s, "narration", "")).split())) for s in segs]
    total_seg_w = max(1, sum(seg_w))
    seg_cum_end: list[int] = []
    acc = 0
    for w in seg_w:
        acc += w
        seg_cum_end.append(acc)

    beat_w = [max(1, len(str(getattr(b, "narration_text", "")).split())) for b in beats]
    total_beat_w = max(1, sum(beat_w))

    mapped: list[Any] = []
    seg_cursor = 0
    beat_acc = 0
    for idx, b in enumerate(beats):
        mid_prog = (beat_acc + beat_w[idx] * 0.5) / total_beat_w
        beat_acc += beat_w[idx]
        target_pos = mid_prog * total_seg_w

        target_idx = seg_cursor
        while target_idx < n_segs - 1 and seg_cum_end[target_idx] < target_pos:
            target_idx += 1

        b_words = set(re.findall(r"[a-z0-9]{3,}", str(getattr(b, "narration_text", "")).lower()))
        hi = min(n_segs, max(seg_cursor + 3, target_idx + 2))
        best_idx = max(seg_cursor, target_idx)
        best_score = -1.0
        for cand_i in range(seg_cursor, hi):
            s_words = set(re.findall(r"[a-z0-9]{3,}", str(getattr(segs[cand_i], "narration", "")).lower()))
            ov = len(b_words & s_words)
            dist_pen = 0.25 * abs(cand_i - target_idx)
            score = ov - dist_pen
            if score > best_score:
                best_score = score
                best_idx = cand_i

        # Only jump ahead past target_idx + 1 if there is strong lexical overlap (>= 3 words)
        if best_idx > target_idx + 1:
            cand_words = set(re.findall(r"[a-z0-9]{3,}", str(getattr(segs[best_idx], "narration", "")).lower()))
            if len(b_words & cand_words) < 3:
                best_idx = max(seg_cursor, target_idx)

        seg_cursor = max(seg_cursor, best_idx)
        mapped.append(segs[seg_cursor])

    return mapped


_HUD_TRAILING_STOPWORDS = frozenset({
    "A", "AN", "THE", "OF", "TO", "IN", "ON", "WITH", "FOR", "LIKE", "AND", "OR", "AS", "BY",
})


def clamp_hud_text(raw: Optional[str], max_words: int = 4) -> str:
    """Clamp HUD text to at most `max_words` clean uppercase words, rejecting dangling stop-words."""
    cleaned = re.sub(r"\s+", " ", (raw or "").strip())
    if not cleaned:
        return ""
    words = cleaned.split(" ")[: max(1, int(max_words))]
    if not words:
        return ""
    last_clean = re.sub(r"[^A-Za-z0-9]+$", "", words[-1]).upper()
    if last_clean in _HUD_TRAILING_STOPWORDS:
        return ""
    return " ".join(words).upper()


_CUTAWAY_NEXT_MOTION: dict[str, str] = {
    "pan_top": "zoom_in",
    "pan_bottom": "zoom_in",
    "zoom_in": "slow_zoom_in",
    "slow_zoom_in": "pan_bottom",
    "pan_left": "pan_right",
    "pan_right": "pan_left",
}


def choose_cutaway_motion(
    visual_direction: Optional[str],
    prev_motion: Optional[str] = None,
) -> str:
    """Pick a deterministic 2.5D pan/zoom direction from editorial visual_direction keywords."""
    low = (visual_direction or "").lower()
    if re.search(r"\b(top|roof|upper|crown|peak|sky|ceiling)\b", low):
        chosen = "pan_top"
    elif re.search(r"\b(pit|bottom|base|foundation|under|floor|ground|shaft)\b", low):
        chosen = "pan_bottom"
    elif re.search(r"\b(zoom|tight|close|detail|micro|macro|focus)\b", low):
        chosen = "zoom_in"
    elif re.search(r"\bleft\b", low):
        chosen = "pan_left"
    elif re.search(r"\bright\b", low):
        chosen = "pan_right"
    else:
        chosen = "slow_zoom_in"

    if prev_motion and chosen == prev_motion:
        chosen = _CUTAWAY_NEXT_MOTION.get(chosen, "zoom_in")
    return chosen


def resolve_editorial_slot_asset(
    episode_dir: Path,
    segment_id: str,
    visual_type: str,
) -> tuple[Optional[Path], str]:
    """Resolve local manual asset for hero_clip or cutaway_pan, returning (found_path, expected_rel_path)."""
    ep_dir = Path(episode_dir)
    seg = (segment_id or "S01").strip()
    if visual_type == "hero_clip":
        expected = f"assets/hero/{seg}.mp4"
        hero_dir = ep_dir / "assets" / "hero"
        for ext in (".mp4", ".mov"):
            cand = hero_dir / f"{seg}{ext}"
            if cand.exists() and cand.is_file():
                return cand, expected
        return None, expected

    if visual_type == "cutaway_pan":
        expected = "assets/cutaway/master_cutaway.png"
        cut_dir = ep_dir / "assets" / "cutaway"
        for ext in IMAGE_EXTS:
            cand = cut_dir / f"{seg}{ext}"
            if cand.exists() and cand.is_file():
                return cand, expected
        for ext in IMAGE_EXTS:
            cand = cut_dir / f"master_cutaway{ext}"
            if cand.exists() and cand.is_file():
                return cand, expected
        return None, expected

    return None, ""


def resolve_sfx_cue_file(sfx_cue: str, search_dirs: list[Path]) -> Optional[Path]:
    """Resolve an sfx_cue name against local SFX directories using stem & token matching."""
    cue_norm = re.sub(r"[^a-z0-9]+", "_", (sfx_cue or "").lower()).strip("_")
    if not cue_norm:
        return None
    cue_tokens = {
        tok
        for tok in cue_norm.split("_")
        if len(tok) >= 3 and tok not in {"sfx", "cue", "sound", "audio", "the", "and"}
    }

    candidates: list[Path] = []
    for d in search_dirs:
        if d.exists() and d.is_dir():
            for f in sorted(d.iterdir()):
                if f.is_file() and f.suffix.lower() in AUDIO_EXTS:
                    candidates.append(f)

    if not candidates:
        return None

    # Pass 1: exact or strong substring stem match
    for f in candidates:
        stem = re.sub(r"[^a-z0-9]+", "_", f.stem.lower()).strip("_")
        if stem == cue_norm:
            return f
    for f in candidates:
        stem = re.sub(r"[^a-z0-9]+", "_", f.stem.lower()).strip("_")
        if len(stem) >= 4 and (cue_norm in stem or stem in cue_norm):
            return f

    # Pass 2: token overlap
    if not cue_tokens:
        return None
    best_path: Optional[Path] = None
    best_score = 0
    for f in candidates:
        stem = re.sub(r"[^a-z0-9]+", "_", f.stem.lower()).strip("_")
        stem_tokens = {t for t in stem.split("_") if len(t) >= 3}
        overlap = len(cue_tokens & stem_tokens)
        if overlap > best_score:
            best_score = overlap
            best_path = f
    return best_path if best_score >= 1 else None


def _dedup_missing_visuals(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge duplicate missing_visuals entries sharing the same segment_id."""
    merged: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for item in items:
        seg_id = str(item.get("segment_id") or "").strip()
        if not seg_id:
            continue
        dur = float(item.get("target_duration_sec") or 0.0)
        nar = re.sub(r"\s+", " ", str(item.get("narration") or "").strip())
        if seg_id not in merged:
            order.append(seg_id)
            merged[seg_id] = {
                "segment_id": seg_id,
                "visual_type": item.get("visual_type", ""),
                "narration": nar,
                "visual_direction": item.get("visual_direction", ""),
                "target_duration_sec": round(dur, 3),
                "expected_path": item.get("expected_path", ""),
            }
        else:
            cur = merged[seg_id]
            cur["target_duration_sec"] = round(float(cur["target_duration_sec"]) + dur, 3)
            if nar and nar not in cur["narration"]:
                cur["narration"] = f"{cur['narration']} {nar}".strip()
    return [merged[k] for k in order]


def _dedup_missing_sfx(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate missing_sfx entries by unique sfx_cue, preserving timestamps & segment_ids."""
    merged: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for item in items:
        cue = str(item.get("sfx_cue") or "").strip()
        if not cue:
            continue
        clean_slug = re.sub(r"[^a-z0-9_]+", "_", cue.lower()).strip("_") or "sfx"
        seg_id = str(item.get("segment_id") or "").strip()
        ts = item.get("start_sec")
        if cue not in merged:
            order.append(cue)
            merged[cue] = {
                "sfx_cue": cue,
                "expected_path": f"assets/sfx/{clean_slug}.wav",
                "segment_ids": [seg_id] if seg_id else [],
                "timestamps": [round(float(ts), 3)] if ts is not None else [],
            }
        else:
            cur = merged[cue]
            if seg_id and seg_id not in cur["segment_ids"]:
                cur["segment_ids"].append(seg_id)
            if ts is not None:
                ts_r = round(float(ts), 3)
                if ts_r not in cur["timestamps"]:
                    cur["timestamps"].append(ts_r)
        for existing_seg in item.get("segment_ids") or []:
            if existing_seg and existing_seg not in merged[cue]["segment_ids"]:
                merged[cue]["segment_ids"].append(existing_seg)
        for existing_ts in item.get("timestamps") or []:
            ts_r = round(float(existing_ts), 3)
            if ts_r not in merged[cue]["timestamps"]:
                merged[cue]["timestamps"].append(ts_r)
    return [merged[k] for k in order]


def write_manual_assets_manifest(
    episode_dir: Path,
    missing_visuals: Optional[list[dict[str, Any]]] = None,
    missing_sfx: Optional[list[dict[str, Any]]] = None,
) -> Path:
    """Merge, deduplicate, and write work/manual_assets_manifest.json for the 80/20 workflow."""
    work_dir = Path(episode_dir) / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = work_dir / "manual_assets_manifest.json"

    data: dict[str, Any] = {
        "episode_id": Path(episode_dir).name,
        "missing_visuals": [],
        "missing_sfx": [],
    }
    if manifest_path.exists():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data.update(loaded)
        except Exception:
            pass

    if missing_visuals is not None:
        data["missing_visuals"] = _dedup_missing_visuals(list(missing_visuals))
    else:
        data["missing_visuals"] = _dedup_missing_visuals(data.get("missing_visuals") or [])

    if missing_sfx is not None:
        data["missing_sfx"] = _dedup_missing_sfx(list(missing_sfx))
    else:
        data["missing_sfx"] = _dedup_missing_sfx(data.get("missing_sfx") or [])

    manifest_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return manifest_path


def _load_font(size: int, weight: str = "bold", family: Optional[str] = None) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        fpath = get_subtitle_font(weight=weight, family=family or "Montserrat")
        return ImageFont.truetype(str(fpath), size)
    except Exception:
        return ImageFont.load_default()


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
    words = (text or "").split()
    if not words:
        return []
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        test = f"{cur} {w}"
        bbox = draw.textbbox((0, 0), test, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            cur = test
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines


def render_editorial_placeholder_png(
    segment_id: str,
    visual_type: str,
    visual_direction: str,
    out_png: Path,
    width: int,
    height: int,
    font_preset: Optional[str] = None,
) -> Path:
    """Render a clean matte dark editorial placeholder card (e.g. HERO SLOT: S01)."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (width, height), _MATTE_BG)
    draw = ImageDraw.Draw(img)

    pad = max(48, int(min(width, height) * 0.06))
    draw.rectangle(
        [pad, pad, width - pad, height - pad],
        outline=_BORDER_INK,
        width=2,
    )

    slot_prefix = "HERO SLOT" if visual_type == "hero_clip" else "CUTAWAY SLOT"
    title = f"{slot_prefix}: {segment_id.upper()}"
    title_sz = max(36, int(min(width, height) * 0.052))
    sub_sz = max(22, int(min(width, height) * 0.025))
    title_font = _load_font(title_sz, weight="bold", family=font_preset)
    sub_font = _load_font(sub_sz, weight="semibold", family=font_preset)

    tb = draw.textbbox((0, 0), title, font=title_font)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    cx = width // 2
    cy = int(height * 0.44)
    draw.text((cx - tw // 2, cy - th // 2), title, fill=_TEXT_WHITE, font=title_font)

    line_w = min(int(width * 0.24), max(140, tw))
    line_y = cy + th // 2 + 24
    draw.rectangle([cx - line_w // 2, line_y, cx + line_w // 2, line_y + 3], fill=_ACCENT_AMBER)

    lines = _wrap_text(draw, visual_direction or "Replace slot in CapCut PC or assets/", sub_font, int(width * 0.72))[:3]
    y_cur = line_y + 24
    for ln in lines:
        lb = draw.textbbox((0, 0), ln, font=sub_font)
        lw, lh = lb[2] - lb[0], lb[3] - lb[1]
        draw.text((cx - lw // 2, y_cur), ln, fill=_TEXT_MUTED, font=sub_font)
        y_cur += lh + 10

    img.save(out_png)
    return out_png


def render_minimal_hud_stat_png(
    hud_text: str,
    out_png: Path,
    width: int,
    height: int,
    bg_image: Optional[Path] = None,
    font_preset: Optional[str] = None,
) -> Path:
    """Render a clean 1-line minimal editorial HUD typography card (max 4 words, zero neon glow)."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    clamped = clamp_hud_text(hud_text, max_words=4) or "KEY METRIC"

    if bg_image and bg_image.exists():
        try:
            with Image.open(bg_image) as im:
                rgb = im.convert("RGB")
                src_w, src_h = rgb.size
                scale = max(width / max(1, src_w), height / max(1, src_h))
                nw, nh = int(round(src_w * scale)), int(round(src_h * scale))
                resized = rgb.resize((nw, nh), Image.Resampling.LANCZOS)
                left = max(0, (nw - width) // 2)
                top = max(0, (nh - height) // 2)
                cropped = resized.crop((left, top, left + width, top + height))
                img = ImageEnhance.Brightness(cropped).enhance(0.22)
        except Exception:
            img = Image.new("RGB", (width, height), _MATTE_BG)
    else:
        img = Image.new("RGB", (width, height), _MATTE_BG)

    draw = ImageDraw.Draw(img)
    font_sz = max(48, int(min(width, height) * (0.082 if width > height else 0.068)))
    font = _load_font(font_sz, weight="bold", family=font_preset)

    # Wrap up to 2 lines and shrink font if any line exceeds 82% width
    max_w = int(width * 0.82)
    lines = _wrap_text(draw, clamped, font, max_w)
    while font_sz > 28:
        lines = _wrap_text(draw, clamped, font, max_w)
        too_wide = any(
            (draw.textbbox((0, 0), ln, font=font)[2] - draw.textbbox((0, 0), ln, font=font)[0]) > max_w
            for ln in lines
        )
        if len(lines) <= 2 and not too_wide:
            break
        font_sz -= 4
        font = _load_font(font_sz, weight="bold", family=font_preset)

    text_block = "\n".join(lines) if lines else clamped
    spacing = max(10, int(font_sz * 0.18))
    probe_bbox = draw.multiline_textbbox((0, 0), text_block, font=font, align="center", spacing=spacing)
    tw = probe_bbox[2] - probe_bbox[0]
    th = probe_bbox[3] - probe_bbox[1]

    cx, cy = width // 2, height // 2 - 12
    text_x = cx - tw // 2 - probe_bbox[0]
    text_y = cy - th // 2 - probe_bbox[1]
    draw.multiline_text((text_x, text_y), text_block, fill=_TEXT_WHITE, font=font, align="center", spacing=spacing)

    actual_bbox = draw.multiline_textbbox((text_x, text_y), text_block, font=font, align="center", spacing=spacing)
    text_bottom = actual_bbox[3]

    accent_w = min(int(width * 0.30), max(120, int(tw * 0.55)))
    accent_y = text_bottom + 24
    draw.rectangle([cx - accent_w // 2, accent_y, cx + accent_w // 2, accent_y + 4], fill=_ACCENT_AMBER)

    img.save(out_png)
    return out_png


def render_editorial_hud_badge_png(
    hud_text: str,
    out_png: Path,
    canvas_format: str = "landscape",
    font_preset: Optional[str] = None,
) -> Path:
    """Render a minimal non-blocking corner HUD badge on a transparent RGBA canvas."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    w, h = resolve_canvas_size(canvas_format)
    clamped = clamp_hud_text(hud_text, max_words=4)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    if not clamped:
        img.save(out_png)
        return out_png

    draw = ImageDraw.Draw(img)
    font_sz = 26 if w > h else 28
    font = _load_font(font_sz, weight="bold", family=font_preset)
    tb = draw.textbbox((0, 0), clamped, font=font)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]

    pad_x, pad_y = 18, 11
    box_w = tw + pad_x * 2 + 8
    box_h = th + pad_y * 2
    if w > h:
        x0 = w - 56 - box_w
        y0 = 48
    else:
        x0 = 48
        y0 = 88

    draw.rounded_rectangle(
        [x0, y0, x0 + box_w, y0 + box_h],
        radius=6,
        fill=(15, 17, 21, 200),
        outline=(45, 55, 72, 220),
        width=1,
    )
    draw.rectangle([x0, y0 + 6, x0 + 4, y0 + box_h - 6], fill=(*_ACCENT_AMBER, 255))
    draw.text((x0 + pad_x + 4, y0 + pad_y - 2), clamped, fill=(*_TEXT_WHITE, 255), font=font)
    img.save(out_png)
    return out_png


def render_cutaway_pan_clip(
    image_path: Path,
    out_mp4: Path,
    duration_sec: float,
    width: int,
    height: int,
    motion: str = "slow_zoom_in",
    fps: int = 30,
    encoder: str = "auto",
    draft: bool = False,
) -> Path:
    """Render a RAM-safe 2.5D pan/zoom MP4 clip from a cutaway image via FFmpeg."""
    if not image_path.exists():
        raise FileNotFoundError(f"Cutaway image not found: {image_path}")
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    dur_val = max(0.1, float(duration_sec))
    n_frames = max(1, int(round(dur_val * fps)))
    n_den = max(1, n_frames - 1)

    is_tall_cutaway = False
    try:
        with Image.open(image_path) as im:
            src_w, src_h = im.size
        if src_w > 0 and src_h > 0:
            is_tall_cutaway = (src_h / float(src_w)) > (height / float(max(1, width))) * 1.15
    except Exception:
        is_tall_cutaway = False

    enc = detect_best_h264_encoder(preferred=encoder, draft=draft)

    if is_tall_cutaway and motion in ("pan_top", "pan_bottom"):
        ease = f"(0.5-0.5*cos(PI*t/{dur_val:.3f}))"
        y_expr = f"(ih-oh)*(1-{ease})" if motion == "pan_top" else f"(ih-oh)*{ease}"
        vf = f"scale={width}:-2,crop={width}:{height}:0:'{y_expr}',vignette=PI/5,format=yuv420p"

        def _build_tall_cmd(e: dict[str, Any]) -> list[str]:
            return [
                "ffmpeg",
                "-y",
                "-loop",
                "1",
                "-t",
                f"{dur_val:.3f}",
                "-i",
                str(image_path),
                "-vf",
                vf,
                "-frames:v",
                str(n_frames),
                "-r",
                str(fps),
                *e["encode_args"],
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                "-an",
                str(out_mp4),
            ]

        run_ffmpeg_with_hw_fallback(_build_tall_cmd, enc)
        return out_mp4

    ease_on = f"(0.5-0.5*cos(PI*on/{n_den}))"
    if motion == "pan_top":
        zp = f"z='1.15':x='iw/2-(iw/zoom/2)':y='(ih-(ih/zoom))*(1-{ease_on})'"
    elif motion == "pan_bottom":
        zp = f"z='1.15':x='iw/2-(iw/zoom/2)':y='(ih-(ih/zoom))*{ease_on}'"
    elif motion == "pan_left":
        zp = f"z='1.15':x='(iw-(iw/zoom))*(1-{ease_on})':y='ih/2-(ih/zoom/2)'"
    elif motion == "pan_right":
        zp = f"z='1.15':x='(iw-(iw/zoom))*{ease_on}':y='ih/2-(ih/zoom/2)'"
    elif motion == "zoom_in":
        zp = f"z='min(1.25,1.02+0.20*{ease_on})':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
    else:
        zp = f"z='min(1.14,1.0+0.12*{ease_on})':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"

    up_w = ((int(round(width * 1.35)) + 1) // 2) * 2
    up_h = ((int(round(height * 1.35)) + 1) // 2) * 2
    vf = (
        f"scale={up_w}:{up_h}:force_original_aspect_ratio=increase,"
        f"crop={up_w}:{up_h},"
        f"zoompan={zp}:d={n_frames}:s={width}x{height}:fps={fps},"
        f"vignette=PI/5,format=yuv420p"
    )

    def _build_cmd(e: dict[str, Any]) -> list[str]:
        return [
            "ffmpeg",
            "-y",
            "-i",
            str(image_path),
            "-vf",
            vf,
            "-frames:v",
            str(n_frames),
            "-r",
            str(fps),
            *e["encode_args"],
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-an",
            str(out_mp4),
        ]

    run_ffmpeg_with_hw_fallback(_build_cmd, enc)
    return out_mp4


def render_static_editorial_card_clip(
    card_png: Path,
    out_mp4: Path,
    duration_sec: float,
    width: int,
    height: int,
    fps: int = 30,
    encoder: str = "auto",
    draft: bool = False,
) -> Path:
    """Encode an editorial PNG card into an exact-frame H.264 MP4 clip."""
    if not card_png.exists():
        raise FileNotFoundError(f"Editorial card PNG not found: {card_png}")
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    n_frames = max(1, int(round(max(0.1, float(duration_sec)) * fps)))
    dur = n_frames / fps
    enc = detect_best_h264_encoder(preferred=encoder, draft=draft)
    vf = f"scale={width}:{height},fade=t=in:st=0:d=0.25,format=yuv420p"

    def _build_cmd(e: dict[str, Any]) -> list[str]:
        return [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-i",
            str(card_png),
            "-t",
            f"{dur:.3f}",
            "-vf",
            vf,
            "-frames:v",
            str(n_frames),
            "-r",
            str(fps),
            *e["encode_args"],
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-an",
            str(out_mp4),
        ]

    run_ffmpeg_with_hw_fallback(_build_cmd, enc)
    return out_mp4
