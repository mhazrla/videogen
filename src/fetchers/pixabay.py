"""Optional Pixabay API fetcher (enabled only when PIXABAY_API_KEY is set in .env)."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from dotenv import load_dotenv

from src.fetchers.base import (
    create_session,
    meta_path_for,
    polite_sleep,
    safe_id,
    save_metadata,
)
from src.schemas import AssetMetadata

logger = logging.getLogger(__name__)

PIXABAY_PHOTO_API = "https://pixabay.com/api/"
PIXABAY_VIDEO_API = "https://pixabay.com/api/videos/"


def fetch_pixabay_assets(
    query: str,
    vault_media_dir: Path,
    photo_limit: int = 2,
    video_limit: int = 1,
    force: bool = False,
) -> list[Path]:
    """Fetch Pixabay photos and videos if PIXABAY_API_KEY is configured."""
    load_dotenv()
    api_key = os.getenv("PIXABAY_API_KEY", "").strip()
    if not api_key:
        return []

    session = create_session()
    saved: list[Path] = []

    if photo_limit > 0:
        try:
            resp = session.get(
                PIXABAY_PHOTO_API,
                params={
                    "key": api_key,
                    "q": query,
                    "image_type": "photo",
                    "orientation": "horizontal",
                    "per_page": max(3, photo_limit),
                    "safesearch": "true",
                },
                timeout=20,
            )
            resp.raise_for_status()
            for hit in resp.json().get("hits", [])[:photo_limit]:
                pid = safe_id(str(hit["id"]))
                out_path = vault_media_dir / f"pixabay_{pid}.jpg"
                mpath = meta_path_for(out_path)
                if out_path.exists() and mpath.exists() and not force:
                    saved.append(out_path)
                    continue
                img_url = hit.get("largeImageURL") or hit.get("webformatURL")
                if not img_url:
                    continue
                out_path.write_bytes(session.get(img_url, timeout=30).content)
                meta = AssetMetadata(
                    filename=out_path.name,
                    media_type="image",
                    title=hit.get("tags") or f"Pixabay Photo {pid}",
                    source_name="Pixabay",
                    creator=hit.get("user") or "Pixabay Contributor",
                    license="Pixabay Content License (Free to use)",
                    url=hit.get("pageURL") or img_url,
                    width=hit.get("imageWidth"),
                    height=hit.get("imageHeight"),
                    keywords=[query],
                )
                save_metadata(out_path, meta)
                saved.append(out_path)
                polite_sleep(0.5)
        except Exception as exc:
            logger.warning("Pixabay photo search failed for %r: %s", query, exc)

    if video_limit > 0:
        try:
            resp = session.get(
                PIXABAY_VIDEO_API,
                params={
                    "key": api_key,
                    "q": query,
                    "per_page": max(3, video_limit),
                    "safesearch": "true",
                },
                timeout=20,
            )
            resp.raise_for_status()
            for hit in resp.json().get("hits", [])[:video_limit]:
                vid_id = safe_id(str(hit["id"]))
                out_path = vault_media_dir / f"pixabay_{vid_id}.mp4"
                mpath = meta_path_for(out_path)
                if out_path.exists() and mpath.exists() and not force:
                    saved.append(out_path)
                    continue
                videos = hit.get("videos", {})
                chosen = videos.get("medium") or videos.get("large") or videos.get("small")
                if not chosen or not chosen.get("url"):
                    continue
                out_path.write_bytes(session.get(chosen["url"], timeout=60).content)
                meta = AssetMetadata(
                    filename=out_path.name,
                    media_type="video",
                    title=hit.get("tags") or f"Pixabay Video {vid_id}",
                    source_name="Pixabay",
                    creator=hit.get("user") or "Pixabay Contributor",
                    license="Pixabay Content License (Free to use)",
                    url=hit.get("pageURL") or chosen["url"],
                    width=chosen.get("width"),
                    height=chosen.get("height"),
                    duration_sec=float(hit.get("duration") or 0.0),
                    keywords=[query],
                )
                save_metadata(out_path, meta)
                saved.append(out_path)
                polite_sleep(0.5)
        except Exception as exc:
            logger.warning("Pixabay video search failed for %r: %s", query, exc)

    return saved
