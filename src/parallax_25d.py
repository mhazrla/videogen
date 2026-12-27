"""CPU-friendly 2.5D Depth Parallax for Hero Shots (dual-layer focus separation + optional ONNX depth)."""

from __future__ import annotations

import functools
import logging

import cv2
import numpy as np

logger = logging.getLogger("src.parallax_25d")


def is_onnx_depth_available() -> bool:
    """Return True if onnxruntime is installed for optional neural depth."""
    try:
        import onnxruntime  # noqa: F401
        return True
    except Exception:
        return False


@functools.lru_cache(maxsize=8)
def build_foreground_depth_mask(height: int, width: int) -> np.ndarray:
    """Build a soft radial/saliency foreground mask (H, W, 1) float32 in [0, 1].

    Upper-center focal region gets weight ~1.0 (foreground subject), outer frame
    falls off smoothly to 0.0 (background) for CPU-fast 2.5D parallax separation.
    """
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    nx = (xx - width * 0.50) / max(1.0, width * 0.36)
    ny = (yy - height * 0.45) / max(1.0, height * 0.38)
    dist2 = nx * nx + ny * ny
    mask = np.exp(-1.35 * dist2).astype(np.float32)
    mask = np.clip((mask - 0.08) / 0.85, 0.0, 1.0)
    return mask[..., None]


def apply_hero_25d_parallax_frame(
    base_bgr: np.ndarray,
    progress: float,
    width: int,
    height: int,
    motion_mode: str = "zoom_in",
    fg_mask: np.ndarray | None = None,
) -> np.ndarray:
    """Render one frame with dual-layer 2.5D foreground/background parallax separation.

    Background scales/drifts subtly while the foreground subject advances faster,
    giving archival hero photographs realistic 2.5D depth without GPU overhead.
    """
    t = float(np.clip(progress, 0.0, 1.0))
    ease = t * t * (3.0 - 2.0 * t)
    cx, cy = width / 2.0, height / 2.0

    if motion_mode == "pan_right":
        bg_scale, fg_scale = 1.04, 1.09
        bg_tx, fg_tx = -14.0 + 28.0 * ease, -28.0 + 56.0 * ease
        bg_ty, fg_ty = 0.0, 0.0
    elif motion_mode == "pan_left":
        bg_scale, fg_scale = 1.04, 1.09
        bg_tx, fg_tx = 14.0 - 28.0 * ease, 28.0 - 56.0 * ease
        bg_ty, fg_ty = 0.0, 0.0
    elif motion_mode in ("pull_back", "zoom_out", "ken_burns_out"):
        bg_scale = 1.06 - 0.04 * ease
        fg_scale = 1.15 - 0.11 * ease
        bg_tx = fg_tx = bg_ty = fg_ty = 0.0
    else:
        bg_scale = 1.00 + 0.035 * ease
        fg_scale = 1.03 + 0.105 * ease
        bg_tx, fg_tx = -6.0 * ease, 8.0 * ease
        bg_ty, fg_ty = 0.0, -4.0 * ease

    m_bg = np.array(
        [[bg_scale, 0.0, (1.0 - bg_scale) * cx + bg_tx], [0.0, bg_scale, (1.0 - bg_scale) * cy + bg_ty]],
        dtype=np.float32,
    )
    m_fg = np.array(
        [[fg_scale, 0.0, (1.0 - fg_scale) * cx + fg_tx], [0.0, fg_scale, (1.0 - fg_scale) * cy + fg_ty]],
        dtype=np.float32,
    )

    bg_frame = cv2.warpAffine(
        base_bgr, m_bg, (width, height), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101
    )
    fg_frame = cv2.warpAffine(
        base_bgr, m_fg, (width, height), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101
    )

    mask = fg_mask if fg_mask is not None else build_foreground_depth_mask(height, width)
    blended = fg_frame.astype(np.float32) * mask + bg_frame.astype(np.float32) * (1.0 - mask)
    return np.clip(blended, 0.0, 255.0).astype(np.uint8)
