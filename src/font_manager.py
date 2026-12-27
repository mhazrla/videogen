"""Bundled Readable Font Manager for documentary subtitles & CapCut PC drafts."""

from __future__ import annotations

import logging
import shutil
import urllib.request
from pathlib import Path
from typing import Literal

logger = logging.getLogger("src.font_manager")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FONTS_DIR = PROJECT_ROOT / "assets" / "fonts"
WINDOWS_FONTS_DIR = Path("C:/Windows/Fonts")

# Official Google Fonts GitHub raw URLs (static TTFs for maximum CapCut & libass compatibility)
GOOGLE_FONT_URLS: dict[str, dict[str, str]] = {
    "montserrat": {
        "semibold": "https://raw.githubusercontent.com/JulietaUla/Montserrat/master/fonts/ttf/Montserrat-SemiBold.ttf",
        "bold": "https://raw.githubusercontent.com/JulietaUla/Montserrat/master/fonts/ttf/Montserrat-Bold.ttf",
        "regular": "https://raw.githubusercontent.com/JulietaUla/Montserrat/master/fonts/ttf/Montserrat-Regular.ttf",
    },
    "inter": {
        "semibold": "https://raw.githubusercontent.com/rsms/inter/master/docs/font-files/Inter-SemiBold.ttf",
        "bold": "https://raw.githubusercontent.com/rsms/inter/master/docs/font-files/Inter-Bold.ttf",
        "regular": "https://raw.githubusercontent.com/rsms/inter/master/docs/font-files/Inter-Regular.ttf",
    },
}

FONT_FILENAMES: dict[str, dict[str, str]] = {
    "montserrat": {
        "semibold": "Montserrat-SemiBold.ttf",
        "bold": "Montserrat-Bold.ttf",
        "regular": "Montserrat-Regular.ttf",
    },
    "inter": {
        "semibold": "Inter-SemiBold.ttf",
        "bold": "Inter-Bold.ttf",
        "regular": "Inter-Regular.ttf",
    },
}

WINDOWS_FALLBACKS: dict[str, list[str]] = {
    "bold": ["segoeuib.ttf", "arialbd.ttf", "georgiab.ttf"],
    "semibold": ["segoeuib.ttf", "segoeui.ttf", "arialbd.ttf"],
    "regular": ["segoeui.ttf", "arial.ttf", "georgia.ttf"],
}


def _download_font(url: str, dest: Path, timeout_sec: float = 12.0) -> bool:
    """Download a TTF font file safely with timeout; returns True on success."""
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "VideogenDocumentaryStudio/1.0"},
        )
        tmp = dest.with_suffix(".tmp")
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            data = resp.read()
        # Basic TTF/OTF magic header sanity check (> 10 KB)
        if len(data) < 10_000:
            logger.warning("Downloaded font too small (%d bytes): %s", len(data), url)
            return False
        tmp.write_bytes(data)
        tmp.replace(dest)
        logger.info("Downloaded bundled font: %s (%d bytes)", dest.name, len(data))
        return True
    except Exception as exc:
        logger.warning("Could not download font %s (%s); will use fallback", url, exc)
        return False


def get_subtitle_font(
    weight: Literal["regular", "semibold", "bold"] | str = "semibold",
    family: str = "Montserrat",
    fonts_dir: Path | None = None,
    allow_download: bool = True,
) -> Path:
    """Return an absolute Path to a readable sans-serif subtitle font.

    Resolution order:
    1. Local bundled font in `assets/fonts/` (e.g., `Montserrat-SemiBold.ttf`)
    2. Matching font in `C:/Windows/Fonts/` (copied into `assets/fonts/` if found)
    3. One-time download from Google Fonts GitHub into `assets/fonts/`
    4. Windows system fallback (`C:/Windows/Fonts/segoeuib.ttf` or `segoeui.ttf`)
    """
    w_key = weight.strip().lower()
    if w_key not in ("regular", "semibold", "bold"):
        w_key = "semibold"

    fam_key = (family or "Montserrat").strip().lower()
    if fam_key not in FONT_FILENAMES:
        fam_key = "montserrat"

    target_dir = (fonts_dir or FONTS_DIR).resolve()
    target_filename = FONT_FILENAMES[fam_key][w_key]
    local_candidate = target_dir / target_filename

    if local_candidate.exists() and local_candidate.stat().st_size > 10_000:
        return local_candidate

    # Check Windows Fonts for matching filename
    win_match = WINDOWS_FONTS_DIR / target_filename
    if win_match.exists() and win_match.stat().st_size > 10_000:
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(win_match, local_candidate)
            return local_candidate
        except OSError:
            return win_match

    # Try one-time download from official Google Fonts GitHub
    if allow_download:
        url = GOOGLE_FONT_URLS.get(fam_key, {}).get(w_key)
        if url and _download_font(url, local_candidate):
            return local_candidate

    # Offline / fallback to Windows readable sans-serif
    for fb_name in WINDOWS_FALLBACKS.get(w_key, WINDOWS_FALLBACKS["semibold"]):
        fb_path = WINDOWS_FONTS_DIR / fb_name
        if fb_path.exists():
            return fb_path

    # Last resort: return any .ttf in target_dir or local_candidate path
    if target_dir.exists():
        for any_ttf in sorted(target_dir.glob("*.ttf")):
            if any_ttf.stat().st_size > 10_000:
                return any_ttf
    return local_candidate


def get_subtitle_font_posix(
    weight: Literal["regular", "semibold", "bold"] | str = "semibold",
    family: str = "Montserrat",
    fonts_dir: Path | None = None,
    allow_download: bool = True,
) -> str:
    """Return forward-slash absolute path string for CapCut/FFmpeg/ASS."""
    return get_subtitle_font(
        weight=weight,
        family=family,
        fonts_dir=fonts_dir,
        allow_download=allow_download,
    ).as_posix()


def get_font_family_name(font_path: Path) -> str:
    """Return the clean display font family name for ASS subtitles."""
    stem = font_path.stem.lower()
    if "montserrat" in stem:
        return "Montserrat"
    if "inter" in stem:
        return "Inter"
    if "segoe" in stem:
        return "Segoe UI"
    if "georgia" in stem:
        return "Georgia"
    return "Arial"
