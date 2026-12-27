"""Legal Public-Domain / CC0 / CC-BY Archive Connectors: Openverse, LOC, Smithsonian, ESA & Local Clips."""

from __future__ import annotations

import logging
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

import requests

from src.fetchers.base import DEFAULT_USER_AGENT, get_user_agent, save_metadata
from src.schemas import AssetMetadata

logger = logging.getLogger("src.fetchers.extra_sources")

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm"}


def _safe_id(raw: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "_", str(raw or ""))[:48] or "item"


def _download_image(url: str, dest: Path, timeout: int = 25) -> bool:
    resp = requests.get(
        url,
        headers={"User-Agent": get_user_agent() or DEFAULT_USER_AGENT},
        timeout=timeout,
        stream=True,
    )
    if resp.status_code != 200:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "wb") as f:
        for chunk in resp.iter_content(chunk_size=32768):
            if chunk:
                f.write(chunk)
    return dest.exists() and dest.stat().st_size > 8000


def fetch_openverse(
    query: str,
    vault_media_dir: Path,
    limit: int = 8,
) -> list[Path]:
    """Fetch commercial/modification-safe CC0/PDM/CC-BY images from Openverse API."""
    downloaded: list[Path] = []
    try:
        resp = requests.get(
            "https://api.openverse.org/v1/images/",
            params={
                "q": query,
                "license_type": "commercial,modification",
                "page_size": min(20, max(5, limit * 2)),
            },
            headers={"User-Agent": get_user_agent()},
            timeout=20,
        )
        if resp.status_code != 200:
            logger.warning("Openverse API returned HTTP %s for '%s'", resp.status_code, query)
            return downloaded
        results = resp.json().get("results", [])
    except Exception as exc:
        logger.warning("Openverse fetch failed for '%s': %s", query, exc)
        return downloaded

    for item in results:
        if len(downloaded) >= limit:
            break
        img_url = str(item.get("url") or "").strip()
        if not img_url:
            continue
        item_id = _safe_id(item.get("id", ""))
        ext = Path(img_url.split("?")[0]).suffix.lower()
        if ext not in {".jpg", ".jpeg", ".png"}:
            ext = ".jpg"
        fname = f"openverse_{item_id}{ext}"
        dest = vault_media_dir / fname
        if dest.exists():
            downloaded.append(dest)
            continue
        try:
            if not _download_image(img_url, dest):
                continue
        except Exception:
            dest.unlink(missing_ok=True)
            continue

        lic = str(item.get("license") or "cc-by").upper()
        ver = str(item.get("license_version") or "").strip()
        lic_str = f"{lic} {ver}".strip()
        meta = AssetMetadata(
            filename=fname,
            media_type="image",
            title=str(item.get("title") or query)[:200],
            source_name="Openverse",
            creator=str(item.get("creator") or "Unknown")[:120],
            license=lic_str,
            url=str(item.get("foreign_landing_url") or img_url),
            width=int(item["width"]) if item.get("width") else None,
            height=int(item["height"]) if item.get("height") else None,
            keywords=[str(t.get("name", "")) for t in (item.get("tags") or []) if isinstance(t, dict) and t.get("name")][:10],
            query=query,
        )
        save_metadata(dest, meta)
        downloaded.append(dest)
        time.sleep(0.3)

    return downloaded


def fetch_loc(
    query: str,
    vault_media_dir: Path,
    limit: int = 8,
) -> list[Path]:
    """Fetch public domain historical photos from Library of Congress JSON API."""
    downloaded: list[Path] = []
    try:
        resp = requests.get(
            "https://www.loc.gov/photos/",
            params={"q": query, "fo": "json", "c": min(25, max(8, limit * 2))},
            headers={"User-Agent": get_user_agent()},
            timeout=20,
        )
        if resp.status_code != 200:
            logger.warning("LOC API returned HTTP %s for '%s'", resp.status_code, query)
            return downloaded
        results = resp.json().get("results", [])
    except Exception as exc:
        logger.warning("LOC fetch failed for '%s': %s", query, exc)
        return downloaded

    for item in results:
        if len(downloaded) >= limit:
            break
        imgs = item.get("image_url") or []
        if not imgs:
            continue
        img_url = str(imgs[-1]).strip()
        if img_url.startswith("//"):
            img_url = "https:" + img_url
        if not img_url.startswith("http"):
            continue
        raw_id = str(item.get("id") or item.get("aka") or img_url).rstrip("/").split("/")[-1]
        fname = f"loc_{_safe_id(raw_id)}.jpg"
        dest = vault_media_dir / fname
        if dest.exists():
            downloaded.append(dest)
            continue
        try:
            if not _download_image(img_url, dest):
                continue
        except Exception:
            dest.unlink(missing_ok=True)
            continue

        meta = AssetMetadata(
            filename=fname,
            media_type="image",
            title=str(item.get("title") or query)[:200],
            source_name="Library of Congress",
            creator=str((item.get("contributor") or ["Library of Congress"])[0])[:120],
            license="Public Domain",
            url=str(item.get("url") or img_url),
            keywords=[query],
            query=query,
        )
        save_metadata(dest, meta)
        downloaded.append(dest)
        time.sleep(0.4)

    return downloaded


def fetch_smithsonian(
    query: str,
    vault_media_dir: Path,
    limit: int = 6,
) -> list[Path]:
    """Fetch CC0 assets from Smithsonian Open Access API (optional SMITHSONIAN_API_KEY)."""
    api_key = os.getenv("SMITHSONIAN_API_KEY", "").strip()
    if not api_key:
        logger.info("SMITHSONIAN_API_KEY not set; skipping Smithsonian API fetch.")
        return []
    downloaded: list[Path] = []
    try:
        resp = requests.get(
            "https://api.si.edu/openaccess/api/v1.0/search",
            params={"q": query, "api_key": api_key, "rows": min(20, limit * 2)},
            headers={"User-Agent": get_user_agent()},
            timeout=20,
        )
        if resp.status_code != 200:
            return downloaded
        rows = (resp.json().get("response") or {}).get("rows", [])
    except Exception as exc:
        logger.warning("Smithsonian fetch failed for '%s': %s", query, exc)
        return downloaded

    for row in rows:
        if len(downloaded) >= limit:
            break
        dn = ((row.get("content") or {}).get("descriptiveNonRepeating") or {})
        media_list = ((dn.get("online_media") or {}).get("media") or [])
        if not media_list:
            continue
        img_url = str(media_list[0].get("content") or "").strip()
        if not img_url.startswith("http"):
            continue
        fname = f"smithsonian_{_safe_id(row.get('id', ''))}.jpg"
        dest = vault_media_dir / fname
        if dest.exists():
            downloaded.append(dest)
            continue
        try:
            if not _download_image(img_url, dest):
                continue
        except Exception:
            dest.unlink(missing_ok=True)
            continue
        meta = AssetMetadata(
            filename=fname,
            media_type="image",
            title=str(row.get("title") or query)[:200],
            source_name="Smithsonian Open Access",
            creator="Smithsonian Institution",
            license="CC0",
            url=str(dn.get("record_link") or img_url),
            keywords=[query],
            query=query,
        )
        save_metadata(dest, meta)
        downloaded.append(dest)
        time.sleep(0.3)

    return downloaded


def fetch_esa(
    query: str,
    vault_media_dir: Path,
    limit: int = 6,
) -> list[Path]:
    """Fetch public ESA / Hubble / Webb science media via Wikimedia/NASA-compatible ESA query."""
    # ESA releases CC-BY-SA / CC-BY media cleanly indexed in Wikimedia Commons Category/Search
    downloaded: list[Path] = []
    try:
        resp = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "generator": "search",
                "gsrsearch": f"ESA {query}",
                "gsrnamespace": 6,
                "gsrlimit": min(12, limit * 2),
                "prop": "imageinfo",
                "iiprop": "url|size|extmetadata",
                "iiurlwidth": 1920,
                "format": "json",
            },
            headers={"User-Agent": get_user_agent()},
            timeout=20,
        )
        if resp.status_code != 200:
            return downloaded
        pages = ((resp.json().get("query") or {}).get("pages") or {}).values()
    except Exception as exc:
        logger.warning("ESA fetch failed for '%s': %s", query, exc)
        return downloaded

    for page in pages:
        if len(downloaded) >= limit:
            break
        iis = page.get("imageinfo") or []
        if not iis:
            continue
        ii = iis[0]
        url = str(ii.get("thumburl") or ii.get("url") or "").strip()
        if not url or int(ii.get("width") or 0) < 800:
            continue
        pid = _safe_id(str(page.get("pageid", "")))
        fname = f"esa_{pid}.jpg"
        dest = vault_media_dir / fname
        if dest.exists():
            downloaded.append(dest)
            continue
        try:
            if not _download_image(url, dest):
                continue
        except Exception:
            dest.unlink(missing_ok=True)
            continue
        meta = AssetMetadata(
            filename=fname,
            media_type="image",
            title=str(page.get("title") or query).replace("File:", "")[:200],
            source_name="ESA Archive",
            creator="European Space Agency",
            license="CC-BY 4.0",
            url=str(ii.get("descriptionurl") or url),
            width=int(ii.get("width") or 0) or None,
            height=int(ii.get("height") or 0) or None,
            keywords=[query, "ESA", "space", "science"],
            query=query,
        )
        save_metadata(dest, meta)
        downloaded.append(dest)
        time.sleep(0.4)

    return downloaded


def ingest_local_custom_clips(
    episode_dir: Path,
    vault_media_dir: Path,
) -> list[Path]:
    """Copy user-supplied custom clips/photos from episodes/<ep>/custom_clips/ into vault/media/."""
    custom_dir = episode_dir / "custom_clips"
    if not custom_dir.exists():
        return []
    imported: list[Path] = []
    for src_file in sorted(custom_dir.iterdir()):
        if not src_file.is_file():
            continue
        ext = src_file.suffix.lower()
        if ext in IMAGE_EXTS:
            mtype = "image"
        elif ext in VIDEO_EXTS:
            mtype = "video"
        else:
            continue
        fname = f"local_{_safe_id(episode_dir.name[:16])}_{_safe_id(src_file.stem)}{ext}"
        dest = vault_media_dir / fname
        if not dest.exists():
            shutil.copy2(src_file, dest)
        meta = AssetMetadata(
            filename=fname,
            media_type=mtype,
            title=src_file.stem.replace("_", " ").replace("-", " ").title(),
            source_name="Local Custom Clip",
            creator="Channel Archive",
            license="Original / Licensed",
            url=str(src_file.resolve()),
            keywords=[episode_dir.name, "custom_clip"],
            query="custom_clips",
        )
        save_metadata(dest, meta)
        imported.append(dest)
    if imported:
        logger.info("Ingested %d local custom clips from %s", len(imported), custom_dir)
    return imported
