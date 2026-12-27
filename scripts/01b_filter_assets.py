"""Stage 01b: Filter corrupt/low-res/blank assets and downscale oversized images."""

from __future__ import annotations

import argparse
import json
import logging
import re
import shutil
import sys
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.fetchers.base import meta_path_for
from src.local_vision_guard import evaluate_asset_local_guardrails
from src.schemas import AssetMetadata, BriefConfig
from src.visual_guardrail import check_topic_relevance

Image.MAX_IMAGE_PIXELS = None

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("01b_filter_assets")

VAULT_MEDIA_DIR = PROJECT_ROOT / "vault" / "media"
VAULT_QUARANTINE_DIR = PROJECT_ROOT / "vault" / "quarantine"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm"}

MAX_IMAGE_WIDTH = 2560
MIN_IMAGE_WIDTH = 800
MIN_VIDEO_WIDTH = 480  # Prelinger archival SD transfers are often 640x480 or 720x480
MIN_ASPECT = 0.35
MAX_ASPECT = 3.5


def quarantine_asset(media_path: Path, reason: str) -> None:
    """Move media file and its sidecar .meta.json to vault/quarantine/."""
    if not media_path.exists():
        return
    VAULT_QUARANTINE_DIR.mkdir(parents=True, exist_ok=True)
    dst_media = VAULT_QUARANTINE_DIR / media_path.name
    shutil.move(str(media_path), str(dst_media))
    mpath = meta_path_for(media_path)
    if mpath.exists():
        shutil.move(str(mpath), str(VAULT_QUARANTINE_DIR / mpath.name))
    logger.warning("Quarantined %s: %s", media_path.name, reason)


def _update_meta_dimensions(
    media_path: Path, width: int, height: int, duration_sec: float | None = None
) -> None:
    mpath = meta_path_for(media_path)
    if not mpath.exists():
        return
    try:
        meta = AssetMetadata.model_validate_json(mpath.read_text(encoding="utf-8"))
        meta.width = width
        meta.height = height
        if duration_sec is not None:
            meta.duration_sec = round(duration_sec, 2)
        mpath.write_text(meta.model_dump_json(indent=2), encoding="utf-8")
    except Exception as exc:
        logger.warning("Could not update metadata for %s: %s", media_path.name, exc)


def compute_dhash64(img: Image.Image) -> int:
    """Compute a 64-bit difference hash (dHash) using Pillow + NumPy."""
    gray = ImageOps.exif_transpose(img).convert("L").resize((9, 8), Image.Resampling.BILINEAR)
    arr = np.asarray(gray, dtype=np.int16)
    diff = arr[:, 1:] > arr[:, :-1]
    bits = 0
    for b in diff.flatten():
        bits = (bits << 1) | int(bool(b))
    return bits


def hamming_distance64(h1: int, h2: int) -> int:
    """Return Hamming distance between two 64-bit hashes."""
    return (h1 ^ h2).bit_count()


def _compute_media_dhash_and_area(media_path: Path) -> tuple[int, int] | None:
    """Return (dhash64, pixel_area) for an image or video middle frame."""
    ext = media_path.suffix.lower()
    try:
        if ext in IMAGE_EXTS:
            with Image.open(media_path) as im:
                im = ImageOps.exif_transpose(im)
                w, h = im.size
                return compute_dhash64(im), w * h
        cap = cv2.VideoCapture(str(media_path))
        try:
            fc = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            if fc <= 0 or w <= 0 or h <= 0:
                return None
            cap.set(cv2.CAP_PROP_POS_FRAMES, fc // 2)
            ok, frame = cap.read()
            if not ok or frame is None:
                return None
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            return compute_dhash64(Image.fromarray(rgb)), w * h
        finally:
            cap.release()
    except Exception:
        return None


def process_image(img_path: Path) -> tuple[bool, str]:
    """Validate and optionally downscale an image. Returns (passed, status_msg)."""
    try:
        with Image.open(img_path) as im:
            im.load()
            im = ImageOps.exif_transpose(im)
            w, h = im.size
            if w < MIN_IMAGE_WIDTH or h < 450:
                return False, f"resolution too low ({w}x{h} < {MIN_IMAGE_WIDTH}px)"
            aspect = w / max(1, h)
            if aspect < MIN_ASPECT or aspect > MAX_ASPECT:
                return False, f"extreme aspect ratio ({aspect:.2f})"

            if w > MAX_IMAGE_WIDTH:
                new_h = max(1, int(round(h * (MAX_IMAGE_WIDTH / w))))
                resized = im.convert("RGB").resize(
                    (MAX_IMAGE_WIDTH, new_h), Image.Resampling.LANCZOS
                )
                save_kwargs = {"quality": 92} if img_path.suffix.lower() in {".jpg", ".jpeg"} else {}
                resized.save(img_path, **save_kwargs)
                logger.info("Downscaled %s: %dx%d -> %dx%d", img_path.name, w, h, MAX_IMAGE_WIDTH, new_h)
                w, h = MAX_IMAGE_WIDTH, new_h

        _update_meta_dimensions(img_path, w, h)
        return True, f"ok ({w}x{h})"
    except Exception as exc:
        return False, f"corrupt image ({exc})"


_PRELINGER_TITLE_MARKERS = (
    "presents",
    "copyright",
    "library of congress",
    "national film registry",
    "end titles",
    "intermission",
    "coming attractions",
)


def _is_prelinger_asset(vid_path: Path) -> bool:
    if vid_path.name.lower().startswith("archive_"):
        return True
    mpath = meta_path_for(vid_path)
    if mpath.exists():
        try:
            meta = AssetMetadata.model_validate_json(mpath.read_text(encoding="utf-8"))
            src = (meta.source_name or "").lower()
            if "prelinger" in src or "internet archive" in src:
                return True
        except Exception:
            pass
    return False


def _has_prelinger_title_boilerplate(vid_path: Path) -> str | None:
    mpath = meta_path_for(vid_path)
    if not mpath.exists():
        return None
    try:
        meta = AssetMetadata.model_validate_json(mpath.read_text(encoding="utf-8"))
        title_lower = (meta.title or "").lower()
        for marker in _PRELINGER_TITLE_MARKERS:
            if marker in title_lower:
                return marker
    except Exception:
        pass
    return None


def process_video(vid_path: Path) -> tuple[bool, str]:
    """Validate video readability, resolution, and dark/static/title-card frames via OpenCV."""
    is_prelinger = _is_prelinger_asset(vid_path)
    if is_prelinger:
        marker = _has_prelinger_title_boilerplate(vid_path)
        if marker:
            return False, f"prelinger title-card boilerplate in metadata ('{marker}')"

    cap = cv2.VideoCapture(str(vid_path))
    if not cap.isOpened():
        return False, "cannot open video with OpenCV"

    try:
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)

        if frame_count < 10 or fps <= 0.0 or w <= 0 or h <= 0:
            return False, f"invalid video stream (frames={frame_count}, fps={fps:.1f}, {w}x{h})"
        if w < MIN_VIDEO_WIDTH:
            return False, f"video width too low ({w}x{h} < {MIN_VIDEO_WIDTH}px)"
        aspect = w / max(1, h)
        if aspect < MIN_ASPECT or aspect > MAX_ASPECT:
            return False, f"extreme aspect ratio ({aspect:.2f})"

        sample_ratios = [0.1, 0.3, 0.5, 0.7, 0.9]
        sample_frames: list[np.ndarray] = []
        for r in sample_ratios:
            idx = min(frame_count - 1, max(0, int(frame_count * r)))
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if ok and frame is not None:
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                sample_frames.append(gray)

        if len(sample_frames) < 3:
            return False, "failed to decode sample frames"

        bad_frames = 0
        title_card_frames = 0
        prev_gray: np.ndarray | None = None
        for gray in sample_frames:
            mean_val = float(np.mean(gray))
            std_val = float(np.std(gray))
            is_dark_or_flat = mean_val < 15.0 or std_val < 5.0
            is_static = False
            if prev_gray is not None and prev_gray.shape == gray.shape:
                diff = float(np.mean(cv2.absdiff(prev_gray, gray)))
                if diff < 1.2:
                    is_static = True
                if is_prelinger and diff < 2.5:
                    dark_ratio = float(np.mean(gray < 30))
                    bright_ratio = float(np.mean(gray > 170))
                    if dark_ratio > 0.70 and 0.005 < bright_ratio < 0.25:
                        title_card_frames += 1
            if is_dark_or_flat or is_static:
                bad_frames += 1
            prev_gray = gray

        if is_prelinger and (title_card_frames / len(sample_frames)) >= 0.60:
            return False, "prelinger static text title-card detected"

        bad_ratio = bad_frames / len(sample_frames)
        if bad_ratio > 0.75:
            return False, f"{bad_ratio * 100:.0f}% frames dark/static (>75%)"

        duration_sec = frame_count / fps
        _update_meta_dimensions(vid_path, w, h, duration_sec=duration_sec)
        return True, f"ok ({w}x{h}, {duration_sec:.1f}s)"
    finally:
        cap.release()


_NON_ENGINEERING_MUSEUM_RE = re.compile(
    r"\b(bulla|jewelry|jewellery|amulet|coin|coins|pottery|portrait|painting|vase|figurine|necklace|earring|bracelet)\b",
    re.IGNORECASE,
)
_NON_ENGINEERING_COMMERCIAL_RE = re.compile(
    r"(sanrafaelmuseum\w*|\b(?:gardiner\s+house|shop|storefront|office\s+building|department\s+store|shopping|supermarket|hotel|restaurant|cafe|house\s+c\.|mangle|wringer|laundry|sink|calandar|press\s+to\s+smooth\s+clothes|belize\s+city|bedandbarge)\b)",
    re.IGNORECASE,
)
_NON_CIVIL_DOMAIN_RE = re.compile(
    r"(\b(?:molecule|molecular|protein|electrostatic|gap\s+junction|biology|biological|cellular|dna|rna|enzyme|bacteria|virus|ion\s+channel|eso|black\s+hole|nebula|galaxy|ngc\s+\d+|observatory|telescope|exoplanet|supernova|quasar|desert|sand\s+dunes?|diy|backyard|pvc\s+pipe|hcc\s+hydraulic\s+ram|katrina|hurricane|lower\s+9th\s+ward|grounded\s+barge|debris|rubble|disaster|itinerari\s+de\s+l.?aigua|ruta\s+de\s+l.?aigua)\b|www\.eso\.org)",
    re.IGNORECASE,
)
_ROMAN_AQUEDUCT_RE = re.compile(
    r"\b(segovia|acueducto\s+de\s+segovia|pont\s+du\s+gard|jerwan|roman\s+aqueduct|ancient\s+aqueduct)\b",
    re.IGNORECASE,
)
_UNRELATED_RAILWAY_RE = re.compile(
    r"\b(bahnhof|weiche|schönefeld|schonefeld|bf\s+\w+)\b",
    re.IGNORECASE,
)


def _load_manifest_assets(episode_dir: Path) -> set[str] | None:
    """Load allowed asset filenames from episode (and companion_of parent) fetch_manifest.json."""
    ep_dir = Path(episode_dir).resolve()
    manifests: list[Path] = []
    own_manifest = ep_dir / "work" / "fetch_manifest.json"
    if own_manifest.exists():
        manifests.append(own_manifest)

    brief_path = ep_dir / "brief.json"
    if brief_path.exists():
        try:
            brief = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))
            if brief.companion_of:
                parent_manifest = ep_dir.parent / brief.companion_of / "work" / "fetch_manifest.json"
                if parent_manifest.exists():
                    manifests.append(parent_manifest)
        except Exception:
            pass

    if not manifests:
        return None

    allowed: set[str] = set()
    quarantined_names = {p.name for p in VAULT_QUARANTINE_DIR.glob("*")} if VAULT_QUARANTINE_DIR.exists() else set()
    for mp in manifests:
        try:
            data = json.loads(mp.read_text(encoding="utf-8"))
            for x in data.get("assets", []):
                name = str(x).strip()
                if name and name not in quarantined_names:
                    allowed.add(name)
        except Exception:
            continue
    return allowed


_WIND_TURBINE_OFFTOPIC_RE = re.compile(
    r"\b("
    r"windmill|windmills|dutch|kinderdijk|wooden\s+mill|zaanse\s+schans|don\s+quixote|pinwheel|toy|paper|"
    r"airplane|airplanes|aircraft|jet\s+engine|boeing|airbus|helicopter|helicopters|propeller|ceiling\s+fan|desk\s+fan|hair\s+dryer|"
    r"escalator|escalators|subway|canal|barge|aqueduct|swing\s+bridge|lock|car|cars|excavator|barn|bunker|"
    r"fairy|fantasy|black\s+hole|supermarket|wormhole|portal|digital\s+art|telecommunication\s+tower"
    r")\b",
    re.IGNORECASE,
)


def _has_wind_turbine_offtopic_term(media_path: Path) -> str | None:
    """Return matched off-topic term across filename + title + tags + description + source_query."""
    hay_parts = [media_path.name]
    mpath = meta_path_for(media_path)
    if mpath.exists():
        try:
            raw = json.loads(mpath.read_text(encoding="utf-8"))
            for key in ("title", "creator", "url", "description", "source_query"):
                val = raw.get(key)
                if val:
                    hay_parts.append(str(val))
            for key in ("tags", "keywords"):
                val = raw.get(key)
                if isinstance(val, list):
                    hay_parts.extend(str(x) for x in val if x)
                elif val:
                    hay_parts.append(str(val))
        except Exception:
            pass
    hay = " ".join(hay_parts)
    m = _WIND_TURBINE_OFFTOPIC_RE.search(hay)
    return m.group(1).lower() if m else None


def _has_museum_non_engineering_term(
    media_path: Path, is_waterway_topic: bool = False, is_roman_topic: bool = False
) -> str | None:
    """Return matched non-engineering museum/commercial/non-civil/unrelated-railway term."""
    if not media_path.name.lower().startswith(("wikimedia_", "wikivid_")):
        return None
    mpath = meta_path_for(media_path)
    if not mpath.exists():
        return None
    try:
        meta = AssetMetadata.model_validate_json(mpath.read_text(encoding="utf-8"))
        hay = f"{meta.title} {meta.creator} {meta.url} {' '.join(meta.keywords or [])}"
        for rx in (_NON_ENGINEERING_MUSEUM_RE, _NON_ENGINEERING_COMMERCIAL_RE, _NON_CIVIL_DOMAIN_RE):
            m = rx.search(hay)
            if m:
                return m.group(1).lower()
        if not is_roman_topic:
            mr = _ROMAN_AQUEDUCT_RE.search(hay)
            if mr:
                return mr.group(1).lower()
        if is_waterway_topic:
            m3 = _UNRELATED_RAILWAY_RE.search(hay)
            if m3:
                return m3.group(1).lower()
        return None
    except Exception:
        return None


def _vision_positive_subject_gate(
    media_path: Path, brief_cfg: BriefConfig | None, pool: Any = None
) -> tuple[bool, str]:
    """Verify via Vision LLM that image/keyframe genuinely depicts the episode topic and has no people/watermarks."""
    if brief_cfg is None or not getattr(brief_cfg, "enable_vision_qc", False):
        return True, ""
    try:
        import io
        from PIL import Image, ImageOps

        ext = media_path.suffix.lower()
        img_bytes: bytes | None = None
        if ext in IMAGE_EXTS:
            with Image.open(media_path) as im:
                thumb = ImageOps.exif_transpose(im).convert("RGB")
                thumb.thumbnail((512, 512), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                thumb.save(buf, format="JPEG", quality=82)
                img_bytes = buf.getvalue()
        elif ext in VIDEO_EXTS:
            cap = cv2.VideoCapture(str(media_path))
            if cap.isOpened():
                total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                if total > 0:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * 0.35))
                ok, frame = cap.read()
                cap.release()
                if ok and frame is not None:
                    ok_enc, enc = cv2.imencode(".jpg", frame)
                    if ok_enc:
                        img_bytes = enc.tobytes()
        if not img_bytes:
            return False, "vision_qc_unreadable_media"

        if pool is None:
            from studio.gemini_pool import get_pool
            pool = get_pool()

        no_people = (
            "AND completely free of visible people, shoppers, pedestrians, or faces (even at frame edges)"
            if getattr(brief_cfg, "visual_guardrail_mode", "off") == "objects_only"
            else ""
        )
        topic_low = f"{brief_cfg.title} {brief_cfg.topic}".lower()
        if "wind turbine" in topic_low or "wind farm" in topic_low:
            prompt = (
                f"Documentary Topic: {brief_cfg.title} — {brief_cfg.topic}\n"
                "Does this image/frame genuinely show a modern wind turbine (3 white/composite blades), "
                "its structural or mechanical components (rotor hub, nacelle, gearbox, electric generator, "
                "hydraulic disc brake, drive shaft, high-voltage switchgear, tapered steel tower, concrete/monopile foundation), "
                "or real hurricane/storm clouds and offshore ocean waves "
                f"{no_people}?\n"
                "HARD REJECT (pass=false) if the image shows ANY person/technician (including workers in harnesses on a nacelle or near blades), "
                "traditional wooden/Dutch windmills, airplanes/helicopters/jet engines/fans, cartoons/fantasy illustrations, "
                "or prominent text watermarks/logos.\n"
                'Return JSON only: {"pass": true|false, "score": 0-10, "reason": "short reason"}'
            )
        elif "escalator" in topic_low or "moving walkway" in topic_low:
            prompt = (
                f"Documentary Topic: {brief_cfg.title} — {brief_cfg.topic}\n"
                "Apakah gambar ini benar-benar menampilkan objek nyata yang relevan dengan topik eskalator/mesin "
                "(eskalator, tangga berjalan, anak tangga logam, comb plate, ruang mesin lift/eskalator, "
                "roda gigi/rantai/sproket/motor listrik/gearbox, atau panel kontrol industri) "
                f"{no_people}?\n"
                "Jawab REJECT keras (pass=false) jika gambar berisi jembatan, kapal, kanal, kendaraan/mobil/ekskavator, "
                "gudang kayu/bangunan luar, ilustrasi fantasi/kartun, watermark/teks mencolok, atau manusia yang mencolok.\n"
                'Return JSON only: {"pass": true|false, "score": 0-10, "reason": "short reason"}'
            )
        else:
            prompt = (
                f"Documentary Topic: {brief_cfg.title} — {brief_cfg.topic}\n"
                f"Does this image genuinely depict a relevant real-world mechanical, architectural, or industrial subject for this topic {no_people}, "
                "AND is it free of distracting watermarks/logos (such as PHOTOBRAHM, Shutterstock, Getty) or unrelated scenes "
                "(bridges, ships, canals, cars, excavators, wooden sheds/barns, fantasy illustrations, cartoons)?\n"
                'Return JSON only: {"pass": true|false, "score": 0-10, "reason": "short reason"}'
            )
        raw = pool.generate_vision(
            prompt=prompt,
            image_bytes=img_bytes,
            mime_type="image/jpeg",
            system_prompt="You are a strict documentary visual asset curator. Output valid JSON only.",
            temperature=0.1,
            json_mode=True,
        )
        time.sleep(0.45)  # Pace requests so Gemini RPM quota remains available for stage 02 diagram generation
        txt = (raw or "").strip()
        if txt.startswith("```"):
            txt = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", txt)
            txt = re.sub(r"\s*```$", "", txt).strip()
        parsed = json.loads(txt)
        score_val = parsed.get("score")
        score_ok = True if score_val is None else (float(score_val) >= 6.0)
        if not bool(parsed.get("pass", False)) or not score_ok:
            return False, f"vision_subject_rejected: {str(parsed.get('reason', 'off_topic_or_low_score'))[:120]}"
        return True, ""
    except Exception as exc:
        return False, f"vision_qc_error_fail_closed: {str(exc)[:120]}"


def run(episode_dir: Path, force: bool = False) -> None:
    report_path = episode_dir / "work" / "filter_report.json"
    approved_path = episode_dir / "work" / "approved_assets.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    VAULT_MEDIA_DIR.mkdir(parents=True, exist_ok=True)

    ep_media_dir = episode_dir / "work" / "media"
    scan_dirs: list[Path] = []
    if ep_media_dir.exists() and any(
        p.is_file() and p.suffix.lower() in (IMAGE_EXTS | VIDEO_EXTS) for p in ep_media_dir.iterdir()
    ):
        scan_dirs.append(ep_media_dir)
    brief_path = episode_dir / "brief.json"
    if brief_path.exists():
        try:
            _b = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))
            if _b.companion_of:
                parent_ep_dir = episode_dir.parent / _b.companion_of
                parent_approved_p = parent_ep_dir / "work" / "approved_assets.json"
                p_media = parent_ep_dir / "work" / "media"
                if parent_approved_p.exists() and p_media.exists():
                    parent_assets = json.loads(parent_approved_p.read_text(encoding="utf-8")).get("assets", [])
                    reused_approved = [
                        fn
                        for fn in parent_assets
                        if (p_media / fn).exists() and not (VAULT_QUARANTINE_DIR / fn).exists()
                    ]
                    if reused_approved:
                        approved_path.write_text(
                            json.dumps(
                                {
                                    "episode_id": _b.episode_id,
                                    "companion_of": _b.companion_of,
                                    "total": len(reused_approved),
                                    "assets": reused_approved,
                                },
                                indent=2,
                            ),
                            encoding="utf-8",
                        )
                        report_path.write_text(
                            json.dumps(
                                {
                                    "episode_id": _b.episode_id,
                                    "reused_from_parent": _b.companion_of,
                                    "passed_count": len(reused_approved),
                                    "passed_details": {fn: "reused_from_parent" for fn in reused_approved},
                                },
                                indent=2,
                            ),
                            encoding="utf-8",
                        )
                        logger.info(
                            "Companion fast-path: reused %d pre-approved assets from %s (skipped re-scan).",
                            len(reused_approved),
                            _b.companion_of,
                        )
                        return
                if p_media.exists():
                    scan_dirs.append(p_media)
        except Exception:
            pass
    if not scan_dirs:
        scan_dirs.append(VAULT_MEDIA_DIR)

    media_files = sorted(
        p
        for d in scan_dirs
        for p in d.iterdir()
        if p.is_file() and p.suffix.lower() in (IMAGE_EXTS | VIDEO_EXTS)
    )
    quarantined_skipped = [p.name for p in media_files if (VAULT_QUARANTINE_DIR / p.name).exists()]
    if quarantined_skipped:
        media_files = [p for p in media_files if not (VAULT_QUARANTINE_DIR / p.name).exists()]
        logger.info("Quarantine exclusion: skipped %d quarantined asset(s) (%s).", len(quarantined_skipped), ", ".join(quarantined_skipped[:5]))
    if scan_dirs == [VAULT_MEDIA_DIR]:
        allowed_manifest = _load_manifest_assets(episode_dir)
        if allowed_manifest is not None:
            media_files = [p for p in media_files if p.name in allowed_manifest]
            logger.info(
                "Episode manifest isolation: %d assets scoped to %s.",
                len(media_files),
                episode_dir.name,
            )
    else:
        logger.info(
            "Per-episode media isolation: scanning %d assets in %s.",
            len(media_files),
            ", ".join(str(d.relative_to(PROJECT_ROOT)) if d.is_relative_to(PROJECT_ROOT) else str(d) for d in scan_dirs),
        )

    strict_eng_filter = False
    is_waterway_topic = False
    is_roman_topic = False
    is_wind_turbine_topic = False
    brief_cfg: BriefConfig | None = None
    brief_path = episode_dir / "brief.json"
    if brief_path.exists():
        try:
            brief = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))
            brief_cfg = brief
            strict_eng_filter = (
                brief.style_preset_id in ("halal_mega_engineering", "shorts_mega_engineering")
                or brief.visual_guardrail_mode == "objects_only"
            )
            topic_hay = f"{brief.title} {brief.topic} {brief.era_context}".lower()
            is_waterway_topic = any(k in topic_hay for k in ("canal", "aqueduct", "waterway", "lock")) and not any(
                k in topic_hay for k in ("rail", "train", "locomotive", "railway")
            )
            is_roman_topic = any(k in topic_hay for k in ("roman", "rome", "segovia", "pont du gard", "ancient"))
            is_wind_turbine_topic = any(
                k in topic_hay for k in ("wind turbine", "wind turbines", "wind farm", "nacelle", "feathering")
            )
        except Exception:
            strict_eng_filter = False

    previous_checked: dict[str, str] = {}
    if report_path.exists() and not force:
        try:
            prev = json.loads(report_path.read_text(encoding="utf-8"))
            previous_checked = prev.get("passed_details", {})
        except Exception:
            previous_checked = {}

    unchecked = [p for p in media_files if force or p.name not in previous_checked]
    if not unchecked and media_files and report_path.exists() and not force:
        logger.info(
            "Idempotent skip: all %d media files in vault/media/ already filtered.",
            len(media_files),
        )
        return

    passed_details: dict[str, str] = dict(previous_checked) if not force else {}
    quarantined_details: dict[str, str] = {}
    accepted_hashes: list[tuple[Path, int, int]] = []

    for media_path in unchecked:
        if strict_eng_filter:
            museum_term = _has_museum_non_engineering_term(
                media_path, is_waterway_topic=is_waterway_topic, is_roman_topic=is_roman_topic
            )
            if museum_term:
                msg = f"non-engineering museum/archaeology term '{museum_term}'"
                quarantined_details[media_path.name] = msg
                quarantine_asset(media_path, msg)
                continue
        if is_wind_turbine_topic:
            wt_off = _has_wind_turbine_offtopic_term(media_path)
            if wt_off:
                msg = f"wind-turbine metadata blacklist '{wt_off}'"
                quarantined_details[media_path.name] = msg
                quarantine_asset(media_path, msg)
                continue
        ext = media_path.suffix.lower()
        if ext in IMAGE_EXTS:
            ok, msg = process_image(media_path)
        else:
            ok, msg = process_video(media_path)

        if ok:
            if brief_cfg is not None:
                topic_ctx = f"{brief_cfg.title} {brief_cfg.topic} {brief_cfg.era_context}"
                hay = media_path.name
                mpath = meta_path_for(media_path)
                if mpath.exists():
                    try:
                        m_raw = json.loads(mpath.read_text(encoding="utf-8"))
                        def _join_meta(val: Any) -> str:
                            if isinstance(val, list):
                                return " ".join(str(x) for x in val if x)
                            return str(val or "")
                        hay = " ".join([
                            media_path.name,
                            str(m_raw.get("title", "")),
                            _join_meta(m_raw.get("tags")),
                            _join_meta(m_raw.get("keywords")),
                            str(m_raw.get("description", "")),
                            str(m_raw.get("source_query", "")),
                            str(m_raw.get("creator", "")),
                        ])
                    except Exception:
                        pass
                rel_reason = check_topic_relevance(hay, topic_ctx)
                if rel_reason:
                    quarantined_details[media_path.name] = rel_reason
                    quarantine_asset(media_path, rel_reason)
                    continue
            if not media_path.name.startswith("local_"):
                check_person = bool(
                    brief_cfg and getattr(brief_cfg, "visual_guardrail_mode", "off") == "objects_only"
                )
                m_type = "image" if ext in IMAGE_EXTS else "video"
                guard_res = evaluate_asset_local_guardrails(
                    media_path,
                    m_type,
                    check_person=check_person,
                    check_ocr=True,
                )
                if not guard_res.get("passed", True):
                    g_reason = str(guard_res.get("reason") or "local_guardrail_rejected")
                    quarantined_details[media_path.name] = g_reason
                    quarantine_asset(media_path, g_reason)
                    continue
            dh_info = _compute_media_dhash_and_area(media_path)
            if dh_info is not None:
                dh, area = dh_info
                dup_idx = None
                for i, (kept_p, kept_h, kept_area) in enumerate(accepted_hashes):
                    if hamming_distance64(dh, kept_h) <= 6:
                        dup_idx = i
                        break
                if dup_idx is not None:
                    kept_p, kept_h, kept_area = accepted_hashes[dup_idx]
                    if area > kept_area:
                        # New asset is higher resolution; quarantine the older lower-res duplicate
                        dup_msg = f"duplicate_visual (replaced by higher-res {media_path.name})"
                        passed_details.pop(kept_p.name, None)
                        quarantined_details[kept_p.name] = dup_msg
                        quarantine_asset(kept_p, dup_msg)
                        accepted_hashes[dup_idx] = (media_path, dh, area)
                    else:
                        dup_msg = f"duplicate_visual (similar to {kept_p.name}, hamming={hamming_distance64(dh, kept_h)})"
                        quarantined_details[media_path.name] = dup_msg
                        quarantine_asset(media_path, dup_msg)
                        continue
                else:
                    accepted_hashes.append((media_path, dh, area))
            v_ok, v_reason = _vision_positive_subject_gate(media_path, brief_cfg)
            if not v_ok:
                quarantined_details[media_path.name] = v_reason
                quarantine_asset(media_path, v_reason)
                continue
            passed_details[media_path.name] = msg
        else:
            quarantined_details[media_path.name] = msg
            quarantine_asset(media_path, msg)

    summary = {
        "total_checked_this_run": len(unchecked),
        "total_passed": len(passed_details),
        "total_quarantined_this_run": len(quarantined_details),
        "passed_details": passed_details,
        "quarantined_details": quarantined_details,
    }
    report_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    approved_payload = {
        "episode_id": episode_dir.name,
        "total": len(passed_details),
        "assets": sorted(passed_details.keys()),
    }
    approved_path.write_text(json.dumps(approved_payload, indent=2), encoding="utf-8")

    # Update fetch_diagnostics.json with 01b rejection & approval telemetry
    diag_path = episode_dir / "work" / "fetch_diagnostics.json"
    diag: dict[str, Any] = {"episode_id": episode_dir.name, "sources": {}}
    if diag_path.exists():
        try:
            diag = json.loads(diag_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    sources_map: dict[str, dict[str, Any]] = diag.setdefault("sources", {})

    def _src_of(fn: str) -> str:
        low = fn.lower()
        if low.startswith("wikivid_"):
            return "wikimedia_video"
        if low.startswith("wikimedia_"):
            return "wikimedia"
        if low.startswith("pexels_"):
            return "pexels"
        if low.startswith("pixabay_"):
            return "pixabay"
        if low.startswith("openverse_"):
            return "openverse"
        return "other"

    for skey in sources_map:
        sources_map[skey].setdefault("rejected_metadata", 0)
        sources_map[skey]["rejected_yolo"] = 0
        sources_map[skey]["rejected_ocr"] = 0
        sources_map[skey]["rejected_vision"] = 0
        sources_map[skey]["approved"] = 0

    for fn in passed_details:
        s = _src_of(fn)
        bucket = sources_map.setdefault(
            s,
            {"raw_fetched": 0, "http_errors": [], "rejected_metadata": 0, "rejected_yolo": 0, "rejected_ocr": 0, "rejected_vision": 0, "approved": 0},
        )
        bucket["approved"] = int(bucket.get("approved", 0)) + 1

    for fn, reason in quarantined_details.items():
        s = _src_of(fn)
        bucket = sources_map.setdefault(
            s,
            {"raw_fetched": 0, "http_errors": [], "rejected_metadata": 0, "rejected_yolo": 0, "rejected_ocr": 0, "rejected_vision": 0, "approved": 0},
        )
        rlow = str(reason).lower()
        if "yolo" in rlow or "person" in rlow:
            bucket["rejected_yolo"] = int(bucket.get("rejected_yolo", 0)) + 1
        elif "ocr" in rlow:
            bucket["rejected_ocr"] = int(bucket.get("rejected_ocr", 0)) + 1
        elif "vision" in rlow:
            bucket["rejected_vision"] = int(bucket.get("rejected_vision", 0)) + 1
        else:
            bucket["rejected_metadata"] = int(bucket.get("rejected_metadata", 0)) + 1

    diag_path.write_text(json.dumps(diag, indent=2), encoding="utf-8")
    logger.info(
        "Filter complete: %d passed, %d quarantined (this run: %d checked).",
        len(passed_details),
        len(quarantined_details),
        len(unchecked),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Filter and normalize assets in vault/media/.")
    parser.add_argument("--episode", required=True, type=Path, help="Path to episode directory")
    parser.add_argument("--force", action="store_true", help="Re-check all assets in vault/media/")
    args = parser.parse_args()

    run(args.episode.resolve(), force=args.force)


if __name__ == "__main__":
    main()
