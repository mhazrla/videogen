"""Cinematic Auto-Polish Engine: Stat Callouts, Title Cards, Color Grading, & Non-Music Foley."""

from __future__ import annotations

import hashlib
import re
import textwrap
import wave
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from src.overlay_builder import _pick_font, resolve_canvas_size

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ASSETS_OVERLAYS_DIR = PROJECT_ROOT / "assets" / "overlays"


def ensure_soft_vignette_overlay(
    canvas_format: str = "landscape",
    out_path: Path | None = None,
    edge_alpha: int = 51,
) -> Path:
    """Generate or reuse assets/overlays/soft_vignette_dark_18.png (18-22% #050810 radial edge)."""
    width, height = resolve_canvas_size(canvas_format)
    if out_path is None:
        fname = (
            "soft_vignette_dark_18_portrait.png"
            if canvas_format == "portrait"
            else "soft_vignette_dark_18.png"
        )
        out_path = ASSETS_OVERLAYS_DIR / fname
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists() and out_path.stat().st_size > 512:
        try:
            with Image.open(out_path) as im:
                if im.size == (width, height):
                    return out_path
        except Exception:
            pass

    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    nx = (xx - width * 0.5) / max(1.0, width * 0.5)
    ny = (yy - height * 0.5) / max(1.0, height * 0.5)
    radius = np.sqrt(nx * nx + ny * ny)
    # Center stays completely transparent (<= 0.42), edges ramp smoothly to edge_alpha (~20%)
    ramp = np.clip((radius - 0.42) / 0.78, 0.0, 1.0)
    alpha = (np.power(ramp, 1.6) * float(np.clip(edge_alpha, 10, 90))).astype(np.uint8)

    rgba = np.zeros((height, width, 4), dtype=np.uint8)
    rgba[..., 0] = 5   # #05
    rgba[..., 1] = 8   # #08
    rgba[..., 2] = 16  # #10
    rgba[..., 3] = alpha
    Image.fromarray(rgba, mode="RGBA").save(out_path)
    return out_path


def asset_thumb_filename(asset_filename: str, clip_start_sec: float | None = None) -> str:
    """Return deterministic asset-keyed thumbnail filename (never keyed by beat_index)."""
    kf = round(float(clip_start_sec or 0.0), 1)
    digest = hashlib.sha1(f"{asset_filename}|{kf}".encode("utf-8")).hexdigest()[:12]
    stem = re.sub(r"[^a-zA-Z0-9_-]", "_", Path(asset_filename).stem)[:32]
    return f"{stem}_{digest}.jpg"


def trim_scan_border(
    bgr: np.ndarray,
    bright_thresh: int = 225,
    std_thresh: float = 14.0,
    max_trim_ratio: float = 0.08,
) -> np.ndarray:
    """Trim thin uniform white/light-gray scan borders on all 4 sides of archival photos."""
    if bgr is None or bgr.size == 0:
        return bgr
    h, w = bgr.shape[:2]
    if h < 100 or w < 100:
        return bgr

    max_y = max(1, int(h * max_trim_ratio))
    max_x = max(1, int(w * max_trim_ratio))

    def _count_edge(axis_len: int, get_slice) -> int:
        cnt = 0
        for idx in range(axis_len):
            sl = get_slice(idx)
            if float(sl.mean()) >= bright_thresh and float(sl.std()) <= std_thresh:
                cnt += 1
            else:
                break
        return cnt

    top = _count_edge(max_y, lambda i: bgr[i, :, :])
    bottom = _count_edge(max_y, lambda i: bgr[h - 1 - i, :, :])
    left = _count_edge(max_x, lambda i: bgr[:, i, :])
    right = _count_edge(max_x, lambda i: bgr[:, w - 1 - i, :])

    # Only trim if a uniform bright scan border is detected on all 4 sides
    if top >= 2 and bottom >= 2 and left >= 2 and right >= 2:
        new_h = h - top - bottom
        new_w = w - left - right
        if new_h >= int(h * 0.80) and new_w >= int(w * 0.80):
            return bgr[top : h - bottom, left : w - right]
    return bgr

_STAT_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9\-/.,])((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?[\s\-]*"
    r"(?:meters?\s+per\s+second\s+squared|m/s\^?2|m/s²|meters?\s+per\s+second|m/s|"
    r"miles?\s+per\s+hour|mph|km/h|kph|kilometers?\s+per\s+hour|"
    r"pounds?\s+per\s+square\s+inch|psi|"
    r"millimeters?|mm|people\s+per\s+hour|passengers\s+per\s+hour|riders\s+per\s+hour|"
    r"(?:million|billion|thousand)?[\s\-]*(?:tons?|feet|foot|miles?|meters?|kilometers?|km|"
    r"gallons?|liters?|percent|%|years?|pumps?|engines?|gates?|pounds?|lbs|"
    r"degrees?|°|stories|floors|seconds?|minutes?|hours?|megawatts?|kilowatts?)))\b",
    re.IGNORECASE,
)
_NUMBER_WORD_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9\-/])\b(two|three|four|five|six|seven|eight|nine|ten|twenty|thirty|forty|fifty|hundred|thousand|million|billion)\s+"
    r"(million|billion|thousand|tons?|feet|miles?|meters?|engines?|pumps?|locks?|gates?|years?|percent)\b",
    re.IGNORECASE,
)
_YEAR_RE = re.compile(r"(?<![A-Za-z0-9\-/])\b(1[5-9]\d{2}|20[0-2]\d)\b")


def _idiomatic_label_for_unit(val_lower: str, context_text: str = "") -> str:
    """Map matched stat value/unit to a clean idiomatic documentary sub-label."""
    ctx = (context_text or "").lower()
    if "per second squared" in val_lower or "m/s2" in val_lower or "m/s^2" in val_lower or "m/s²" in val_lower:
        return "DECELERATION LIMIT"
    if any(u in val_lower for u in ("miles per hour", "mph", "km/h", "kph", "kilometers per hour", "kilometer per hour")):
        return "SPEED"
    if "pounds per square inch" in val_lower or "psi" in val_lower:
        if any(k in ctx for k in ("hydraulic", "fluid", "oil", "brake", "actuator")):
            return "HYDRAULIC PRESSURE"
        return "PRESSURE"
    if "per second" in val_lower or "m/s" in val_lower:
        return "SPEED"
    if "per hour" in val_lower:
        return "HOURLY CAPACITY"
    if "mm" in val_lower or "millimeter" in val_lower:
        return "SAFETY CLEARANCE"
    if "degree" in val_lower or "°" in val_lower:
        return "INCLINE ANGLE" if any(k in ctx for k in ("incline", "angle", "slope", "step", "escalator")) else "PERFORMANCE SPEC"
    if any(u in val_lower for u in ("ton", "pound", "lb")):
        return "TOTAL WEIGHT"
    if any(u in val_lower for u in ("feet", "foot", "meter")):
        if any(k in ctx for k in ("span", "long", "length", "wide", "width", "trough", "bridge", "canal", "aqueduct", "across", "tunnel", "runway", "track")):
            return "SPAN LENGTH"
        if any(k in ctx for k in ("structure", "chamber", "hull", "vessel", "ship", "arch", "deck")) and not any(
            v in ctx for v in ("tall", "high", "height", "deep", "depth", "tower", "stories", "floors", "lift", "drop", "above", "below")
        ):
            return "STRUCTURE SCALE"
        return "VERTICAL SCALE"
    if any(u in val_lower for u in ("storie", "floor")):
        return "VERTICAL SCALE"
    if any(u in val_lower for u in ("mile", "kilometer", "km")):
        return "TOTAL SPAN"
    if any(u in val_lower for u in ("gallon", "liter")):
        return "FLUID VOLUME"
    if "percent" in val_lower or "%" in val_lower:
        return "KEY RATIO"
    if any(u in val_lower for u in ("pump", "lock", "gate", "engine")):
        return "SYSTEM COUNT"
    if "year" in val_lower:
        return "HISTORICAL TIMELINE"
    if any(u in val_lower for u in ("million", "billion", "thousand")):
        return "PROJECT SCALE"
    if any(u in val_lower for u in ("second", "minute", "hour")):
        return "MISSION TIMING"
    if any(u in val_lower for u in ("psi", "mph", "megawatt", "kilowatt", "degree")):
        return "PERFORMANCE SPEC"
    return "KEY TECHNICAL METRIC"


def extract_stat_callouts(
    beats: list[Any],
    max_callouts: int = 6,
    chapter_transition_style: str = "lower_third",
) -> dict[int, dict[str, Any]]:
    """Extract key technical numbers/scales from beats, avoiding clean_title_card collisions."""
    candidates: list[tuple[int, float, float, bool, str, str]] = []

    for b in beats:
        b_idx = int(b["beat_index"] if isinstance(b, dict) else b.beat_index)
        start_s = float(b["start_sec"] if isinstance(b, dict) else b.start_sec)
        dur_s = float(b["duration_sec"] if isinstance(b, dict) else b.duration_sec)
        is_ch_start = bool(b.get("is_chapter_start", False) if isinstance(b, dict) else getattr(b, "is_chapter_start", False))
        text = str(b["narration_text"] if isinstance(b, dict) else b.narration_text)
        if dur_s < 2.4:
            continue

        m = _STAT_UNIT_RE.search(text)
        if m:
            val = re.sub(r"[\s\-]+", " ", m.group(1)).strip().upper()
            val = re.sub(r"\bMILES?\s+PER\s+HOUR\b", "MPH", val)
            val = re.sub(r"\bKILOMETERS?\s+PER\s+HOUR\b", "KM/H", val)
            val = re.sub(r"\bPOUNDS?\s+PER\s+SQUARE\s+INCH\b", "PSI", val)
            # Reject singular "1" followed by plural unit (e.g. "1 ENGINES")
            num_part = val.split()[0]
            if num_part == "1" and len(val.split()) > 1 and val.split()[1].endswith("S"):
                m = None
            if m:
                if val.endswith(" TON") and num_part != "1":
                    val += "S"
                lbl = _idiomatic_label_for_unit(val.lower(), text)
                candidates.append((b_idx, start_s, dur_s, is_ch_start, val, lbl))
                continue

        m2 = _NUMBER_WORD_UNIT_RE.search(text)
        if m2:
            val = f"{m2.group(1)} {m2.group(2)}".upper()
            lbl = _idiomatic_label_for_unit(val.lower(), text)
            candidates.append((b_idx, start_s, dur_s, is_ch_start, val, lbl))
            continue

        m3 = _YEAR_RE.search(text)
        if m3:
            val = m3.group(1)
            lbl = "HISTORICAL MILESTONE"
            candidates.append((b_idx, start_s, dur_s, is_ch_start, val, lbl))

    # Prioritize non-chapter-start beats when clean_title_card is active
    if chapter_transition_style == "clean_title_card":
        candidates.sort(key=lambda c: (1 if c[3] else 0, c[1]))

    selected: dict[int, dict[str, Any]] = {}
    hook_count = 0
    last_time = -999.0

    for b_idx, start_s, dur_s, is_ch_start, val, lbl in candidates:
        if len(selected) >= max_callouts:
            break
        start_offset = 0.35
        if chapter_transition_style == "clean_title_card" and is_ch_start:
            if dur_s < 5.2:
                continue
            start_offset = 2.9

        if start_s < 45.0:
            if hook_count >= 2 or (last_time >= 0 and abs(start_s - last_time) < 10.0):
                continue
            hook_count += 1
        else:
            if last_time >= 0 and (start_s - last_time) < 45.0:
                continue

        callout_dur = round(min(3.0, max(1.8, dur_s - start_offset - 0.25)), 2)
        if callout_dur < 1.5:
            continue
        selected[b_idx] = {
            "value": val[:24],
            "label": lbl[:28],
            "start_offset_s": start_offset,
            "duration_s": callout_dur,
        }
        last_time = start_s

    return selected


def render_stat_callout_png(
    value: str,
    label: str,
    out_png: Path,
    canvas_format: str = "landscape",
    font_preset: str | None = None,
) -> Path:
    """Render transparent RGBA stat callout card in safe zone (top-left landscape / top-center portrait)."""
    width, height = resolve_canvas_size(canvas_format)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    is_portrait = canvas_format == "portrait"
    val_font = _pick_font(size=46 if is_portrait else 52, style="sans", font_preset=font_preset)
    lbl_font = _pick_font(size=18 if is_portrait else 20, style="mono", font_preset=font_preset)

    v_text = value.strip()[:24]
    l_text = label.strip()[:30]
    v_box = draw.textbbox((0, 0), v_text, font=val_font)
    l_box = draw.textbbox((0, 0), l_text, font=lbl_font)
    content_w = max(v_box[2] - v_box[0], l_box[2] - l_box[0])
    box_w = min(width - 140, content_w + 64)
    box_h = 112

    if is_portrait:
        x1 = (width - box_w) // 2
        y1 = 210
    else:
        x1 = 64
        y1 = 68
    x2 = x1 + box_w
    y2 = y1 + box_h

    draw.rounded_rectangle(
        [(x1, y1), (x2, y2)],
        radius=6,
        fill=(12, 16, 24, 215),
        outline=(255, 255, 255, 50),
        width=1,
    )
    draw.rectangle([(x1, y1), (x1 + 8, y2)], fill=(214, 170, 82, 250))
    draw.text((x1 + 26, y1 + 14), v_text, font=val_font, fill=(246, 248, 252, 255))
    draw.text((x1 + 26, y1 + 74), l_text, font=lbl_font, fill=(214, 170, 82, 245))

    canvas.save(out_png)
    return out_png


def render_chapter_title_card_png(
    chapter_num: int,
    chapter_title: str,
    out_png: Path,
    canvas_format: str = "landscape",
    font_preset: str | None = None,
) -> Path:
    """Render full-screen dark documentary chapter card RGBA PNG."""
    width, height = resolve_canvas_size(canvas_format)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas = Image.new("RGBA", (width, height), (11, 14, 20, 255))
    draw = ImageDraw.Draw(canvas)

    is_portrait = canvas_format == "portrait"
    kicker_font = _pick_font(size=24, style="mono", font_preset=font_preset)
    title_font = _pick_font(size=48 if is_portrait else 58, style="serif", font_preset=font_preset)

    kicker = f"CHAPTER {chapter_num:02d}"
    k_box = draw.textbbox((0, 0), kicker, font=kicker_font)
    kw = k_box[2] - k_box[0]

    wrapped = textwrap.wrap((chapter_title or f"Part {chapter_num}").strip(), width=24 if is_portrait else 38)[:3]
    line_heights = []
    line_widths = []
    for ln in wrapped:
        tb = draw.textbbox((0, 0), ln, font=title_font)
        line_widths.append(tb[2] - tb[0])
        line_heights.append((tb[3] - tb[1]) + 16)

    total_h = 40 + sum(line_heights) + 32
    y_start = (height - total_h) // 2

    draw.text(((width - kw) // 2, y_start), kicker, font=kicker_font, fill=(214, 170, 82, 255))
    y_line = y_start + 38
    div_w = 180 if is_portrait else 260
    draw.line([((width - div_w) // 2, y_line), ((width + div_w) // 2, y_line)], fill=(214, 170, 82, 180), width=2)

    y_cur = y_line + 24
    for idx, ln in enumerate(wrapped):
        draw.text(((width - line_widths[idx]) // 2, y_cur), ln, font=title_font, fill=(244, 246, 250, 255))
        y_cur += line_heights[idx]

    canvas.save(out_png)
    return out_png


def get_color_grade_vf(preset: str) -> str:
    """Return FFmpeg video filter chain for the requested color grade preset."""
    p = (preset or "none").strip().lower()
    if p == "engineering_slate":
        return "eq=contrast=1.06:saturation=0.90,colorbalance=bs=0.03:gm=-0.01:rh=0.02,vignette=PI/6,noise=alls=3:allf=t+u,format=yuv420p"
    if p == "documentary_warm":
        return "eq=contrast=1.05:saturation=0.94,colorbalance=rs=0.02:gs=0.01:rh=0.04:bh=-0.03,vignette=PI/6,format=yuv420p"
    if p == "archival_film":
        return "eq=contrast=1.08:saturation=0.82,colorbalance=rs=0.03:bs=-0.02:rh=0.03,vignette=PI/5,noise=alls=6:allf=t+u,format=yuv420p"
    return ""


def _write_pcm_wav(path: Path, samples: np.ndarray, sample_rate: int = 48000) -> None:
    clipped = np.clip(samples, -0.95, 0.95)
    pcm = (clipped * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())


def ensure_starter_sfx(sfx_dir: Path) -> dict[str, Path]:
    """Ensure 3 strictly non-music filtered-noise foley WAVs exist in assets/sfx/."""
    sfx_dir.mkdir(parents=True, exist_ok=True)
    sr = 48000
    rng = np.random.default_rng(42)

    whoosh_path = sfx_dir / "whoosh_soft.wav"
    if not whoosh_path.exists():
        n = int(0.35 * sr)
        noise = rng.normal(0.0, 1.0, n)
        # Band-pass air sweep via moving average minus broader moving average
        k_fast = np.ones(18) / 18.0
        k_slow = np.ones(90) / 90.0
        bp = np.convolve(noise, k_fast, mode="same") - np.convolve(noise, k_slow, mode="same")
        env = np.sin(np.linspace(0, np.pi, n)) ** 1.6
        _write_pcm_wav(whoosh_path, bp * env * 0.45, sr)

    thud_path = sfx_dir / "chapter_thud.wav"
    if not thud_path.exists():
        n = int(0.45 * sr)
        noise = rng.normal(0.0, 1.0, n)
        # Deep non-tonal sub-thump via heavy low-pass smoothing + exponential decay
        k_lp = np.ones(420) / 420.0
        lp = np.convolve(noise, k_lp, mode="same")
        lp = np.convolve(lp, k_lp, mode="same")
        env = np.exp(-np.linspace(0.0, 6.5, n))
        env[: int(0.008 * sr)] *= np.linspace(0.0, 1.0, int(0.008 * sr))
        peak = max(1e-6, float(np.max(np.abs(lp))))
        _write_pcm_wav(thud_path, (lp / peak) * env * 0.55, sr)

    tick_path = sfx_dir / "stat_tick.wav"
    if not tick_path.exists():
        n = int(0.12 * sr)
        noise = rng.normal(0.0, 1.0, n)
        # Crisp mechanical click via high-pass diff + fast decay
        hp = np.diff(noise, prepend=0.0)
        env = np.exp(-np.linspace(0.0, 18.0, n))
        peak = max(1e-6, float(np.max(np.abs(hp))))
        _write_pcm_wav(tick_path, (hp / peak) * env * 0.35, sr)

    return {"whoosh": whoosh_path, "chapter": thud_path, "stat": tick_path}
