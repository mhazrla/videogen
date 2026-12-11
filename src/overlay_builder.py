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
    """Render transparent PNG with a semi-transparent archive badge respecting Shorts safe zones."""
    width, height = resolve_canvas_size(canvas_format)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    if not text.strip():
        canvas.save(out_png)
        return out_png

    draw = ImageDraw.Draw(canvas)
    is_portrait = canvas_format == "portrait"
    font = _pick_font(size=22 if not is_portrait else 24, style="mono", font_preset=font_preset)
    label = text.strip()[:56 if is_portrait else 72]

    bbox = draw.textbbox((0, 0), label, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]

    pad_x, pad_y = 18, 10
    box_w = tw + pad_x * 2
    box_h = th + pad_y * 2

    if is_portrait:
        # Top-left safe zone: avoid top 120px and right 15% Shorts action column
        x1 = 48
        y1 = 120
    else:
        x1 = width - 48 - box_w
        y1 = 36

    x2 = min(width - 160 if is_portrait else width - 24, x1 + box_w)
    y2 = y1 + box_h

    draw.rounded_rectangle(
        [(x1, y1), (x2, y2)],
        radius=6,
        fill=(14, 17, 24, 185),
        outline=(255, 255, 255, 70),
        width=1,
    )
    draw.text((x1 + pad_x, y1 + pad_y - 2), label, font=font, fill=(242, 245, 248, 240))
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


def build_subtitle_ass(
    srt_path: Path,
    out_ass: Path,
    canvas_format: str = "landscape",
) -> Path:
    """Convert narasi.srt into styled ASS subtitles placed in the safe zone."""
    width, height = resolve_canvas_size(canvas_format)
    is_portrait = canvas_format == "portrait"

    # Portrait safe zone: y ~ 65%-72% -> MarginV ~ 560px from bottom on 1920px height, MarginR=170 (avoid right 15%)
    font_size = 54 if is_portrait else 44
    margin_v = 560 if is_portrait else 64
    margin_l = 64 if is_portrait else 120
    margin_r = 170 if is_portrait else 120

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,{font_size},&H00FFFFFF,&H000000FF,&H00101218,&H80000000,-1,0,0,0,100,100,0,0,1,3,2,2,{margin_l},{margin_r},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    subs = pysrt.open(str(srt_path), encoding="utf-8")
    events: list[str] = []
    for item in subs:
        clean = item.text.replace("\r", " ").replace("\n", " ").strip()
        events.append(
            f"Dialogue: 0,{_ass_time(item.start)},{_ass_time(item.end)},Default,,0,0,0,,{clean}"
        )

    out_ass.parent.mkdir(parents=True, exist_ok=True)
    out_ass.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return out_ass
