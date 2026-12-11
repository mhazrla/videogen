"""Wikimedia Commons fetcher for Public Domain / CC0 / CC-BY photos."""

from __future__ import annotations

import logging
from pathlib import Path

from src.fetchers.base import (
    create_session,
    meta_path_for,
    polite_sleep,
    safe_id,
    save_metadata,
    strip_html,
)
from src.schemas import AssetMetadata

logger = logging.getLogger(__name__)

WIKIMEDIA_API = "https://commons.wikimedia.org/w/api.php"
ALLOWED_MIMES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
MIN_WIDTH_PX = 1280
ALLOWED_LICENSE_KEYWORDS = (
    "public domain",
    "pd",
    "cc0",
    "cc-by",
    "cc by",
    "nasa",
    "usgov",
    "government",
    "no restrictions",
)
DISALLOWED_LICENSE_KEYWORDS = ("nc", "nd", "fair use", "copyrighted")


def _is_license_acceptable(license_str: str) -> bool:
    low = (license_str or "").lower()
    if any(bad in low for bad in DISALLOWED_LICENSE_KEYWORDS):
        if "public domain" not in low and "pd" not in low:
            return False
    return any(ok in low for ok in ALLOWED_LICENSE_KEYWORDS)


def _search_with_retry(session, params: dict, max_retries: int = 3) -> dict | None:
    for attempt in range(1, max_retries + 1):
        try:
            resp = session.get(WIKIMEDIA_API, params=params, timeout=25)
            if resp.status_code == 429:
                wait_sec = int(resp.headers.get("Retry-After", 5 * attempt))
                logger.warning("Wikimedia 429 rate-limit; sleeping %ds...", wait_sec)
                polite_sleep(float(wait_sec))
                continue
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            logger.warning("Wikimedia search attempt %d/%d failed: %s", attempt, max_retries, exc)
            polite_sleep(2.0 * attempt)
    return None


def fetch_wikimedia_images(
    query: str,
    vault_media_dir: Path,
    limit: int = 5,
    force: bool = False,
) -> list[Path]:
    """Search Wikimedia Commons and download high-res public domain images."""
    session = create_session({"Referer": "https://commons.wikimedia.org/"})
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrnamespace": 6,
        "gsrsearch": f"{query} filetype:bitmap",
        "gsrlimit": max(limit * 4, 20),
        "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata",
        "iiurlwidth": 1920,
    }

    saved: list[Path] = []
    data = _search_with_retry(session, params)
    polite_sleep(1.5)
    if not data:
        return saved

    pages = data.get("query", {}).get("pages", {})
    for page_id, page in pages.items():
        if len(saved) >= limit:
            break

        info_list = page.get("imageinfo", [])
        if not info_list:
            continue
        info = info_list[0]
        mime = info.get("mime", "")
        ext = ALLOWED_MIMES.get(mime)
        if not ext:
            continue

        width = int(info.get("width") or 0)
        height = int(info.get("height") or 0)
        if width < MIN_WIDTH_PX or height < 720:
            continue

        extmeta = info.get("extmetadata", {})
        license_short = strip_html(extmeta.get("LicenseShortName", {}).get("value", ""))
        if not _is_license_acceptable(license_short):
            continue

        creator = strip_html(extmeta.get("Artist", {}).get("value", "")) or "Unknown"
        raw_title = page.get("title", f"Wikimedia_{page_id}").replace("File:", "")
        title = strip_html(extmeta.get("ObjectName", {}).get("value", "")) or raw_title

        candidates = [u for u in (info.get("thumburl"), info.get("url")) if u]
        page_url = info.get("descriptionurl") or info.get("url")
        if not candidates:
            continue

        fid = safe_id(str(page_id))
        out_path = vault_media_dir / f"wikimedia_{fid}{ext}"
        mpath = meta_path_for(out_path)

        if out_path.exists() and out_path.stat().st_size > 0 and mpath.exists() and not force:
            logger.info("Already cached: %s", out_path.name)
            saved.append(out_path)
            continue

        downloaded = False
        for dl_url in candidates:
            try:
                img_resp = session.get(dl_url, timeout=30)
                if img_resp.status_code == 429:
                    polite_sleep(5.0)
                    img_resp = session.get(dl_url, timeout=30)
                img_resp.raise_for_status()
                out_path.write_bytes(img_resp.content)
                downloaded = True
                break
            except Exception as exc:
                logger.debug("Download attempt failed for %s: %s", dl_url, exc)
                polite_sleep(1.0)

        if not downloaded:
            if out_path.exists():
                out_path.unlink(missing_ok=True)
            polite_sleep(1.0)
            continue

        meta = AssetMetadata(
            filename=out_path.name,
            media_type="image",
            title=title[:200],
            source_name="Wikimedia Commons",
            creator=creator[:120] or "Unknown",
            license=license_short or "Public Domain",
            url=page_url,
            width=width,
            height=height,
            keywords=[query],
        )
        save_metadata(out_path, meta)
        saved.append(out_path)
        logger.info("Downloaded Wikimedia image: %s (%dx%d, %s)", out_path.name, width, height, license_short)
        polite_sleep(1.2)

    return saved
