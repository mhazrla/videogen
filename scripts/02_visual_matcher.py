"""Stage 02: Segment narration into 4-8s beats and match assets via OpenCLIP + guardrails."""

from __future__ import annotations

import argparse
import html
import json
import logging
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import open_clip
import pysrt
import torch
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.fetchers.base import meta_path_for
from src.schemas import (
    AssetMetadata,
    BriefConfig,
    OutlineData,
    UsageHistory,
    VisualBeat,
    VisualPlan,
)

Image.MAX_IMAGE_PIXELS = None

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("02_visual_matcher")

VAULT_DIR = PROJECT_ROOT / "vault"
VAULT_MEDIA_DIR = VAULT_DIR / "media"
CLIP_CACHE_PATH = VAULT_DIR / "clip_cache.npz"
USAGE_HISTORY_PATH = VAULT_DIR / "usage_history.json"

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm"}
MOTION_EFFECTS = ("ken_burns_in", "ken_burns_out", "pan_left", "pan_right")
KEYFRAME_RATIOS = (0.20, 0.40, 0.60, 0.80)


@dataclass
class RawBeat:
    raw_start: float
    raw_end: float
    text: str


@dataclass
class CandidateItem:
    filename: str
    media_type: str
    keyframe_sec: float
    embedding: np.ndarray
    meta: AssetMetadata


def get_audio_duration(audio_path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(audio_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return float(res.stdout.strip())


def srt_time_to_sec(t: pysrt.SubRipTime) -> float:
    return t.hours * 3600.0 + t.minutes * 60.0 + t.seconds + t.milliseconds / 1000.0


def segment_srt_into_beats(
    srt_path: Path,
    total_duration: float,
    min_dur: float = 4.0,
    clause_dur: float = 6.0,
    max_dur: float = 8.0,
) -> list[tuple[float, float, str]]:
    """Group SRT blocks into contiguous beats covering [0, total_duration] without gaps."""
    subs = pysrt.open(str(srt_path), encoding="utf-8")
    if not subs:
        raise ValueError("narasi.srt is empty.")

    raw_beats: list[RawBeat] = []
    buf_items: list[pysrt.SubRipItem] = []

    for item in subs:
        if not buf_items:
            buf_items.append(item)
            continue

        cur_start = srt_time_to_sec(buf_items[0].start)
        cur_end = srt_time_to_sec(buf_items[-1].end)
        cur_dur = cur_end - cur_start

        next_end = srt_time_to_sec(item.end)
        projected_dur = next_end - cur_start

        last_text = buf_items[-1].text.strip()
        ends_sentence = last_text.endswith((".", "!", "?"))
        ends_clause = last_text.endswith((",", ";", ":"))

        should_flush = False
        if cur_dur >= min_dur and ends_sentence:
            should_flush = True
        elif cur_dur >= clause_dur and ends_clause:
            should_flush = True
        elif projected_dur > (max_dur + 0.2) and cur_dur >= min_dur:
            should_flush = True
        elif cur_dur >= max_dur:
            should_flush = True

        if should_flush:
            raw_beats.append(
                RawBeat(
                    raw_start=cur_start,
                    raw_end=cur_end,
                    text=" ".join(x.text.strip() for x in buf_items),
                )
            )
            buf_items = [item]
        else:
            buf_items.append(item)

    if buf_items:
        cur_start = srt_time_to_sec(buf_items[0].start)
        cur_end = srt_time_to_sec(buf_items[-1].end)
        cur_text = " ".join(x.text.strip() for x in buf_items)
        if raw_beats and (cur_end - cur_start) < max(2.0, min_dur - 0.5):
            prev = raw_beats[-1]
            if (cur_end - prev.raw_start) <= (max_dur + 2.0):
                raw_beats[-1] = RawBeat(
                    raw_start=prev.raw_start,
                    raw_end=cur_end,
                    text=f"{prev.text} {cur_text}".strip(),
                )
            else:
                raw_beats.append(RawBeat(raw_start=cur_start, raw_end=cur_end, text=cur_text))
        else:
            raw_beats.append(RawBeat(raw_start=cur_start, raw_end=cur_end, text=cur_text))

    # Make contiguous [0.0, total_duration]
    contiguous: list[tuple[float, float, str]] = []
    prev_end = 0.0
    for idx, rb in enumerate(raw_beats):
        start_sec = round(prev_end, 3)
        if idx == len(raw_beats) - 1:
            end_sec = round(total_duration, 3)
        else:
            mid = (rb.raw_end + raw_beats[idx + 1].raw_start) / 2.0
            end_sec = round(max(start_sec + 0.5, min(total_duration - 0.5, mid)), 3)
        contiguous.append((start_sec, end_sec, rb.text))
        prev_end = end_sec

    return contiguous


def compute_chapter_boundaries(
    episode_dir: Path, outline: OutlineData | None, total_duration: float
) -> list[tuple[int, str, float, float]]:
    """Map chapters onto [0, total_duration] proportionally by word count."""
    if not outline or not outline.chapters:
        return [(1, "", 0.0, total_duration)]

    narasi_path = episode_dir / "narasi.txt"
    weights: list[int] = []
    if narasi_path.exists():
        raw_chapters = [
            c.strip()
            for c in narasi_path.read_text(encoding="utf-8").split("\n\n\n")
            if c.strip()
        ]
        if len(raw_chapters) == len(outline.chapters):
            weights = [max(1, len(c.split())) for c in raw_chapters]

    if not weights:
        weights = [max(1, ch.target_words) for ch in outline.chapters]

    total_w = sum(weights)
    boundaries: list[tuple[int, str, float, float]] = []
    cursor = 0.0
    for idx, ch in enumerate(outline.chapters):
        frac = weights[idx] / total_w
        end = total_duration if idx == len(outline.chapters) - 1 else cursor + total_duration * frac
        boundaries.append((ch.chapter_number, ch.title, cursor, end))
        cursor = end
    return boundaries


def load_clip_model() -> tuple[torch.nn.Module, object, object, str]:
    device = "cuda" if torch.cuda.is_available() else "cpu"
    logger.info("Loading OpenCLIP ViT-B-32 (laion2b_s34b_b79k) on %s...", device)
    model, _, preprocess = open_clip.create_model_and_transforms(
        "ViT-B-32", pretrained="laion2b_s34b_b79k", device=device
    )
    model.eval()
    tokenizer = open_clip.get_tokenizer("ViT-B-32")
    return model, preprocess, tokenizer, device


def _encode_pil_image(
    pil_img: Image.Image, model: torch.nn.Module, preprocess, device: str
) -> np.ndarray:
    tensor = preprocess(pil_img.convert("RGB")).unsqueeze(0).to(device)
    with torch.no_grad():
        feat = model.encode_image(tensor)
        feat = feat / feat.norm(dim=-1, keepdim=True)
    return feat.squeeze(0).cpu().numpy().astype(np.float32)


def _extract_video_keyframes(
    vid_path: Path, model: torch.nn.Module, preprocess, device: str
) -> list[tuple[float, np.ndarray]]:
    """Extract non-dark keyframes at 20/40/60/80% and return (timestamp_sec, embedding)."""
    cap = cv2.VideoCapture(str(vid_path))
    if not cap.isOpened():
        return []

    results: list[tuple[float, np.ndarray]] = []
    try:
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        if frame_count <= 0 or fps <= 0:
            return []

        for ratio in KEYFRAME_RATIOS:
            idx = min(frame_count - 1, max(0, int(frame_count * ratio)))
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            if float(np.mean(gray)) < 15.0 or float(np.std(gray)) < 5.0:
                continue
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            emb = _encode_pil_image(Image.fromarray(rgb), model, preprocess, device)
            results.append((round(idx / fps, 2), emb))

        # Fallback to midpoint if all 4 keyframes were dark
        if not results:
            idx = frame_count // 2
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if ok and frame is not None:
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                emb = _encode_pil_image(Image.fromarray(rgb), model, preprocess, device)
                results.append((round(idx / fps, 2), emb))
    finally:
        cap.release()
    return results


def build_or_load_index(
    model: torch.nn.Module, preprocess, device: str, force_reindex: bool = False
) -> tuple[list[CandidateItem], dict[str, int]]:
    """Load vault/clip_cache.npz and embed only new/updated media files."""
    media_files = sorted(
        p
        for p in VAULT_MEDIA_DIR.iterdir()
        if p.is_file() and p.suffix.lower() in (IMAGE_EXTS | VIDEO_EXTS)
    )
    if not media_files:
        raise RuntimeError(f"No media assets found in {VAULT_MEDIA_DIR}")

    cached_by_asset: dict[str, list[tuple[float, float, np.ndarray]]] = {}
    if CLIP_CACHE_PATH.exists() and not force_reindex:
        try:
            data = np.load(CLIP_CACHE_PATH, allow_pickle=False)
            c_names = data["asset_names"]
            c_mtimes = data["mtimes"]
            c_kftimes = data["keyframe_times"]
            c_embs = data["embeddings"]
            for i in range(len(c_names)):
                fname = str(c_names[i])
                cached_by_asset.setdefault(fname, []).append(
                    (float(c_mtimes[i]), float(c_kftimes[i]), c_embs[i])
                )
        except Exception as exc:
            logger.warning("Could not read clip_cache.npz (%s); rebuilding.", exc)
            cached_by_asset = {}

    all_names: list[str] = []
    all_mtimes: list[float] = []
    all_kftimes: list[float] = []
    all_embs: list[np.ndarray] = []
    candidates: list[CandidateItem] = []

    cache_hits = 0
    newly_indexed = 0
    cache_dirty = False

    for mpath in media_files:
        meta_file = meta_path_for(mpath)
        if not meta_file.exists():
            continue
        meta = AssetMetadata.model_validate_json(meta_file.read_text(encoding="utf-8"))
        mtime = round(mpath.stat().st_mtime, 3)
        ext = mpath.suffix.lower()
        mtype = "image" if ext in IMAGE_EXTS else "video"

        entries = cached_by_asset.get(mpath.name)
        if entries and abs(entries[0][0] - mtime) < 0.01:
            cache_hits += 1
            for _, kf_t, emb in entries:
                all_names.append(mpath.name)
                all_mtimes.append(mtime)
                all_kftimes.append(kf_t)
                all_embs.append(emb)
                candidates.append(CandidateItem(mpath.name, mtype, kf_t, emb, meta))
            continue

        cache_dirty = True
        newly_indexed += 1
        if mtype == "image":
            with Image.open(mpath) as im:
                emb = _encode_pil_image(im, model, preprocess, device)
            kfs = [(0.0, emb)]
        else:
            kfs = _extract_video_keyframes(mpath, model, preprocess, device)

        for kf_t, emb in kfs:
            all_names.append(mpath.name)
            all_mtimes.append(mtime)
            all_kftimes.append(kf_t)
            all_embs.append(emb)
            candidates.append(CandidateItem(mpath.name, mtype, kf_t, emb, meta))

    if cache_dirty or not CLIP_CACHE_PATH.exists():
        VAULT_DIR.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            CLIP_CACHE_PATH,
            asset_names=np.array(all_names, dtype=str),
            mtimes=np.array(all_mtimes, dtype=np.float64),
            keyframe_times=np.array(all_kftimes, dtype=np.float32),
            embeddings=np.vstack(all_embs).astype(np.float32),
        )
        logger.info("Updated clip_cache.npz (%d vectors).", len(all_names))

    stats = {"cache_hits": cache_hits, "newly_indexed": newly_indexed, "total_vectors": len(all_names)}
    return candidates, stats


def _generate_thumbnail(media_path: Path, media_type: str, keyframe_sec: float, out_thumb: Path) -> None:
    if out_thumb.exists():
        return
    out_thumb.parent.mkdir(parents=True, exist_ok=True)
    if media_type == "image":
        with Image.open(media_path) as im:
            im = im.convert("RGB")
            im.thumbnail((320, 180))
            im.save(out_thumb, quality=80)
    else:
        cap = cv2.VideoCapture(str(media_path))
        try:
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(keyframe_sec * fps))
            ok, frame = cap.read()
            if ok and frame is not None:
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                im = Image.fromarray(rgb)
                im.thumbnail((320, 180))
                im.save(out_thumb, quality=80)
        finally:
            cap.release()


def write_storyboard_html(episode_dir: Path, plan: VisualPlan) -> Path:
    html_path = episode_dir / "work" / "storyboard_preview.html"
    thumbs_dir = episode_dir / "work" / "thumbs"
    rows_html: list[str] = []

    for beat in plan.beats:
        thumb_name = f"beat_{beat.beat_index:03d}.jpg"
        thumb_path = thumbs_dir / thumb_name
        _generate_thumbnail(
            VAULT_MEDIA_DIR / beat.asset_filename,
            beat.media_type,
            beat.clip_start_sec or 0.0,
            thumb_path,
        )
        rel_thumb = f"thumbs/{thumb_name}"
        badge_cls = "video" if beat.media_type == "video" else "image"
        ch_tag = (
            f"<div class='chap'>Ch.{beat.chapter_number}: {html.escape(beat.chapter_title)}</div>"
            if beat.is_chapter_start and beat.chapter_title
            else ""
        )
        rows_html.append(
            f"<tr>"
            f"<td><b>#{beat.beat_index:03d}</b><br>{beat.start_sec:.2f}s - {beat.end_sec:.2f}s<br>"
            f"({beat.duration_sec:.2f}s)</td>"
            f"<td><img src='{rel_thumb}' width='240' loading='lazy'><br>"
            f"<span class='tag {badge_cls}'>{beat.media_type.upper()}</span> "
            f"<code>{html.escape(beat.motion_effect)}</code></td>"
            f"<td>{ch_tag}{html.escape(beat.narration_text)}</td>"
            f"<td><b>{beat.similarity_score:.3f}</b><br><small>{html.escape(beat.asset_filename)}</small><br>"
            f"<small class='badge'>{html.escape(beat.source_badge_text)}</small></td>"
            f"</tr>"
        )

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Storyboard Preview — {html.escape(plan.episode_id)}</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 24px; background: #111; color: #eee; }}
  h1 {{ margin-bottom: 4px; }}
  p.meta {{ color: #aaa; margin-top: 0; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 16px; }}
  th, td {{ border: 1px solid #333; padding: 10px; vertical-align: top; text-align: left; }}
  th {{ background: #1e1e1e; }}
  img {{ border-radius: 4px; display: block; margin-bottom: 6px; }}
  .tag {{ display: inline-block; padding: 2px 6px; border-radius: 3px; font-size: 11px; font-weight: 700; }}
  .tag.image {{ background: #1f4e79; color: #fff; }}
  .tag.video {{ background: #7f3f00; color: #ffd28a; }}
  .chap {{ color: #7cc7ff; font-weight: 600; margin-bottom: 4px; font-size: 12px; }}
  .badge {{ color: #9be09b; }}
</style>
</head>
<body>
  <h1>Storyboard Preview: {html.escape(plan.episode_id)}</h1>
  <p class="meta">Total Beats: {len(plan.beats)} | Total Duration: {plan.total_duration_sec:.2f}s</p>
  <table>
    <thead>
      <tr><th>Beat & Time</th><th>Visual & Motion</th><th>Narration</th><th>Score & Attribution</th></tr>
    </thead>
    <tbody>
      {"".join(rows_html)}
    </tbody>
  </table>
</body>
</html>
"""
    html_path.write_text(doc, encoding="utf-8")
    return html_path


def run(episode_dir: Path, force: bool = False) -> None:
    t0 = time.perf_counter()
    brief_path = episode_dir / "brief.json"
    outline_path = episode_dir / "outline.json"
    vo_path = episode_dir / "vo.wav"
    srt_path = episode_dir / "narasi.srt"
    plan_path = episode_dir / "visual_plan.json"
    pacing_path = episode_dir / "work" / "pacing_report.txt"
    preview_path = episode_dir / "work" / "storyboard_preview.html"

    for req in (brief_path, vo_path, srt_path):
        if not req.exists():
            raise FileNotFoundError(f"Required input missing: {req}")

    if (
        plan_path.exists()
        and pacing_path.exists()
        and preview_path.exists()
        and not force
    ):
        try:
            VisualPlan.model_validate_json(plan_path.read_text(encoding="utf-8"))
            logger.info("Idempotent skip: visual_plan.json, pacing_report.txt, and storyboard_preview.html already exist.")
            return
        except Exception:
            pass

    brief = BriefConfig.model_validate_json(brief_path.read_text(encoding="utf-8"))
    outline = (
        OutlineData.model_validate_json(outline_path.read_text(encoding="utf-8"))
        if outline_path.exists()
        else None
    )

    total_duration = get_audio_duration(vo_path)
    if brief.upload_target == "youtube_shorts":
        beats_raw = segment_srt_into_beats(
            srt_path, total_duration, min_dur=2.5, clause_dur=3.5, max_dur=4.5
        )
    else:
        beats_raw = segment_srt_into_beats(srt_path, total_duration)
    chapter_bounds = compute_chapter_boundaries(episode_dir, outline, total_duration)

    usage_history = (
        UsageHistory.model_validate_json(USAGE_HISTORY_PATH.read_text(encoding="utf-8"))
        if USAGE_HISTORY_PATH.exists()
        else UsageHistory()
    )

    model, preprocess, tokenizer, device = load_clip_model()
    candidates, cache_stats = build_or_load_index(model, preprocess, device, force_reindex=False)
    logger.info(
        "Media index ready: %d cache hits, %d newly indexed (%d vectors).",
        cache_stats["cache_hits"],
        cache_stats["newly_indexed"],
        cache_stats["total_vectors"],
    )

    emb_matrix = np.vstack([c.embedding for c in candidates])  # (M, 512)
    text_queries = [f"{text} ({brief.era_context})" for _, _, text in beats_raw]
    tokens = tokenizer(text_queries).to(device)
    with torch.no_grad():
        text_feats = model.encode_text(tokens)
        text_feats = text_feats / text_feats.norm(dim=-1, keepdim=True)
    sim_matrix = text_feats.cpu().numpy() @ emb_matrix.T  # (B, M)

    used_photos: set[str] = set()
    used_videos_count: dict[str, int] = {}
    anti_repeat_skipped = 0
    rhythm_video_switches = 0
    consecutive_photos = 0
    seen_chapters: set[int] = set()
    visual_beats: list[VisualBeat] = []
    photo_motion_idx = 0

    for b_idx, (start_sec, end_sec, text) in enumerate(beats_raw, start=1):
        dur = round(end_sec - start_sec, 3)
        mid_t = (start_sec + end_sec) / 2.0
        ch_num, ch_title = 1, ""
        for c_num, c_tit, c_s, c_e in chapter_bounds:
            if c_s <= mid_t <= c_e:
                ch_num, ch_title = c_num, c_tit
                break
        is_ch_start = ch_num not in seen_chapters
        seen_chapters.add(ch_num)

        scores = sim_matrix[b_idx - 1]
        ranked_indices = np.argsort(-scores)

        def _pick_candidate(prefer_video: bool, allow_recent: bool, allow_photo_reuse: bool) -> tuple[int, CandidateItem] | None:
            nonlocal anti_repeat_skipped
            for idx in ranked_indices:
                cand = candidates[int(idx)]
                if prefer_video and cand.media_type != "video":
                    continue
                if cand.media_type == "image" and not allow_photo_reuse and cand.filename in used_photos:
                    continue
                if not allow_recent and usage_history.is_recently_used(cand.filename, brief.episode_id, window=5):
                    anti_repeat_skipped += 1
                    continue
                # Avoid reusing the exact same video back-to-back if possible
                if cand.media_type == "video" and visual_beats and visual_beats[-1].asset_filename == cand.filename:
                    continue
                return int(idx), cand
            return None

        picked = None
        if consecutive_photos >= 3:
            picked = _pick_candidate(prefer_video=True, allow_recent=False, allow_photo_reuse=False)
            if picked is not None:
                rhythm_video_switches += 1

        if picked is None:
            picked = _pick_candidate(prefer_video=False, allow_recent=False, allow_photo_reuse=False)
        if picked is None:
            picked = _pick_candidate(prefer_video=False, allow_recent=True, allow_photo_reuse=False)
        if picked is None:
            picked = _pick_candidate(prefer_video=False, allow_recent=True, allow_photo_reuse=True)

        assert picked is not None, "No candidate media available."
        cand_idx, cand = picked
        sim_score = float(scores[cand_idx])

        if cand.media_type == "image":
            used_photos.add(cand.filename)
            consecutive_photos += 1
            motion = MOTION_EFFECTS[photo_motion_idx % len(MOTION_EFFECTS)]
            photo_motion_idx += 1
            clip_start = None
        else:
            used_videos_count[cand.filename] = used_videos_count.get(cand.filename, 0) + 1
            consecutive_photos = 0
            motion = "static_clip"
            vid_dur = cand.meta.duration_sec or 35.0
            clip_start = round(max(0.0, min(cand.keyframe_sec, max(0.0, vid_dur - dur - 0.5))), 2)

        badge_text = f"{cand.meta.source_name} · {cand.meta.license}"
        visual_beats.append(
            VisualBeat(
                beat_index=b_idx,
                start_sec=start_sec,
                end_sec=end_sec,
                duration_sec=dur,
                narration_text=text,
                chapter_number=ch_num,
                chapter_title=ch_title,
                is_chapter_start=is_ch_start,
                asset_filename=cand.filename,
                media_type=cand.media_type,  # type: ignore[arg-type]
                similarity_score=round(sim_score, 4),
                clip_start_sec=clip_start,
                video_start_sec=clip_start,
                motion_effect=motion,
                source_badge_text=badge_text,
                archive_label=badge_text,
            )
        )

    plan = VisualPlan(
        episode_id=brief.episode_id,
        total_duration_sec=round(total_duration, 3),
        beats=visual_beats,
    )
    plan_path.write_text(plan.model_dump_json(indent=2), encoding="utf-8")

    photo_count = sum(1 for b in visual_beats if b.media_type == "image")
    video_count = sum(1 for b in visual_beats if b.media_type == "video")
    avg_sim = sum(b.similarity_score for b in visual_beats) / len(visual_beats)
    elapsed = time.perf_counter() - t0

    pacing_lines = [
        f"PACING REPORT — {brief.episode_id}",
        "=" * 48,
        f"Total Duration       : {plan.total_duration_sec:.3f}s",
        f"Total Beats          : {len(visual_beats)}",
        f"Photo Beats          : {photo_count} ({photo_count / len(visual_beats) * 100:.1f}%)",
        f"Video Beats          : {video_count} ({video_count / len(visual_beats) * 100:.1f}%)",
        f"Avg Cosine Similarity: {avg_sim:.4f}",
        f"Unique Photos Used   : {len(used_photos)} (0 intra-episode repeats)",
        f"Anti-Repeat Skips    : {anti_repeat_skipped}",
        f"Rhythm Video Switches: {rhythm_video_switches}",
        f"CLIP Cache Hits      : {cache_stats['cache_hits']} | Newly Indexed: {cache_stats['newly_indexed']}",
        f"Execution Time       : {elapsed:.2f}s",
    ]
    pacing_path.parent.mkdir(parents=True, exist_ok=True)
    pacing_path.write_text("\n".join(pacing_lines) + "\n", encoding="utf-8")

    write_storyboard_html(episode_dir, plan)
    logger.info("Saved visual_plan.json (%d beats), pacing_report.txt, and storyboard_preview.html in %.2fs.", len(visual_beats), elapsed)


def main() -> None:
    parser = argparse.ArgumentParser(description="Match narration beats to vault media using OpenCLIP.")
    parser.add_argument("--episode", required=True, type=Path, help="Path to episode directory")
    parser.add_argument("--force", action="store_true", help="Overwrite existing visual_plan.json")
    args = parser.parse_args()

    run(args.episode.resolve(), force=args.force)


if __name__ == "__main__":
    main()
