"""Instant standalone Visual Storyboard HTML preview generator (work/storyboard.html)."""

from __future__ import annotations

import html
import json
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv"}


def _fmt_ts(sec: float) -> str:
    total = max(0, int(round(sec)))
    return f"{total // 60:02d}:{total % 60:02d}"


def _ensure_video_thumb(video_path: Path, thumbs_dir: Path) -> Path | None:
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    out_jpg = thumbs_dir / f"{video_path.stem}.jpg"
    if out_jpg.exists() and out_jpg.stat().st_size > 500:
        return out_jpg
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-ss",
                "1.5",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-vf",
                "scale=320:-1",
                str(out_jpg),
            ],
            capture_output=True,
            timeout=10,
        )
        if out_jpg.exists() and out_jpg.stat().st_size > 200:
            return out_jpg
    except Exception:
        pass
    return None


def _resolve_media_path(episode_dir: Path, filename: str, companion_of: str | None = None) -> Path | None:
    if not filename:
        return None
    for base in [
        episode_dir / "work" / "media",
        (episode_dir.parent / companion_of / "work" / "media") if companion_of else None,
        episode_dir.parent.parent / "vault" / "media",
    ]:
        if base is not None:
            p = base / filename
            if p.exists():
                return p
    return None


def _summarize_props(beat: dict[str, Any]) -> str:
    parts: list[str] = []
    ds = beat.get("diagram_spec") or {}
    if ds:
        tpl = ds.get("template", "")
        data = ds.get("data") or {}
        title = data.get("title") or ""
        parts.append(f"<b>{html.escape(str(tpl))}</b>: {html.escape(str(title))}")
        if tpl == "metric_counter":
            parts.append(f"({data.get('from')} -> {data.get('to')}{html.escape(str(data.get('suffix', '')))})")
        elif tpl == "scale_comparison":
            items = [f"{it.get('label')}: {it.get('value')} {it.get('unit', '')}" for it in (data.get("items") or [])[:3]]
            parts.append(" | ".join(html.escape(x) for x in items))
        elif tpl == "physics_curve":
            parts.append(f"X={html.escape(str(data.get('xLabel', '')))} Y={html.escape(str(data.get('yLabel', '')))}")
    sc = beat.get("stat_callout")
    if isinstance(sc, dict) and sc.get("value"):
        parts.append(f"Stat: <b>{html.escape(str(sc.get('value')))}</b> ({html.escape(str(sc.get('label', '')))})")
    return "<br>".join(parts) if parts else "—"


def generate_storyboard_html(
    episode_dir: Path,
    validation_report: dict[str, Any] | None = None,
) -> Path:
    """Generate standalone episodes/<ep>/work/storyboard.html (<2s) for instant visual audit."""
    ep_dir = Path(episode_dir)
    work_dir = ep_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)

    brief = json.loads((ep_dir / "brief.json").read_text(encoding="utf-8"))
    vp = json.loads((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))
    beats = vp.get("beats", [])
    companion_of = brief.get("companion_of")

    if validation_report is None:
        vr_path = work_dir / "validation_report.json"
        if vr_path.exists():
            validation_report = json.loads(vr_path.read_text(encoding="utf-8"))
        else:
            validation_report = {"passed": True, "errors": [], "warnings": [], "metrics": {}}

    diag_path = work_dir / "fetch_diagnostics.json"
    fetch_diag = json.loads(diag_path.read_text(encoding="utf-8")) if diag_path.exists() else {"sources": {}}

    passed = bool(validation_report.get("passed", False))
    errors = validation_report.get("errors", [])
    metrics = validation_report.get("metrics", {})
    q_ratios = metrics.get("quartile_remotion_ratios", {})

    # End Credits unique preview
    credits_seen: set[str] = set()
    credits_list: list[str] = []
    for b in beats:
        fn = str(b.get("asset_filename") or "")
        is_diag = b.get("media_type") == "motion_diagram"
        tpl = (b.get("diagram_spec") or {}).get("template", "")
        if is_diag and tpl != "annotated_media":
            continue
        if not fn or fn in credits_seen:
            continue
        credits_seen.add(fn)
        mpath = _resolve_media_path(ep_dir, fn, companion_of)
        title = fn
        if mpath is not None:
            mp = mpath.with_suffix(".meta.json")
            if mp.exists():
                try:
                    m = json.loads(mp.read_text(encoding="utf-8"))
                    title = f"{m.get('title', fn)} ({m.get('source_name', '')} · {m.get('license', '')})"
                except Exception:
                    pass
        credits_list.append(title)

    thumbs_dir = work_dir / "thumbs"
    n_total = max(1, len(beats))
    rows_html: list[str] = []
    for pos, b in enumerate(beats):
        q_idx = min(4, (pos * 4) // n_total + 1)
        fn = str(b.get("asset_filename") or "")
        mtype = str(b.get("media_type") or "image")
        ds = b.get("diagram_spec") or {}
        vis_type = ds.get("template") if mtype == "motion_diagram" else ("footage" if mtype == "video" else "photo")

        thumb_html = "<span class='muted'>Diagram</span>"
        mpath = _resolve_media_path(ep_dir, fn, companion_of)
        if mpath is not None:
            if mpath.suffix.lower() in IMAGE_EXTS:
                rel = mpath.relative_to(work_dir).as_posix() if mpath.is_relative_to(work_dir) else mpath.as_uri()
                thumb_html = f"<img src='{html.escape(rel)}' loading='lazy'/>"
            elif mpath.suffix.lower() in VIDEO_EXTS:
                tjpg = _ensure_video_thumb(mpath, thumbs_dir)
                if tjpg is not None:
                    rel = tjpg.relative_to(work_dir).as_posix()
                    thumb_html = f"<img src='{html.escape(rel)}' loading='lazy'/>"

        rows_html.append(
            f"<tr>"
            f"<td><b>#{b.get('beat_index')}</b><br><span class='muted'>{_fmt_ts(b.get('start_sec', 0))}–{_fmt_ts(b.get('end_sec', 0))}</span></td>"
            f"<td>Q{q_idx}</td>"
            f"<td class='nar'>{html.escape(str(b.get('narration_text', '')))}</td>"
            f"<td><span class='badge'>{html.escape(str(vis_type))}</span></td>"
            f"<td class='thumb'>{thumb_html}</td>"
            f"<td><code>{html.escape(fn)}</code></td>"
            f"<td class='props'>{_summarize_props(b)}</td>"
            f"</tr>"
        )

    src_pills = "".join(
        f"<div class='pill'><b>{html.escape(k)}</b>: approved={v.get('approved', 0)} / raw={v.get('raw_fetched', 0)}"
        + (f" <span class='err'>(err: {len(v.get('http_errors', []))})</span>" if v.get("http_errors") else "")
        + "</div>"
        for k, v in (fetch_diag.get("sources") or {}).items()
    )

    q_bars = "".join(
        f"<div class='qbar'><span>Q{i}: {round(float(q_ratios.get(f'Q{i}', 0.0)) * 100, 1)}%</span>"
        f"<div class='bar'><div style='width:{min(100, round(float(q_ratios.get(f'Q{i}', 0.0)) * 100, 1))}%'></div></div></div>"
        for i in range(1, 5)
    )

    err_html = ""
    if errors:
        err_items = "".join(f"<li>{html.escape(str(e))}</li>" for e in errors)
        err_html = f"<div class='errbox'><b>Gate 02b Violations:</b><ul>{err_items}</ul></div>"

    status_cls = "pass" if passed else "fail"
    status_lbl = "PASS" if passed else "FAIL"
    credits_html = "".join(f"<li>{html.escape(c)}</li>" for c in credits_list[:25])

    doc = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Storyboard Audit — {html.escape(str(brief.get('episode_id', '')))}</title>
<style>
body{{font-family:system-ui,-apple-system,sans-serif;background:#0b1220;color:#e2e8f0;margin:20px;line-height:1.45}}
.hdr{{background:#111827;border:1px solid #1e293b;border-radius:10px;padding:18px;margin-bottom:18px}}
.status{{display:inline-block;padding:4px 12px;border-radius:6px;font-weight:700;font-size:14px}}
.pass{{background:#065f46;color:#6ee7b7}}.fail{{background:#7f1d1d;color:#fca5a5}}
.grid{{display:flex;flex-wrap:wrap;gap:10px;margin:12px 0}}
.pill{{background:#0f172a;border:1px solid #334155;padding:6px 10px;border-radius:6px;font-size:13px}}
.qbars{{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:10px 0}}
.qbar .bar{{height:8px;background:#1e293b;border-radius:4px;overflow:hidden;margin-top:4px}}
.qbar .bar div{{height:100%;background:#38bdf8}}
.errbox{{background:#450a0a;border:1px solid #dc2626;padding:12px;border-radius:8px;margin-top:10px;color:#fecaca}}
table{{width:100%;border-collapse:collapse;background:#111827;font-size:13px}}
th,td{{border:1px solid #1e293b;padding:8px;vertical-align:top;text-align:left}}
th{{background:#0f172a;position:sticky;top:0}}
.thumb img{{width:160px;height:90px;object-fit:cover;border-radius:4px;display:block}}
.badge{{background:#1e293b;color:#38bdf8;padding:2px 8px;border-radius:4px;font-family:monospace}}
.muted{{color:#94a3b8;font-size:12px}}.err{{color:#f87171}}
.nar{{max-width:340px}}.props{{max-width:260px}}
</style></head><body>
<div class="hdr">
  <div style="display:flex;justify-content:space-between;align-items:center">
    <div><h2 style="margin:0">{html.escape(str(brief.get('title', '')))}</h2><div class="muted">{html.escape(str(brief.get('episode_id', '')))} | Total Beats: {len(beats)} | max_asset_reuse: {metrics.get('max_asset_reuse', '?')}</div></div>
    <span class="status {status_cls}">GATE 02b: {status_lbl}</span>
  </div>
  <div class="grid">{src_pills}</div>
  <div class="qbars">{q_bars}</div>
  {err_html}
  <details><summary>End Credits Preview ({len(credits_list)} unique sources)</summary><ul>{credits_html}</ul></details>
</div>
<table><thead><tr><th>Beat</th><th>Q</th><th>Narration</th><th>Type</th><th>Preview</th><th>Asset</th><th>Remotion / Stat Props</th></tr></thead>
<tbody>{''.join(rows_html)}</tbody></table>
</body></html>"""

    out_html = work_dir / "storyboard.html"
    out_html.write_text(doc, encoding="utf-8")
    return out_html
