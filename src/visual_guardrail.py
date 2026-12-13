"""Halal & Modest Visual Guardrail using metadata word-boundary filtering and OpenCLIP contrastive scoring."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from src.schemas import AssetMetadata

HALAL_MODEST_BLOCKLIST: tuple[str, ...] = (
    "woman", "women", "girl", "lady", "female", "actress", "model",
    "bikini", "swimsuit", "pin-up", "waitress", "stewardess", "fashion",
    "beauty pageant", "dancer", "dance", "ballet", "nightclub", "bar", "pub",
    "beer", "wine", "whiskey", "liquor", "alcohol", "casino", "gambling",
    "orchestra", "jazz", "band", "concert", "guitar", "piano", "violin",
)

OBJECTS_ONLY_EXTRA_BLOCKLIST: tuple[str, ...] = (
    "portrait", "crowd", "selfie", "people", "person",
)

HALAL_MODEST_NEG_PROMPTS: list[str] = [
    "a photo of a woman",
    "a female portrait or face",
    "woman in revealing clothing or swimwear",
    "people dancing or partying",
    "alcohol bottles, bar, or nightclub",
    "musical instruments, band, or orchestra",
]

OBJECTS_ONLY_NEG_PROMPTS: list[str] = [
    *HALAL_MODEST_NEG_PROMPTS,
    "close-up human portrait",
    "crowd of people",
]

SAFE_ANCHOR_PROMPTS: list[str] = [
    "architecture, engineering, machinery, landscape, historical map, document, vehicle, space hardware",
    "scientific instrument, vintage blueprint, rocket launchpad, industrial factory",
    "mountain, ocean, desert, monument, bridge, satellite, spacecraft",
]


@dataclass
class GuardrailDecision:
    is_blocked: bool
    reason: str
    matched_rule: str
    score: float
    blocked_keyframe_indices: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "is_blocked": self.is_blocked,
            "reason": self.reason,
            "matched_rule": self.matched_rule,
            "score": round(self.score, 4),
            "blocked_keyframe_indices": self.blocked_keyframe_indices,
        }


def get_negative_prompts_for_mode(
    mode: str, custom_prompts: list[str] | None = None
) -> list[str]:
    if mode == "halal_modest":
        return list(HALAL_MODEST_NEG_PROMPTS)
    if mode == "objects_only":
        return list(OBJECTS_ONLY_NEG_PROMPTS)
    if mode == "custom":
        return [p.strip() for p in (custom_prompts or []) if p and p.strip()]
    return []


def check_metadata_blocklist(
    meta: AssetMetadata,
    mode: str,
    custom_prompts: list[str] | None = None,
) -> tuple[bool, str]:
    """Check title & keywords using strict word-boundary regex (avoids false positives like 'manuscript'/'harbor')."""
    if mode == "off":
        return False, ""

    terms: list[str] = []
    if mode in ("halal_modest", "objects_only"):
        terms.extend(HALAL_MODEST_BLOCKLIST)
    if mode == "objects_only":
        terms.extend(OBJECTS_ONLY_EXTRA_BLOCKLIST)
    if mode == "custom" and custom_prompts:
        terms.extend(p.strip() for p in custom_prompts if p and len(p.strip()) <= 30)

    haystack = f"{meta.title} {' '.join(meta.keywords)}".lower()
    for kw in terms:
        pattern = r"\b" + re.escape(kw.lower()) + r"\b"
        if re.search(pattern, haystack):
            return True, kw
    return False, ""


def _softmax_2(a: float, b: float, logit_scale: float = 22.0) -> float:
    x = np.array([a * logit_scale, b * logit_scale], dtype=np.float64)
    x = x - np.max(x)
    ex = np.exp(x)
    return float(ex[0] / np.sum(ex))


def evaluate_embedding_vector(
    emb: np.ndarray,
    neg_embs: np.ndarray,
    neg_prompts: list[str],
    safe_embs: np.ndarray,
    sensitivity: str = "standard",
) -> tuple[bool, str, float]:
    """Evaluate a single L2-normalized CLIP vector against negative prompts vs safe anchors."""
    if len(neg_prompts) == 0 or neg_embs.shape[0] == 0:
        return False, "", 0.0

    neg_sims = neg_embs @ emb
    best_neg_idx = int(np.argmax(neg_sims))
    max_neg_sim = float(neg_sims[best_neg_idx])

    max_safe_sim = float(np.max(safe_embs @ emb)) if safe_embs.shape[0] > 0 else 0.20
    neg_prob = _softmax_2(max_neg_sim, max_safe_sim)

    if sensitivity == "strict":
        violated = (neg_prob >= 0.50 and max_neg_sim >= 0.20) or (max_neg_sim >= 0.26)
    else:
        violated = (neg_prob >= 0.62 and max_neg_sim >= 0.23) or (max_neg_sim >= 0.29)

    matched_prompt = neg_prompts[best_neg_idx] if violated else ""
    return violated, matched_prompt, max_neg_sim


def evaluate_asset(
    meta: AssetMetadata,
    asset_embeddings: list[np.ndarray],
    neg_embs: np.ndarray,
    neg_prompts: list[str],
    safe_embs: np.ndarray,
    mode: str = "off",
    sensitivity: str = "standard",
    custom_prompts: list[str] | None = None,
) -> GuardrailDecision:
    """Evaluate an asset (1 vector for photo, N keyframe vectors for video)."""
    if mode == "off":
        return GuardrailDecision(False, "Guardrail disabled", "none", 0.0)

    meta_hit, kw = check_metadata_blocklist(meta, mode, custom_prompts)
    if meta_hit:
        return GuardrailDecision(
            is_blocked=True,
            reason=f"Metadata blocklist matched '{kw}' in title/keywords",
            matched_rule=f"metadata:{kw}",
            score=1.0,
        )

    if not asset_embeddings or len(neg_prompts) == 0:
        return GuardrailDecision(False, "Passed", "none", 0.0)

    violated_indices: list[int] = []
    worst_prompt = ""
    worst_score = -1.0

    for idx, emb in enumerate(asset_embeddings):
        violated, prompt_hit, sim = evaluate_embedding_vector(
            emb, neg_embs, neg_prompts, safe_embs, sensitivity=sensitivity
        )
        if sim > worst_score:
            worst_score = sim
        if violated:
            violated_indices.append(idx)
            if not worst_prompt:
                worst_prompt = prompt_hit

    if meta.media_type == "image":
        if violated_indices:
            return GuardrailDecision(
                is_blocked=True,
                reason=f"OpenCLIP matched '{worst_prompt}' (sim={worst_score:.3f})",
                matched_rule=f"clip:{worst_prompt}",
                score=worst_score,
            )
        return GuardrailDecision(False, "Passed", "none", max(0.0, worst_score))

    # Video: reject whole video if >50% keyframes violate, else mark bad keyframes to skip
    ratio = len(violated_indices) / max(1, len(asset_embeddings))
    if ratio > 0.50:
        return GuardrailDecision(
            is_blocked=True,
            reason=f"Video {len(violated_indices)}/{len(asset_embeddings)} keyframes matched '{worst_prompt}'",
            matched_rule=f"clip_video:{worst_prompt}",
            score=worst_score,
            blocked_keyframe_indices=violated_indices,
        )
    return GuardrailDecision(
        is_blocked=False,
        reason="Passed" if not violated_indices else f"Skipped {len(violated_indices)} unsafe keyframe(s)",
        matched_rule="none" if not violated_indices else f"partial_keyframes:{len(violated_indices)}",
        score=max(0.0, worst_score),
        blocked_keyframe_indices=violated_indices,
    )
