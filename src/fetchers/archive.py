"""Internet Archive fetcher for Prelinger public domain video clips."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from src.fetchers.base import (
    create_session,
    get_user_agent,
    meta_path_for,
    polite_sleep,
    safe_id,
    save_metadata,
)
from src.schemas import AssetMetadata

logger = logging.getLogger(__name__)

ARCHIVE_SEARCH_URL = "https://archive.org/advancedsearch.php"
ARCHIVE_META_URL = "https://archive.org/metadata/{identifier}"
ARCHIVE_DOWNLOAD_URL = "https://archive.org/download/{identifier}/{filename}"
MAX_SOURCE_BYTES = 80 * 1024 * 1024
CLIP_DURATION_SEC = 35


def _clip_remote_mp4(
    mp4_url: str,
    out_path: Path,
    duration_sec: int = CLIP_DURATION_SEC,
) -> bool:
    """Use FFmpeg stream-copy from t=0 to extract a 35s clip quickly without full download."""
    ua = get_user_agent()
    cmd = [
        "ffmpeg",
        "-y",
        "-user_agent",
        ua,
        "-rw_timeout",
        "15000000",
        "-i",
        mp4_url,
        "-t",
        str(duration_sec),
        "-c:v",
        "copy",
        "-an",
        "-movflags",
        "+faststart",
        str(out_path),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        return res.returncode == 0 and out_path.exists() and out_path.stat().st_size >= 50_000
    except subprocess.TimeoutExpired:
        logger.warning("FFmpeg stream-copy timed out for %s", mp4_url)
        return False


def fetch_prelinger_videos(
    query: str,
    vault_media_dir: Path,
    limit: int = 2,
    force: bool = False,
) -> list[Path]:
    """Search Internet Archive Prelinger collection and fetch short MP4 clips (<80 MB)."""
    session = create_session()
    terms = [t.strip() for t in query.split() if len(t.strip()) > 2]
    or_query = " OR ".join(terms) if terms else query
    params = {
        "q": f"collection:prelinger AND mediatype:movies AND ({or_query})",
        "fl[]": ["identifier", "title", "creator", "licenseurl"],
        "rows": max(limit * 6, 12),
        "page": 1,
        "output": "json",
    }

    saved: list[Path] = []
    try:
        resp = session.get(ARCHIVE_SEARCH_URL, params=params, timeout=20)
        resp.raise_for_status()
        docs = resp.json().get("response", {}).get("docs", [])
    except Exception as exc:
        logger.warning("Internet Archive search failed for %r: %s", query, exc)
        return saved
    finally:
        polite_sleep(1.0)

    for doc in docs:
        if len(saved) >= limit:
            break

        identifier = doc.get("identifier")
        if not identifier:
            continue

        fid = safe_id(identifier)
        out_path = vault_media_dir / f"archive_{fid}.mp4"
        mpath = meta_path_for(out_path)
        if out_path.exists() and out_path.stat().st_size > 0 and mpath.exists() and not force:
            logger.info("Already cached: %s", out_path.name)
            saved.append(out_path)
            continue

        try:
            meta_resp = session.get(
                ARCHIVE_META_URL.format(identifier=identifier), timeout=15
            )
            meta_resp.raise_for_status()
            meta_json = meta_resp.json()
        except Exception as exc:
            logger.warning("Failed metadata for %s: %s", identifier, exc)
            polite_sleep(1.0)
            continue
        finally:
            polite_sleep(1.0)

        files = meta_json.get("files", [])
        mp4_candidates = [
            f
            for f in files
            if str(f.get("name", "")).lower().endswith(".mp4")
            and 0 < int(f.get("size") or 0) <= MAX_SOURCE_BYTES
        ]
        if not mp4_candidates:
            logger.info("Skipping %s: no MP4 <= 80 MB available.", identifier)
            continue

        # Prefer non-512kb if available, else smallest <= 80 MB
        mp4_candidates.sort(
            key=lambda f: (
                1 if "512kb" in str(f.get("name", "")).lower() else 0,
                int(f.get("size") or 0),
            )
        )
        chosen = mp4_candidates[0]
        fname = chosen["name"]
        size_bytes = int(chosen.get("size") or 0)
        mp4_url = ARCHIVE_DOWNLOAD_URL.format(identifier=identifier, filename=fname)

        logger.info(
            "Clipping Prelinger video %s (%s, %.1f MB)...",
            identifier,
            fname,
            size_bytes / (1024 * 1024),
        )
        if not _clip_remote_mp4(mp4_url, out_path):
            out_path.unlink(missing_ok=True)
            continue

        creator_raw = doc.get("creator") or "Prelinger Archives"
        creator_str = ", ".join(str(c) for c in creator_raw) if isinstance(creator_raw, list) else str(creator_raw)
        title_raw = doc.get("title") or identifier
        title_str = str(title_raw[0]) if isinstance(title_raw, list) else str(title_raw)

        meta = AssetMetadata(
            filename=out_path.name,
            media_type="video",
            title=title_str[:200],
            source_name="Internet Archive (Prelinger)",
            creator=creator_str[:120] or "Prelinger Archives",
            license="Public Domain",
            url=f"https://archive.org/details/{identifier}",
            duration_sec=float(CLIP_DURATION_SEC),
            keywords=[query],
        )
        save_metadata(out_path, meta)
        saved.append(out_path)
        logger.info("Saved Prelinger clip: %s", out_path.name)
        polite_sleep(1.0)

    return saved
