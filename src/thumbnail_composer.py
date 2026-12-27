"""Headless Local Thumbnail Composer (1280x720 PNG) using Playwright or Pillow fallback."""

from __future__ import annotations

import base64
import html
import logging
import re
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFont

from src.font_manager import get_subtitle_font

logger = logging.getLogger("src.thumbnail_composer")

THUMB_W = 1280
THUMB_H = 720


def _split_two_words(overlay_text: str) -> tuple[str, str]:
    words = [w for w in re.sub(r"\s+", " ", (overlay_text or "").strip().upper()).split(" ") if w]
    if not words:
        return "HOW IT", "WORKS"
    if len(words) == 1:
        return words[0], ""
    return words[0], words[1]


def _render_with_playwright(base_image: Path, out_png: Path, line1: str, line2: str) -> bool:
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return False

    try:
        raw_b64 = base64.b64encode(base_image.read_bytes()).decode("ascii")
        ext = base_image.suffix.lower().lstrip(".") or "png"
        if ext == "jpg":
            ext = "jpeg"
        data_uri = f"data:image/{ext};base64,{raw_b64}"

        l1_html = f'<div class="line1">{html.escape(line1)}</div>' if line1 else ""
        l2_html = f'<div class="line2">{html.escape(line2)}</div>' if line2 else ""
        page_html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    width: 1280px;
    height: 720px;
    overflow: hidden;
    position: relative;
    background: #0F1115;
    font-family: 'Montserrat', 'Arial Black', Impact, sans-serif;
  }}
  .bg {{
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
  }}
  .grad {{
    position: absolute;
    inset: 0;
    background: radial-gradient(ellipse at 18% 20%, rgba(10, 12, 16, 0.84) 0%, rgba(10, 12, 16, 0.45) 45%, rgba(10, 12, 16, 0.0) 75%);
  }}
  .txt {{
    position: absolute;
    top: 48px;
    left: 56px;
    display: flex;
    flex-direction: column;
    gap: 6px;
    text-transform: uppercase;
    letter-spacing: -2px;
    line-height: 0.94;
  }}
  .line1 {{
    font-size: 132px;
    font-weight: 900;
    color: #FFFFFF;
    text-shadow: 0 8px 26px rgba(0, 0, 0, 0.85);
  }}
  .line2 {{
    font-size: 132px;
    font-weight: 900;
    color: #FF6B2B;
    text-shadow: 0 8px 26px rgba(0, 0, 0, 0.85);
  }}
</style>
</head>
<body>
  <img class="bg" src="{data_uri}" />
  <div class="grad"></div>
  <div class="txt">{l1_html}{l2_html}</div>
</body>
</html>"""
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": THUMB_W, "height": THUMB_H})
            page.set_content(page_html, wait_until="load")
            page.screenshot(path=str(out_png), type="png")
            browser.close()
        return out_png.exists() and out_png.stat().st_size > 0
    except Exception as exc:
        logger.debug("Playwright thumbnail render fallback to Pillow (%s)", exc)
        return False


def _load_thumb_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in (
        get_subtitle_font(weight="bold", family="Montserrat"),
        Path("C:/Windows/Fonts/ariblk.ttf"),
        Path("C:/Windows/Fonts/segoeuib.ttf"),
    ):
        try:
            if candidate and Path(candidate).exists():
                return ImageFont.truetype(str(candidate), size)
        except Exception:
            continue
    return ImageFont.load_default()


def _render_with_pillow(base_image: Path, out_png: Path, line1: str, line2: str) -> Path:
    with Image.open(base_image) as im:
        rgb = im.convert("RGB")
        src_w, src_h = rgb.size
        scale = max(THUMB_W / max(1, src_w), THUMB_H / max(1, src_h))
        nw, nh = int(round(src_w * scale)), int(round(src_h * scale))
        resized = rgb.resize((nw, nh), Image.Resampling.LANCZOS)
        left = max(0, (nw - THUMB_W) // 2)
        top = max(0, (nh - THUMB_H) // 2)
        canvas = resized.crop((left, top, left + THUMB_W, top + THUMB_H)).convert("RGBA")

    # Subtle upper-left dark gradient for high-contrast readability at 150px preview width
    grad = Image.new("RGBA", (THUMB_W, THUMB_H), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grad)
    max_rx = int(THUMB_W * 0.72)
    max_ry = int(THUMB_H * 0.78)
    for step in range(28, 0, -1):
        frac = step / 28.0
        alpha = int(195 * (1.0 - frac) ** 1.4)
        rx = int(max_rx * frac)
        ry = int(max_ry * frac)
        gdraw.ellipse([-rx // 2, -ry // 2, rx, ry], fill=(10, 12, 16, alpha))
    canvas = Image.alpha_composite(canvas, grad)

    draw = ImageDraw.Draw(canvas)
    font_sz = 128
    font = _load_thumb_font(font_sz)
    max_text_w = int(THUMB_W * 0.62)
    while font_sz > 54:
        w1 = draw.textbbox((0, 0), line1, font=font)[2] if line1 else 0
        w2 = draw.textbbox((0, 0), line2, font=font)[2] if line2 else 0
        if max(w1, w2) <= max_text_w:
            break
        font_sz -= 6
        font = _load_thumb_font(font_sz)

    x0, y_cur = 56, 48
    for idx, (ln, color) in enumerate(((line1, (255, 255, 255, 255)), (line2, (255, 107, 43, 255)))):
        if not ln:
            continue
        tb = draw.textbbox((0, 0), ln, font=font)
        # Drop shadow
        draw.text((x0 + 4, y_cur + 5 - tb[1]), ln, fill=(0, 0, 0, 210), font=font)
        draw.text((x0, y_cur - tb[1]), ln, fill=color, font=font)
        y_cur += (tb[3] - tb[1]) + 14

    canvas.convert("RGB").save(out_png, format="PNG")
    return out_png


def compose_thumbnail(
    base_image: Path,
    out_png: Path,
    overlay_text: str,
    prefer_playwright: bool = True,
) -> Path:
    """Render 1280x720 thumbnail_final.png from base_image + 2-word editorial text."""
    base_p = Path(base_image).resolve()
    if not base_p.exists():
        raise FileNotFoundError(f"Thumbnail base image not found: {base_p}")
    out_p = Path(out_png).resolve()
    out_p.parent.mkdir(parents=True, exist_ok=True)

    line1, line2 = _split_two_words(overlay_text)
    if prefer_playwright and _render_with_playwright(base_p, out_p, line1, line2):
        return out_p
    return _render_with_pillow(base_p, out_p, line1, line2)


def build_episode_thumbnail(episode_dir: Path) -> Path:
    """Build assets/thumbnail_final.png using overlay_text from editorial_asset_prompts.json or package."""
    ep_dir = Path(episode_dir).resolve()
    base_png = ep_dir / "assets" / "thumbnail_base.png"
    out_png = ep_dir / "assets" / "thumbnail_final.png"

    overlay_text = ""
    prompts_path = ep_dir / "work" / "editorial_asset_prompts.json"
    if prompts_path.exists():
        try:
            pdata = __import__("json").loads(prompts_path.read_text(encoding="utf-8"))
            overlay_text = str(((pdata.get("prompts") or {}).get("thumbnail") or {}).get("overlay_text") or "")
        except Exception:
            pass
    if not overlay_text:
        pkg_path = ep_dir / "editorial_script_package.json"
        if pkg_path.exists():
            try:
                pkg = __import__("json").loads(pkg_path.read_text(encoding="utf-8"))
                overlay_text = str((pkg.get("packaging") or {}).get("thumbnail_text") or "")
            except Exception:
                pass
    return compose_thumbnail(base_png, out_png, overlay_text or "STILL SAFE?")
