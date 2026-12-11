"""Stage 01b: Filter corrupt/low-res/blank assets and downscale oversized images."""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.fetchers.base import meta_path_for
from src.schemas import AssetMetadata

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


def process_video(vid_path: Path) -> tuple[bool, str]:
    """Validate video readability, resolution, and dark/static frames via OpenCV."""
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
            if is_dark_or_flat or is_static:
                bad_frames += 1
            prev_gray = gray

        bad_ratio = bad_frames / len(sample_frames)
        if bad_ratio > 0.75:
            return False, f"{bad_ratio * 100:.0f}% frames dark/static (>75%)"

        duration_sec = frame_count / fps
        _update_meta_dimensions(vid_path, w, h, duration_sec=duration_sec)
        return True, f"ok ({w}x{h}, {duration_sec:.1f}s)"
    finally:
        cap.release()


def run(episode_dir: Path, force: bool = False) -> None:
    report_path = episode_dir / "work" / "filter_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    VAULT_MEDIA_DIR.mkdir(parents=True, exist_ok=True)

    media_files = sorted(
        p
        for p in VAULT_MEDIA_DIR.iterdir()
        if p.is_file() and p.suffix.lower() in (IMAGE_EXTS | VIDEO_EXTS)
    )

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

    for media_path in unchecked:
        ext = media_path.suffix.lower()
        if ext in IMAGE_EXTS:
            ok, msg = process_image(media_path)
        else:
            ok, msg = process_video(media_path)

        if ok:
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
