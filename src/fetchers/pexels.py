"""Optional Pexels API fetcher (enabled only when PEXELS_API_KEY is set in .env)."""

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

PEXELS_PHOTO_API = "https://api.pexels.com/v1/search"
PEXELS_VIDEO_API = "https://api.pexels.com/videos/search"


def fetch_pexels_assets(
    query: str,
    vault_media_dir: Path,
    photo_limit: int = 2,
    video_limit: int = 1,
    force: bool = False,
) -> list[Path]:
    """Fetch Pexels photos and videos if PEXELS_API_KEY is configured."""
    load_dotenv()
    api_key = os.getenv("PEXELS_API_KEY", "").strip()
    if not api_key:
        return []

    session = create_session({"Authorization": api_key})
    saved: list[Path] = []

    if photo_limit > 0:
        try:
            resp = session.get(
                PEXELS_PHOTO_API,
                params={"query": query, "per_page": photo_limit, "orientation": "landscape"},
                timeout=20,
            )
            resp.raise_for_status()
            for photo in resp.json().get("photos", []):
                pid = safe_id(str(photo["id"]))
                out_path = vault_media_dir / f"pexels_{pid}.jpg"
                mpath = meta_path_for(out_path)
                if out_path.exists() and mpath.exists() and not force:
                    saved.append(out_path)
                    continue
                img_url = photo.get("src", {}).get("large2x") or photo.get("src", {}).get("original")
                if not img_url:
                    continue
                img_bytes = session.get(img_url, timeout=30).content
                out_path.write_bytes(img_bytes)
                meta = AssetMetadata(
                    filename=out_path.name,
                    media_type="image",
                    title=photo.get("alt") or f"Pexels Photo {pid}",
                    source_name="Pexels",
                    creator=photo.get("photographer") or "Pexels Contributor",
                    license="Pexels License (Free to use)",
                    url=photo.get("url") or img_url,
                    width=photo.get("width"),
                    height=photo.get("height"),
                    keywords=[query],
                )
                save_metadata(out_path, meta)
                saved.append(out_path)
                polite_sleep(0.5)
        except Exception as exc:
            logger.warning("Pexels photo search failed for %r: %s", query, exc)

    if video_limit > 0:
        try:
            resp = session.get(
                PEXELS_VIDEO_API,
                params={"query": query, "per_page": video_limit, "orientation": "landscape"},
                timeout=20,
            )
            resp.raise_for_status()
            for vid in resp.json().get("videos", []):
                vid_id = safe_id(str(vid["id"]))
                out_path = vault_media_dir / f"pexels_{vid_id}.mp4"
                mpath = meta_path_for(out_path)
                if out_path.exists() and mpath.exists() and not force:
                    saved.append(out_path)
                    continue
                hd_files = [
                    f for f in vid.get("video_files", [])
                    if f.get("file_type") == "video/mp4" and int(f.get("width") or 0) >= 1280
                ]
                hd_files.sort(key=lambda x: int(x.get("width") or 0))
                if not hd_files:
                    continue
                vid_url = hd_files[0]["link"]
                vid_bytes = session.get(vid_url, timeout=60).content
                out_path.write_bytes(vid_bytes)
                meta = AssetMetadata(
                    filename=out_path.name,
                    media_type="video",
                    title=f"Pexels Video {vid_id}",
                    source_name="Pexels",
                    creator=vid.get("user", {}).get("name") or "Pexels Contributor",
                    license="Pexels License (Free to use)",
                    url=vid.get("url") or vid_url,
                    duration_sec=float(vid.get("duration") or 0.0),
                    keywords=[query],
                )
                save_metadata(out_path, meta)
                saved.append(out_path)
                polite_sleep(0.5)
        except Exception as exc:
            logger.warning("Pexels video search failed for %r: %s", query, exc)

    return saved
