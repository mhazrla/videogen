"""Pillow-based transparent PNG overlay & ASS subtitle builder (Landscape 1080p & Portrait 9:16)."""

from __future__ import annotations

import logging
from pathlib import Path

import pysrt
from PIL import Image, ImageDraw, ImageFont

from src.schemas import AssetMetadata

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ASSETS_FONTS_DIR = PROJECT_ROOT / "assets" / "fonts"

WINDOWS_SERIF_CANDIDATES = [
    Path("C:/Windows/Fonts/georgia.ttf"),
    Path("C:/Windows/Fonts/times.ttf"),
]
WINDOWS_SANS_CANDIDATES = [
    Path("C:/Windows/Fonts/segoeui.ttf"),
    Path("C:/Windows/Fonts/arial.ttf"),
]
WINDOWS_MONO_CANDIDATES = [
    Path("C:/Windows/Fonts/consola.ttf"),
    Path("C:/Windows/Fonts/lucon.ttf"),
]


def resolve_canvas_size(canvas_format: str = "landscape") -> tuple[int, int]:
    """Return (width, height) for landscape (1920x1080) or portrait (1080x1920)."""
    if (canvas_format or "").lower() == "portrait":
        return 1080, 1920
    return 1920, 1080


def _pick_font(
    size: int, style: str = "sans", font_preset: str | None = None
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Resolve font from assets/fonts/ first, then fallback to Windows system fonts."""
    if ASSETS_FONTS_DIR.exists():
        custom_fonts = sorted(
            p for p in ASSETS_FONTS_DIR.iterdir() if p.suffix.lower() in {".ttf", ".otf"}
        )
        if custom_fonts:
            if font_preset:
                for f in custom_fonts:
                    if font_preset.lower() in f.name.lower():
                        return ImageFont.truetype(str(f), size=size)
            if style == "serif":
                for f in custom_fonts:
                    if any(
                        k in f.stem.lower()
                        for k in ("serif", "georgia", "playfair", "merriweather", "display")
                    ):
                        return ImageFont.truetype(str(f), size=size)
            return ImageFont.truetype(str(custom_fonts[0]), size=size)

    candidates = {
        "serif": WINDOWS_SERIF_CANDIDATES + WINDOWS_SANS_CANDIDATES,
        "mono": WINDOWS_MONO_CANDIDATES + WINDOWS_SANS_CANDIDATES,
        "sans": WINDOWS_SANS_CANDIDATES,
    }.get(style, WINDOWS_SANS_CANDIDATES)

    for cand in candidates:
        if cand.exists():
            return ImageFont.truetype(str(cand), size=size)

    logger.warning("No TrueType font found; falling back to Pillow default font.")
    return ImageFont.load_default()


def build_archive_badge(
    text: str,
    out_png: Path,
    canvas_format: str = "landscape",
    font_preset: str | None = None,
) -> Path:
    """Render minimalist editorial source attribution text (no heavy box/pill)."""
    width, height = resolve_canvas_size(canvas_format)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    if not text.strip():
        canvas.save(out_png)
        return out_png

    draw = ImageDraw.Draw(canvas)
    is_portrait = canvas_format == "portrait"
    font = _pick_font(size=21 if not is_portrait else 22, style="sans", font_preset=font_preset)
    raw_label = text.strip()
    if not raw_label.lower().startswith("source:"):
        raw_label = f"Source: {raw_label}"
    label = raw_label[:52 if is_portrait else 68]

    bbox = draw.textbbox((0, 0), label, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]

    if is_portrait:
        # Respect Shorts safe zone (top-left editorial line clear of right 15% and bottom 22%)
        x1 = 48
        y1 = 128
    else:
        # Minimalist bottom-right editorial text
        x1 = max(48, width - 48 - tw)
        y1 = max(36, height - 42 - th)

    # Subtle drop-shadow + 70% opacity crisp white text
    draw.text((x1 + 1, y1 + 1), label, font=font, fill=(0, 0, 0, 145))
    draw.text((x1, y1), label, font=font, fill=(255, 255, 255, 178))
    canvas.save(out_png)
    return out_png


def build_chapter_lower_third(
    chapter_num: int,
    chapter_title: str,
    out_png: Path,
    canvas_format: str = "landscape",
    font_preset: str | None = None,
) -> Path:
    """Render transparent PNG with a documentary lower-third respecting Shorts safe zones."""
    width, height = resolve_canvas_size(canvas_format)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    is_portrait = canvas_format == "portrait"
    label_font = _pick_font(size=20, style="sans", font_preset=font_preset)
    title_font = _pick_font(size=32 if is_portrait else 38, style="serif", font_preset=font_preset)

    kicker = f"CHAPTER {chapter_num:02d}"
    title = (chapter_title or f"Part {chapter_num}").strip()[:42 if is_portrait else 64]

    k_bbox = draw.textbbox((0, 0), kicker, font=label_font)
    t_bbox = draw.textbbox((0, 0), title, font=title_font)
    content_w = max(k_bbox[2] - k_bbox[0], t_bbox[2] - t_bbox[0])
    max_box_w = 860 if is_portrait else 1300
    box_w = min(max_box_w, content_w + 72)
    box_h = 114

    x1 = 48 if is_portrait else 68
    # Portrait: stay above bottom 20% Shorts UI (height * 0.80 = 1536)
    y1 = int(height * 0.70) if is_portrait else (height - 180)
    x2 = x1 + box_w
    y2 = y1 + box_h

    draw.rounded_rectangle(
        [(x1, y1), (x2, y2)],
        radius=6,
        fill=(12, 15, 22, 210),
        outline=(255, 255, 255, 45),
        width=1,
    )
    draw.rectangle([(x1, y1), (x1 + 8, y2)], fill=(214, 170, 82, 245))
    draw.text((x1 + 28, y1 + 18), kicker, font=label_font, fill=(214, 170, 82, 245))
    draw.text((x1 + 28, y1 + 48), title, font=title_font, fill=(245, 247, 250, 250))

    canvas.save(out_png)
    return out_png


def build_end_credits(
    episode_title: str,
    attributions: list[AssetMetadata],
    out_png: Path,
    canvas_format: str = "landscape",
    font_preset: str | None = None,
) -> Path:
    """Render an End Credits slate listing unique archival sources for 16:9 or 9:16."""
    width, height = resolve_canvas_size(canvas_format)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas = Image.new("RGBA", (width, height), (13, 16, 22, 255))
    draw = ImageDraw.Draw(canvas)

    is_portrait = canvas_format == "portrait"
    header_font = _pick_font(size=36 if is_portrait else 42, style="serif", font_preset=font_preset)
    sub_font = _pick_font(size=22 if is_portrait else 24, style="sans", font_preset=font_preset)
    item_font = _pick_font(size=18 if is_portrait else 20, style="sans", font_preset=font_preset)

    header = "ARCHIVAL SOURCES & CREDITS"
    h_bbox = draw.textbbox((0, 0), header, font=header_font)
    draw.text(
        ((width - (h_bbox[2] - h_bbox[0])) // 2, 120 if is_portrait else 72),
        header,
        font=header_font,
        fill=(214, 170, 82, 255),
    )

    ep_sub = episode_title.strip()[:54 if is_portrait else 80]
    s_bbox = draw.textbbox((0, 0), ep_sub, font=sub_font)
    draw.text(
        ((width - (s_bbox[2] - s_bbox[0])) // 2, 176 if is_portrait else 130),
        ep_sub,
        font=sub_font,
        fill=(200, 208, 220, 230),
    )
    margin_x = 80 if is_portrait else 360
    line_y = 224 if is_portrait else 178
    draw.line([(margin_x, line_y), (width - margin_x, line_y)], fill=(255, 255, 255, 50), width=1)

    max_rows = 16
    y_cursor = line_y + 36
    row_height = 54 if is_portrait else 46
    left_x = 64 if is_portrait else 160
    title_cap = 28 if is_portrait else 48

    for idx, meta in enumerate(attributions[:max_rows]):
        line = (
            f"{meta.source_name}  |  {meta.title[:title_cap]}  "
            f"({meta.creator[:22]})  ·  {meta.license}"
        )
        draw.text((left_x, y_cursor + idx * row_height), line, font=item_font, fill=(228, 232, 238, 235))

    if len(attributions) > max_rows:
        extra = f"... and {len(attributions) - max_rows} additional public domain archival items."
        draw.text(
            (left_x, y_cursor + max_rows * row_height),
            extra,
            font=item_font,
            fill=(160, 170, 185, 220),
        )

    footer = "Automated Documentary Pipeline  ·  Zero-Subscription Archival Production"
    f_bbox = draw.textbbox((0, 0), footer, font=item_font)
    draw.text(
        ((width - (f_bbox[2] - f_bbox[0])) // 2, height - (160 if is_portrait else 72)),
        footer,
        font=item_font,
        fill=(140, 150, 165, 210),
    )

    canvas.save(out_png)
    return out_png


def _ass_time(t: pysrt.SubRipTime) -> str:
    cs = t.milliseconds // 10
    return f"{t.hours}:{t.minutes:02d}:{t.seconds:02d}.{cs:02d}"


def _ass_time_sec(seconds: float) -> str:
    ms_total = max(0, int(round(float(seconds) * 1000)))
    hours = ms_total // 3_600_000
    ms_total %= 3_600_000
    minutes = ms_total // 60_000
    ms_total %= 60_000
    secs = ms_total // 1000
    cs = (ms_total % 1000) // 10
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def build_subtitle_ass(
    srt_path: Path,
    out_ass: Path,
    canvas_format: str = "landscape",
    font_family: str = "Montserrat",
    accent_color: str = "#F59E0B",
    highlight_enabled: bool = True,
    highlight_mode: str = "keyword",
    episode_dir: Path | None = None,
) -> Path:
    """Convert narasi.srt (and word_timestamps.json for karaoke) into styled ASS subtitles."""
    from src.font_manager import get_font_family_name, get_subtitle_font
    from src.subtitle_styler import (
        build_karaoke_chunks,
        format_ass_highlighted_text,
        format_karaoke_ass_dialogue_text,
        load_or_estimate_word_timestamps,
        wrap_subtitle_lines,
    )

    width, height = resolve_canvas_size(canvas_format)
    is_portrait = canvas_format == "portrait"

    font_path = get_subtitle_font("semibold", family=font_family)
    font_name = get_font_family_name(font_path)

    # Portrait safe zone: y ~ 71% (below Remotion 15%-68% and above Shorts bottom 20% UI), MarginR=170
    font_size = 54 if is_portrait else 42
    margin_v = 540 if is_portrait else 64
    margin_l = 64 if is_portrait else 120
    margin_r = 170 if is_portrait else 120
    outline_w = 2.5 if (highlight_mode == "karaoke" or is_portrait) else 2.0

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_name},{font_size},&H00FCFBF7,&H000000FF,&H001A0F0A,&H73160D08,0,0,0,0,100,100,0,0,1,{outline_w},1.5,2,{margin_l},{margin_r},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: list[str] = []
    if highlight_mode == "karaoke":
        ep_root = episode_dir or srt_path.parent
        words = load_or_estimate_word_timestamps(ep_root)
        frames = build_karaoke_chunks(
            words,
            max_words=4,
            max_chars_per_line=20 if is_portrait else 38,
            max_lines=2,
        )
        prev_end = 0.0
        for frame in frames:
            st = max(prev_end, float(frame["start"]))
            en = max(st + 0.02, float(frame["end"]))
            prev_end = en
            dlg_text = format_karaoke_ass_dialogue_text(frame, accent_hex=accent_color)
            events.append(
                f"Dialogue: 0,{_ass_time_sec(st)},{_ass_time_sec(en)},Default,,0,0,0,,{dlg_text}"
            )
    else:
        subs = pysrt.open(str(srt_path), encoding="utf-8")
        use_hl = highlight_enabled and highlight_mode != "none"
        for item in subs:
            wrapped = wrap_subtitle_lines(item.text or "", canvas_format=canvas_format)
            if not wrapped:
                continue
            ass_lines = [
                format_ass_highlighted_text(
                    line,
                    accent_hex=accent_color,
                    highlight_enabled=use_hl,
                )
                for line in wrapped.split("\n")
                if line.strip()
            ]
            styled_text = r"\N".join(ass_lines)
            events.append(
                f"Dialogue: 0,{_ass_time(item.start)},{_ass_time(item.end)},Default,,0,0,0,,{styled_text}"
            )

    out_ass.parent.mkdir(parents=True, exist_ok=True)
    out_ass.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return out_ass


def render_hook_headline_png(
    text: str,
    out_png: Path,
    canvas_size: tuple[int, int] = (1080, 1920),
    font_preset: str | None = None,
) -> Path:
    """Render a clean editorial 2-line Shorts hook headline (top gradient scrim, zero AI-slop box)."""
    w, h = canvas_size
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    clean = (text or "").strip().upper()
    if not clean:
        out_png.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_png, format="PNG")
        return out_png

    words = clean.split()
    font_size = max(56, int(round(w * 0.068)))
    font = _pick_font(font_size, style="sans", font_preset=font_preset)
    max_text_w = int(w * 0.84)

    # Split 3+ words into 2 balanced editorial lines when possible
    if len(words) >= 3:
        mid = (len(words) + 1) // 2
        lines = [" ".join(words[:mid]), " ".join(words[mid:])]
    else:
        lines = [" ".join(words)]

    # Shrink font if either line exceeds max_text_w
    while font_size > 38:
        too_wide = any(
            (draw.textbbox((0, 0), ln, font=font)[2] - draw.textbbox((0, 0), ln, font=font)[0]) > max_text_w
            for ln in lines
        )
        if not too_wide:
            break
        font_size -= 4
        font = _pick_font(font_size, style="sans", font_preset=font_preset)

    # Subtle natural dark top gradient scrim (no bordered pill box)
    scrim_h = int(h * 0.34)
    for y in range(scrim_h):
        frac = y / float(max(1, scrim_h))
        alpha = int(185 * (1.0 - frac) ** 1.5)
        draw.line([(0, y), (w, y)], fill=(10, 12, 16, alpha))

    line_gap = max(12, int(round(font_size * 0.16)))
    cur_y = int(h * 0.115)
    text_bottom = cur_y

    for idx, ln in enumerate(lines):
        bbox = draw.textbbox((0, 0), ln, font=font)
        lw = bbox[2] - bbox[0]
        lh = bbox[3] - bbox[1]
        tx = (w - lw) // 2 - bbox[0]
        ty = cur_y - bbox[1]
        color = (255, 107, 43, 255) if (idx == len(lines) - 1 and len(lines) > 1) else (255, 255, 255, 255)
        draw.text((tx + 3, ty + 4), ln, font=font, fill=(0, 0, 0, 210))
        draw.text((tx, ty), ln, font=font, fill=color)
        text_bottom = cur_y + lh
        cur_y = text_bottom + line_gap

    # Minimal thin editorial accent rule cleanly below the headline
    bar_w = min(140, max(90, int(w * 0.12)))
    bar_y = text_bottom + 18
    draw.rectangle([(w - bar_w) // 2, bar_y, (w + bar_w) // 2, bar_y + 5], fill=(255, 107, 43, 255))

    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png, format="PNG")
    return out_png
