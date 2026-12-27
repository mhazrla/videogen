"""100% Free Auto-SFX Fetcher (Freesound API v2 + Wikimedia Commons Audio fallback) with global cache."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional

import requests

logger = logging.getLogger("src.sfx_fetcher")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
GLOBAL_SFX_DIR = PROJECT_ROOT / "assets" / "sfx"
SFX_EXTS = (".wav", ".mp3", ".m4a", ".ogg", ".flac")

SFX_QUERY_MAP: dict[str, str] = {
    "cable_snap": "metal cable snap whip break",
    "heavy_metal_lock": "heavy metal latch clunk lock",
    "rising_whoosh": "cinematic rising whoosh transition",
    "mechanical_hum": "electric motor machinery hum",
    "bass_drop": "deep sub bass boom impact",
    "power_down": "machine power down turbine spin down",
    "gear_spin": "mechanical gears spinning ratchet",
    "ratchet_click": "metal ratchet pawl click",
    "metal_screech": "metal brake screech friction",
    "crowd_gasp": "audience crowd gasp surprise",
    "hydraulic_hiss": "pneumatic hydraulic air hiss",
    "elevator_ding": "elevator arrival bell chime ding",
}

WIKIMEDIA_UA = "ScaleAndMechanicsVideogen/1.0 (https://github.com/videogen; local-editorial)"


def _load_freesound_key() -> str:
    val = os.environ.get("FREESOUND_API_KEY", "").strip()
    if val:
        return val
    env_path = PROJECT_ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            if k.strip() == "FREESOUND_API_KEY":
                return v.strip().strip('"').strip("'")
    return ""


def _sfx_exists_locally(episode_dir: Path, sfx_cue: str, global_dir: Path) -> Optional[Path]:
    for base in (episode_dir / "assets" / "sfx", global_dir):
        for ext in SFX_EXTS:
            cand = base / f"{sfx_cue}{ext}"
            if cand.exists() and cand.stat().st_size > 0:
                return cand
    return None


def _convert_to_wav_48k(src_audio: Path, out_wav: Path) -> None:
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(src_audio),
        "-t",
        "5.0",
        "-af",
        "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-c:a",
        "pcm_s16le",
        str(out_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not out_wav.exists() or out_wav.stat().st_size == 0:
        raise RuntimeError(f"FFmpeg SFX conversion failed for {src_audio.name}: {proc.stderr[-300:]}")


def _fetch_from_freesound(query: str, api_key: str, tmp_dir: Path) -> Optional[dict[str, Any]]:
    url = "https://freesound.org/apiv2/search/text/"
    params = {
        "query": query,
        "filter": "duration:[0.3 TO 5.0]",
        "fields": "id,name,duration,license,previews,username",
        "page_size": 10,
        "token": api_key,
    }
    resp = requests.get(url, params=params, timeout=20)
    resp.raise_for_status()
    results = (resp.json() or {}).get("results") or []
    if not results:
        return None

    def _lic_rank(item: dict[str, Any]) -> int:
        lic = str(item.get("license") or "").lower()
        if "zero" in lic or "cc0" in lic:
            return 0
        if "by" in lic:
            return 1
        return 2

    results.sort(key=_lic_rank)
    for item in results:
        previews = item.get("previews") or {}
        dl_url = previews.get("preview-hq-mp3") or previews.get("preview-lq-mp3")
        if not dl_url:
            continue
        dl_resp = requests.get(dl_url, timeout=30)
        if dl_resp.status_code != 200 or not dl_resp.content:
            continue
        raw_mp3 = tmp_dir / f"fs_{item.get('id', 'sfx')}.mp3"
        raw_mp3.write_bytes(dl_resp.content)
        return {
            "source": "freesound",
            "id": item.get("id"),
            "title": item.get("name", ""),
            "author": item.get("username", ""),
            "license": item.get("license", "CC"),
            "url": f"https://freesound.org/s/{item.get('id')}/",
            "raw_path": raw_mp3,
        }
    return None


def _fetch_from_wikimedia(query: str, tmp_dir: Path) -> Optional[dict[str, Any]]:
    api_url = "https://commons.wikimedia.org/w/api.php"
    headers = {"User-Agent": WIKIMEDIA_UA}
    search_resp = requests.get(
        api_url,
        params={
            "action": "query",
            "list": "search",
            "srnamespace": 6,
            "srsearch": f"{query} filetype:audio",
            "srlimit": 10,
            "format": "json",
        },
        headers=headers,
        timeout=20,
    )
    search_resp.raise_for_status()
    hits = ((search_resp.json() or {}).get("query") or {}).get("search") or []
    audio_titles = [
        h["title"]
        for h in hits
        if isinstance(h.get("title"), str) and h["title"].lower().endswith((".ogg", ".wav", ".mp3"))
    ]
    if not audio_titles:
        return None

    info_resp = requests.get(
        api_url,
        params={
            "action": "query",
            "titles": "|".join(audio_titles[:5]),
            "prop": "imageinfo",
            "iiprop": "url|extmetadata",
            "format": "json",
        },
        headers=headers,
        timeout=20,
    )
    info_resp.raise_for_status()
    pages = ((info_resp.json() or {}).get("query") or {}).get("pages") or {}
    for page in pages.values():
        infos = page.get("imageinfo") or []
        if not infos:
            continue
        ii = infos[0]
        dl_url = ii.get("url")
        if not dl_url:
            continue
        dl_resp = requests.get(dl_url, headers=headers, timeout=30)
        if dl_resp.status_code != 200 or not dl_resp.content:
            continue
        ext = Path(dl_url.split("?")[0]).suffix or ".ogg"
        raw_file = tmp_dir / f"wm_{page.get('pageid', 'sfx')}{ext}"
        raw_file.write_bytes(dl_resp.content)
        meta = ii.get("extmetadata") or {}
        lic = (meta.get("LicenseShortName") or {}).get("value") or "Wikimedia Commons"
        return {
            "source": "wikimedia_commons",
            "id": page.get("pageid"),
            "title": page.get("title", ""),
            "author": (meta.get("Artist") or {}).get("value", ""),
            "license": lic,
            "url": ii.get("descriptionurl") or dl_url,
            "raw_path": raw_file,
        }
    return None


def _collect_episode_sfx_cues(episode_dir: Path) -> list[str]:
    cues: list[str] = []
    seen: set[str] = set()
    bp_path = episode_dir / "work" / "render_blueprint.json"
    if bp_path.exists():
        try:
            bp = json.loads(bp_path.read_text(encoding="utf-8"))
            for item in ((bp.get("manual_assets_checklist") or {}).get("sfx_files") or []):
                c = str(item.get("sfx_cue") or "").strip()
                if c and c not in seen:
                    seen.add(c)
                    cues.append(c)
        except Exception:
            pass
    if not cues:
        vp_path = episode_dir / "visual_plan.json"
        if vp_path.exists():
            try:
                vp = json.loads(vp_path.read_text(encoding="utf-8"))
                for b in vp.get("beats") or []:
                    c = str(b.get("sfx_cue") or "").strip()
                    if c and c not in seen:
                        seen.add(c)
                        cues.append(c)
            except Exception:
                pass
    return cues


def fetch_sfx_for_episode(
    episode_dir: Path,
    global_sfx_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Fetch missing SFX cues into global cache (Freesound API v2 -> Wikimedia Commons fallback)."""
    ep_dir = Path(episode_dir).resolve()
    gdir = Path(global_sfx_dir).resolve() if global_sfx_dir else GLOBAL_SFX_DIR
    gdir.mkdir(parents=True, exist_ok=True)

    cues = _collect_episode_sfx_cues(ep_dir)
    api_key = _load_freesound_key()
    cached: list[str] = []
    downloaded: list[str] = []
    failed: list[str] = []
    credits: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for cue in cues:
            existing = _sfx_exists_locally(ep_dir, cue, gdir)
            if existing is not None:
                cached.append(cue)
                credits.append({"sfx_cue": cue, "status": "cached", "path": str(existing)})
                continue

            query = SFX_QUERY_MAP.get(cue, cue.replace("_", " "))
            hit: Optional[dict[str, Any]] = None
            if api_key:
                try:
                    hit = _fetch_from_freesound(query, api_key, tmp_dir)
                except Exception as exc:
                    logger.warning("Freesound fetch failed for %s: %s", cue, exc)

            if hit is None:
                try:
                    hit = _fetch_from_wikimedia(query, tmp_dir)
                except Exception as exc:
                    logger.warning("Wikimedia audio fetch failed for %s: %s", cue, exc)

            if hit is None:
                failed.append(cue)
                credits.append({"sfx_cue": cue, "status": "missing", "query": query})
                continue

            out_wav = gdir / f"{cue}.wav"
            try:
                _convert_to_wav_48k(hit["raw_path"], out_wav)
                downloaded.append(cue)
                credits.append(
                    {
                        "sfx_cue": cue,
                        "status": "downloaded",
                        "source": hit["source"],
                        "title": hit["title"],
                        "author": hit["author"],
                        "license": hit["license"],
                        "url": hit["url"],
                        "path": str(out_wav),
                    }
                )
                logger.info("Auto-SFX fetched %s -> %s (%s)", cue, out_wav.name, hit["source"])
            except Exception as exc:
                logger.warning("Auto-SFX conversion failed for %s: %s", cue, exc)
                failed.append(cue)
                credits.append({"sfx_cue": cue, "status": "failed", "error": str(exc)})

    credits_path = ep_dir / "work" / "sfx_credits.json"
    credits_path.parent.mkdir(parents=True, exist_ok=True)
    credits_path.write_text(
        json.dumps({"episode_id": ep_dir.name, "credits": credits}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return {
        "episode_id": ep_dir.name,
        "cached": cached,
        "downloaded": downloaded,
        "failed": failed,
        "credits_path": str(credits_path),
    }
