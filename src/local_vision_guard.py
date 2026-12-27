"""Local CPU-friendly AI Guardrails: YOLOv8n Person Blocker + RapidOCR Anti-Watermark."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageOps

logger = logging.getLogger("src.local_vision_guard")

_YOLO_MODEL: Any = None
_YOLO_INIT_ATTEMPTED = False
_RAPID_OCR: Any = None
_RAPID_OCR_ATTEMPTED = False

_FORBIDDEN_OCR_RE = re.compile(
    r"(presents|prelinger|copyright|www\.|\.org\b|\.com\b|ruta\s+de|shutterstock|getty|photobrahm|alamy|istock|dreamstime|123rf|depositphotos|pond5|\beso\b|\bstock\b)",
    re.IGNORECASE,
)


def _get_yolo_model():
    global _YOLO_MODEL, _YOLO_INIT_ATTEMPTED
    if _YOLO_INIT_ATTEMPTED:
        return _YOLO_MODEL
    _YOLO_INIT_ATTEMPTED = True
    try:
        from ultralytics import YOLO

        _YOLO_MODEL = YOLO("yolov8n.pt")
        logger.info("Local YOLOv8n person blocker initialized (CPU).")
    except Exception as exc:
        logger.warning(
            "ultralytics YOLOv8n unavailable (%s). Using OpenCV HOG/Haar fallback. "
            "Install via: pip install ultralytics",
            exc,
        )
        _YOLO_MODEL = None
    return _YOLO_MODEL


def _get_rapid_ocr():
    global _RAPID_OCR, _RAPID_OCR_ATTEMPTED
    if _RAPID_OCR_ATTEMPTED:
        return _RAPID_OCR
    _RAPID_OCR_ATTEMPTED = True
    try:
        from rapidocr_onnxruntime import RapidOCR

        _RAPID_OCR = RapidOCR()
        logger.info("Local RapidOCR anti-watermark engine initialized (CPU).")
    except Exception as exc:
        logger.warning(
            "rapidocr-onnxruntime unavailable (%s). Using edge-text fallback. "
            "Install via: pip install rapidocr-onnxruntime",
            exc,
        )
        _RAPID_OCR = None
    return _RAPID_OCR


def detect_person_in_frame(
    bgr: np.ndarray,
    conf: float = 0.35,
    min_area_ratio: float = 0.015,
) -> tuple[bool, str]:
    """Detect person (>= 1.5% frame area) using YOLOv8n CPU with OpenCV HOG+Haar fallback."""
    if bgr is None or bgr.size == 0:
        return False, ""
    h, w = bgr.shape[:2]
    frame_area = float(max(1, h * w))

    yolo = _get_yolo_model()
    if yolo is not None:
        try:
            results = yolo.predict(bgr, imgsz=480, conf=conf, classes=[0], device="cpu", verbose=False)
            for res in results:
                boxes = getattr(res, "boxes", None)
                if boxes is None or boxes.xyxy is None:
                    continue
                for xyxy in boxes.xyxy.cpu().numpy():
                    x1, y1, x2, y2 = xyxy[:4]
                    area_ratio = float(max(0.0, (x2 - x1) * (y2 - y1)) / frame_area)
                    if area_ratio >= min_area_ratio:
                        return True, f"yolov8n_person_area_{area_ratio:.3f}"
            return False, ""
        except Exception as exc:
            logger.debug("YOLOv8n inference fallback (%s)", exc)

    # OpenCV HOG + Haar Face fallback
    try:
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        face_xml = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        if face_xml.exists():
            clf = cv2.CascadeClassifier(str(face_xml))
            faces = clf.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=5, minSize=(36, 36))
            for (_, _, fw, fh) in faces:
                if (fw * fh) / frame_area >= 0.008:
                    return True, "opencv_haar_face_detected"

        scale_w = min(1.0, 640.0 / max(1, w))
        small = cv2.resize(bgr, (int(w * scale_w), int(h * scale_w))) if scale_w < 1.0 else bgr
        hog = cv2.HOGDescriptor()
        hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
        rects, weights = hog.detectMultiScale(small, winStride=(8, 8), padding=(8, 8), scale=1.08)
        s_area = float(max(1, small.shape[0] * small.shape[1]))
        for (rx, ry, rw, rh), wt in zip(rects, weights):
            if float(wt) >= 0.65 and ((rw * rh) / s_area) >= min_area_ratio:
                return True, "opencv_hog_person_detected"
    except Exception:
        pass
    return False, ""


def detect_overlay_text_or_watermark(
    bgr: np.ndarray,
    max_margin_width_ratio: float = 0.12,
) -> tuple[bool, list[str]]:
    """Detect forbidden watermarks/title-cards or large margin overlays via RapidOCR."""
    if bgr is None or bgr.size == 0:
        return False, []
    h, w = bgr.shape[:2]
    hits: list[str] = []

    ocr = _get_rapid_ocr()
    if ocr is not None:
        try:
            # Pass 1: raw frame; Pass 2: CLAHE contrast-enhanced frame to catch faint watermarks (e.g. PHOTOBRAHM)
            variants = [bgr]
            try:
                lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
                l_ch, a_ch, b_ch = cv2.split(lab)
                clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
                cl = clahe.apply(l_ch)
                enhanced = cv2.cvtColor(cv2.merge((cl, a_ch, b_ch)), cv2.COLOR_LAB2BGR)
                variants.append(enhanced)
            except Exception:
                pass

            for frame_var in variants:
                res, _ = ocr(frame_var)
                if not res:
                    continue
                for item in res:
                    box, text, score = item[0], str(item[1] or "").strip(), float(item[2] or 0.0)
                    if not text or score < 0.45:
                        continue
                    hits.append(text)
                    if _FORBIDDEN_OCR_RE.search(text):
                        return True, hits
                    xs = [pt[0] for pt in box]
                    ys = [pt[1] for pt in box]
                    box_w_ratio = (max(xs) - min(xs)) / max(1.0, float(w))
                    cy_ratio = ((min(ys) + max(ys)) * 0.5) / max(1.0, float(h))
                    in_margin = cy_ratio <= 0.18 or cy_ratio >= 0.82
                    if in_margin and box_w_ratio > max_margin_width_ratio:
                        return True, hits
            return False, hits
        except Exception as exc:
            logger.debug("RapidOCR inference fallback (%s)", exc)

    # Optional pytesseract fallback if RapidOCR is unavailable
    try:
        import pytesseract

        txt = pytesseract.image_to_string(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)) or ""
        if txt.strip():
            hits.append(txt.strip()[:80])
            if _FORBIDDEN_OCR_RE.search(txt):
                return True, hits
    except Exception:
        pass

    return False, hits


def _sample_frames(media_path: Path, media_type: str) -> list[np.ndarray]:
    frames: list[np.ndarray] = []
    if media_type == "image":
        try:
            with Image.open(media_path) as im:
                rgb = np.array(ImageOps.exif_transpose(im).convert("RGB"))
            frames.append(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
        except Exception:
            pass
        return frames

    cap = cv2.VideoCapture(str(media_path))
    if not cap.isOpened():
        return frames
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if total <= 0:
            ok, fr = cap.read()
            if ok and fr is not None:
                frames.append(fr)
            return frames
        for frac in (0.25, 0.50, 0.75):
            idx = max(0, min(total - 1, int(total * frac)))
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, fr = cap.read()
            if ok and fr is not None:
                frames.append(fr)
    finally:
        cap.release()
    return frames


def evaluate_asset_local_guardrails(
    media_path: Path,
    media_type: str,
    check_person: bool = True,
    check_ocr: bool = True,
) -> dict[str, Any]:
    """Run local CPU YOLOv8n person blocker + RapidOCR watermark filter on an asset."""
    frames = _sample_frames(media_path, media_type)
    if not frames:
        return {
            "passed": True,
            "reason": "",
            "person_detected": False,
            "ocr_rejected": False,
            "ocr_hits": [],
        }

    all_ocr_hits: list[str] = []
    for fr in frames:
        if check_person:
            has_person, p_reason = detect_person_in_frame(fr)
            if has_person:
                return {
                    "passed": False,
                    "reason": p_reason,
                    "person_detected": True,
                    "ocr_rejected": False,
                    "ocr_hits": all_ocr_hits,
                }
        if check_ocr:
            has_bad_ocr, ocr_hits = detect_overlay_text_or_watermark(fr)
            all_ocr_hits.extend(ocr_hits)
            if has_bad_ocr:
                return {
                    "passed": False,
                    "reason": f"local_ocr_rejected: {', '.join(ocr_hits[:3])}",
                    "person_detected": False,
                    "ocr_rejected": True,
                    "ocr_hits": all_ocr_hits,
                }

    return {
        "passed": True,
        "reason": "",
        "person_detected": False,
        "ocr_rejected": False,
        "ocr_hits": all_ocr_hits,
    }
