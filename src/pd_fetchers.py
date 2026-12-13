"""Engineering & Public Domain Video/Image Fetchers: NASA, Wikimedia Video, & DVIDS."""

from __future__ import annotations

import logging
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

import requests

from src.fetchers.base import DEFAULT_USER_AGENT, meta_path_for, save_metadata
from src.schemas import AssetMetadata

logger = logging.getLogger("pd_fetchers")

NASA_SEARCH_URL = "https://images-api.nasa.gov/search"
WIKIMEDIA_API_URL = "https://commons.wikimedia.org/w/api.php"
DVIDS_API_URL = "https://api.dvidshub.net/search"

MAX_VIDEO_BYTES_DEFAULT = 45 * 1024 * 1024


class WikimediaRateLimitError(RuntimeError):
    """Raised when Wikimedia Commons returns HTTP 429 after retries."""


def _safe_slug(text: str, max_len: int = 36) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "_", text or "").strip("_")[:max_len] or "asset"


def _strip_html(raw: str) -> str:
    return re.sub(r"<[^>]+>", "", raw or "").strip()


def download_file(url: str, dest: Path, timeout: int = 60) -> None:
    """Stream-download a remote asset to dest with polite User-Agent."""
    headers = {"User-Agent": DEFAULT_USER_AGENT}
    dest.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(url, headers=headers, stream=True, timeout=timeout) as r:
        r.raise_for_status()
        with dest.open("wb") as fh:
            for chunk in r.iter_content(chunk_size=65536):
                if chunk:
                    fh.write(chunk)


def _check_remote_size_ok(url: str, max_bytes: int, headers: dict[str, str]) -> bool:
    try:
        r = requests.head(url, headers=headers, timeout=10, allow_redirects=True)
        cl = r.headers.get("Content-Length")
        if cl and cl.isdigit() and int(cl) > max_bytes:
            return False
    except Exception:
        pass
    return True


def fetch_nasa_assets(
    query: str,
    out_dir: Path,
    limit: int = 3,
    max_mb: float = 45.0,
    force: bool = False,
) -> list[Path]:
    """Fetch 100% US Public Domain videos and images from NASA Image & Video Library."""
    headers = {"User-Agent": DEFAULT_USER_AGENT}
    max_bytes = int(max_mb * 1024 * 1024)
    saved: list[Path] = []
    try:
        resp = requests.get(
            NASA_SEARCH_URL,
            params={"q": query, "media_type": "video,image"},
            headers=headers,
            timeout=15,
        )
        resp.raise_for_status()
        items = resp.json().get("collection", {}).get("items", [])
    except Exception as exc:
        logger.warning("NASA search failed for %r: %s", query, exc)
        return saved

    for item in items:
        if len(saved) >= limit:
            break
        data_list = item.get("data") or []
        if not data_list:
            continue
        meta_in = data_list[0]
        nasa_id = _safe_slug(meta_in.get("nasa_id", ""), 32)
        mtype = meta_in.get("media_type", "image")
        if mtype not in ("video", "image"):
            continue
        title = (meta_in.get("title") or nasa_id or query).strip()
        creator = (meta_in.get("photographer") or meta_in.get("center") or "NASA").strip()
        keywords = [str(k) for k in (meta_in.get("keywords") or [])[:8]] or [query]

        ext = ".mp4" if mtype == "video" else ".jpg"
        fname = f"nasa_{nasa_id}{ext}"
        dest = out_dir / fname
        if dest.exists() and meta_path_for(dest).exists() and not force:
            saved.append(dest)
            continue

        dl_url = ""
        if mtype == "video":
            coll_url = item.get("href")
            if coll_url:
                try:
                    c_resp = requests.get(coll_url, headers=headers, timeout=12)
                    c_resp.raise_for_status()
                    hrefs = [u for u in c_resp.json() if isinstance(u, str) and u.lower().endswith(".mp4")]
                    for pref in ("~medium.mp4", "~small.mp4", "~mobile.mp4", "~orig.mp4"):
                        hit = next((u for u in hrefs if u.lower().endswith(pref)), None)
                        if hit:
                            dl_url = hit
                            break
                    if not dl_url and hrefs:
                        dl_url = hrefs[0]
                except Exception:
                    dl_url = ""
        else:
            links = item.get("links") or []
            img_link = next((lk.get("href") for lk in links if lk.get("href")), None)
            if img_link:
                dl_url = img_link

        if not dl_url:
            continue
        if mtype == "video" and not _check_remote_size_ok(dl_url, max_bytes, headers):
            logger.info("NASA video %s exceeds %.1f MB; skipping.", nasa_id, max_mb)
            continue

        try:
            download_file(dl_url, dest, timeout=60)
            if dest.stat().st_size > max_bytes:
                dest.unlink(missing_ok=True)
                continue
            save_metadata(
                dest,
                AssetMetadata(
                    filename=dest.name,
                    media_type=mtype,  # type: ignore[arg-type]
                    title=title,
                    source_name="NASA",
                    creator=creator,
                    license="Public Domain (NASA)",
                    url=f"https://images.nasa.gov/details/{meta_in.get('nasa_id', nasa_id)}",
                    keywords=keywords,
                ),
            )
            saved.append(dest)
            time.sleep(0.5)
        except Exception as exc:
            logger.warning("Failed downloading NASA asset %s: %s", dl_url, exc)
            dest.unlink(missing_ok=True)

    return saved


def _convert_video_to_mp4(src_path: Path, dst_mp4: Path) -> bool:
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(src_path),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-an",
        "-movflags",
        "+faststart",
        str(dst_mp4),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    return res.returncode == 0 and dst_mp4.exists() and dst_mp4.stat().st_size > 5000


def fetch_wikimedia_videos(
    query: str,
    out_dir: Path,
    limit: int = 3,
    max_mb: float = 45.0,
    force: bool = False,
) -> list[Path]:
    """Fetch Public Domain / CC engineering & archival videos from Wikimedia Commons."""
    headers = {"User-Agent": DEFAULT_USER_AGENT}
    max_bytes = int(max_mb * 1024 * 1024)
    saved: list[Path] = []
    params = {
        "action": "query",
        "generator": "search",
        "gsrnamespace": "6",
        "gsrsearch": f"{query} filetype:video",
        "gsrlimit": max(limit * 3, 8),
        "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata",
        "format": "json",
    }

    pages: dict[str, Any] = {}
    for attempt in range(3):
        time.sleep(2.0)
        try:
            resp = requests.get(
                WIKIMEDIA_API_URL,
                params=params,
                headers=headers,
                timeout=15,
            )
            if resp.status_code == 429:
                ra = resp.headers.get("Retry-After", "").strip()
                wait_s = float(ra) if ra.replace(".", "", 1).isdigit() else (10.0 * (2**attempt))
                wait_s = min(60.0, max(2.0, wait_s))
                logger.warning(
                    "Wikimedia video HTTP 429 for %r (attempt %d/3); sleeping %.1fs.",
                    query,
                    attempt + 1,
                    wait_s,
                )
                if attempt < 2:
                    time.sleep(wait_s)
                    continue
                raise WikimediaRateLimitError(f"HTTP 429 persisted for query {query!r}")
            resp.raise_for_status()
            pages = resp.json().get("query", {}).get("pages", {})
            break
        except WikimediaRateLimitError:
            raise
        except Exception as exc:
            logger.warning("Wikimedia video search failed for %r: %s", query, exc)
            return saved

    for page in pages.values():
        if len(saved) >= limit:
            break
        ii_list = page.get("imageinfo") or []
        if not ii_list:
            continue
        ii = ii_list[0]
        url = ii.get("url", "")
        size = int(ii.get("size") or 0)
        if not url or (size > 0 and size > max_bytes):
            continue

        extmeta = ii.get("extmetadata") or {}
        lic = _strip_html((extmeta.get("LicenseShortName") or {}).get("value", ""))
        lic_low = lic.lower()
        if not any(ok in lic_low for ok in ("public domain", "pd", "cc0", "cc-by", "cc by")):
            continue
        artist = _strip_html((extmeta.get("Artist") or {}).get("value", "")) or "Wikimedia Commons"
        title_raw = (page.get("title") or "").replace("File:", "").strip()
        stem = _safe_slug(Path(title_raw).stem or str(page.get("pageid", "vid")), 36)
        dest = out_dir / f"wikivid_{stem}.mp4"
        if dest.exists() and meta_path_for(dest).exists() and not force:
            saved.append(dest)
            continue

        orig_ext = Path(url.split("?")[0]).suffix.lower() or ".webm"
        tmp_path = out_dir / f"_tmp_wikivid_{stem}{orig_ext}"
        try:
            download_file(url, tmp_path, timeout=90)
            if orig_ext == ".mp4":
                tmp_path.replace(dest)
            else:
                ok = _convert_video_to_mp4(tmp_path, dest)
                tmp_path.unlink(missing_ok=True)
                if not ok:
                    dest.unlink(missing_ok=True)
                    continue
            save_metadata(
                dest,
                AssetMetadata(
                    filename=dest.name,
                    media_type="video",
                    title=title_raw or stem,
                    source_name="Wikimedia Commons (Video)",
                    creator=artist[:120],
                    license=lic or "Public Domain / CC",
                    url=ii.get("descriptionurl") or url,
                    keywords=[query, "wikimedia", "video"],
                ),
            )
            saved.append(dest)
            time.sleep(1.0)
        except Exception as exc:
            logger.warning("Failed Wikimedia video %s: %s", url, exc)
            tmp_path.unlink(missing_ok=True)
            dest.unlink(missing_ok=True)

    return saved


def fetch_dvids_assets(
    query: str,
    out_dir: Path,
    limit: int = 3,
    force: bool = False,
) -> list[Path]:
    """Optional DVIDS fetcher for US Army Corps of Engineers footage; skips cleanly if no key."""
    api_key = os.getenv("DVIDS_API_KEY", "").strip()
    if not api_key:
        logger.info("DVIDS_API_KEY not set; skipping dvids source")
        return []

    headers = {"User-Agent": DEFAULT_USER_AGENT}
    saved: list[Path] = []
    try:
        resp = requests.get(
            DVIDS_API_URL,
            params={"q": query, "type": "video,image", "max_results": limit, "api_key": api_key},
            headers=headers,
            timeout=15,
        )
        resp.raise_for_status()
        results = resp.json().get("results", [])
    except Exception as exc:
        logger.warning("DVIDS search failed for %r: %s", query, exc)
        return saved

    for item in results:
        if len(saved) >= limit:
            break
        did = _safe_slug(str(item.get("id", "")), 28)
        mtype = "video" if str(item.get("type", "")).lower() == "video" else "image"
        dl_url = item.get("file_url") or item.get("thumbnail_url") or ""
        if not dl_url:
            continue
        ext = ".mp4" if mtype == "video" else ".jpg"
        dest = out_dir / f"dvids_{did}{ext}"
        if dest.exists() and meta_path_for(dest).exists() and not force:
            saved.append(dest)
            continue
        try:
            download_file(dl_url, dest, timeout=60)
            save_metadata(
                dest,
                AssetMetadata(
                    filename=dest.name,
                    media_type=mtype,  # type: ignore[arg-type]
                    title=str(item.get("title") or did),
                    source_name="DVIDS",
                    creator=str(item.get("credit") or "US Army Corps of Engineers / DVIDS"),
                    license="Public Domain (US Gov)",
                    url=str(item.get("url") or dl_url),
                    keywords=[query, "dvids", "engineering"],
                ),
            )
            saved.append(dest)
        except Exception as exc:
            logger.warning("Failed downloading DVIDS %s: %s", dl_url, exc)
            dest.unlink(missing_ok=True)
    return saved
