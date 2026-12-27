"""Unified CLI for Videogen Documentary Studio Workbench."""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def cmd_serve(args: argparse.Namespace) -> int:
    from server import run_server

    if args.open:
        url = f"http://{args.host}:{args.port}/"

        def _open_browser() -> None:
            time.sleep(1.0)
            webbrowser.open(url)

        threading.Thread(target=_open_browser, daemon=True).start()

    run_server(host=args.host, port=args.port)
    return 0


def cmd_trend(args: argparse.Namespace) -> int:
    import json
    from studio.trends import run_niche_check, run_trend_research

    if args.check:
        res = run_niche_check(niche=args.check, lang=args.lang)
        analysis = res.get("analysis", {})
        print(f"\n=== NICHE CHECK: {analysis.get('niche', args.check)} ===")
        print(
            f"Score: {analysis.get('overall_score')}/100 | "
            f"Archive: {analysis.get('archive_strength')} | "
            f"Risk: {analysis.get('copyright_risk')} | "
            f"Target: {analysis.get('recommended_target')}"
        )
        print(f"Gap: {analysis.get('competition_gap')}")
        print(f"Archive Assessment: {analysis.get('archive_assessment')}")
        print("\nEpisode Angles:")
        for idx, ep in enumerate(analysis.get("episode_angles", []), start=1):
            print(f"  {idx}. {ep.get('title')} ({ep.get('recommended_target')}, {ep.get('recommended_duration_minutes')}m)")
        if args.json:
            print(json.dumps(res, indent=2))
        return 0

    if args.seed:
        res = run_trend_research(
            seed=args.seed,
            lang=args.lang,
            target=args.target,
            competitor_notes=args.notes or "",
        )
        print(f"\n=== TREND RESEARCH: {res.get('seed')} ({res.get('lang')}, {res.get('target')}) ===")
        print(f"Autocomplete Signals ({len(res.get('autocomplete_signals', []))}): {', '.join(res.get('autocomplete_signals', [])[:6])}")
        for idx, idea in enumerate(res.get("ideas", []), start=1):
            print(
                f"  {idx}. [{idea.get('recommended_target')}] {idea.get('title')} "
                f"(CTR={idea.get('ctr_score')}, Archive={idea.get('archive_score')}, Risk={idea.get('copyright_risk')})"
            )
        if args.json:
            print(json.dumps(res, indent=2))
        return 0

    print("Error: specify either --seed or --check.", file=sys.stderr)
    return 1


def cmd_brief(args: argparse.Namespace) -> int:
    import json
    from studio.briefs import generate_brief, generate_thumbnail_prompts

    res = generate_brief(
        topic=args.topic,
        episode_id=args.episode_id or None,
        title=args.title or None,
        lang=args.lang or None,
        upload_target=args.target,
        canvas_format=args.canvas or None,
        target_duration_minutes=args.duration,
        narrative_style=args.narrative_style,
        voice=args.voice or None,
        style_preset_id=args.preset or None,
        tts_provider=args.tts_provider,
        tts_mode=args.tts_mode,
        tts_style=args.tts_style or None,
        enable_vocal_tags=args.vocal_tags,
        visual_guardrail_mode=args.guardrail,
        guardrail_sensitivity="strict" if args.guardrail_strict else None,
        audio_mode=args.audio_mode,
        show_archive_badge=False if args.no_archive_badge else None,
        chapter_transition_style=args.chapter_style,
        color_grade_preset=args.color_grade,
        enable_hook_pacing=True if args.hook_pacing else None,
        enable_stat_callouts=True if args.stat_callouts else None,
        enable_auto_sfx=True if args.auto_sfx else None,
        enable_fact_grounding=True if args.fact_grounding else None,
        enable_vision_qc=True if args.vision_qc else None,
        companion_of=args.companion_of or None,
        portrait_framing=args.portrait_framing or None,
        enable_motion_diagrams=True if args.motion_diagrams else None,
        motion_diagram_ratio=args.motion_diagram_ratio,
        auto_companion_shorts=args.auto_shorts,
        create_episode=args.create_episode,
    )
    brief = res["brief"]
    print(f"\n=== BRIEF GENERATED: {brief['episode_id']} ===")
    print(
        f"Title: {brief['title']} | Target: {brief['upload_target']} | "
        f"Canvas: {brief['canvas_format']} | Duration: {brief['target_duration_minutes']}m"
    )
    if res.get("brief_path"):
        print(f"Saved: {res['brief_path']}")
    for comp_dir in res.get("companion_episode_dirs", []):
        print(f"Spawned Companion Short: {comp_dir}")

    if args.thumbnails_out:
        thumbs = generate_thumbnail_prompts(
            topic=brief["topic"],
            title=brief["title"],
            canvas_format=brief["canvas_format"],
        )
        out_path = Path(args.thumbnails_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if out_path.suffix.lower() == ".json":
            out_path.write_text(json.dumps(thumbs["flow_json"], indent=2), encoding="utf-8")
        else:
            out_path.write_text(thumbs["txt_export"], encoding="utf-8")
        print(f"Thumbnails exported: {out_path}")

    return 0


def cmd_spawn_shorts(args: argparse.Namespace) -> int:
    from src.companion_planner import create_companion_short_folders

    created = create_companion_short_folders(
        main_episode_dir=Path(args.episode),
        count=args.count,
    )
    if not created:
        print("No new companion Short folders created (existing briefs preserved).")
    else:
        for p in created:
            print(f"Spawned Companion Short: {p}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    import os
    from studio.pipeline_bridge import run_pipeline_stages

    prev_enc = os.environ.get("VIDEOGEN_ENCODER")
    prev_draft = os.environ.get("VIDEOGEN_DRAFT")
    prev_low_cpu = os.environ.get("VIDEOGEN_LOW_CPU")
    prev_workers = os.environ.get("VIDEOGEN_WORKERS")
    prev_omp = os.environ.get("OMP_NUM_THREADS")
    prev_openblas = os.environ.get("OPENBLAS_NUM_THREADS")
    prev_mkl = os.environ.get("MKL_NUM_THREADS")
    low_cpu = bool(getattr(args, "low_cpu", False))
    try:
        if getattr(args, "encoder", "auto"):
            os.environ["VIDEOGEN_ENCODER"] = args.encoder
        if getattr(args, "draft", False):
            os.environ["VIDEOGEN_DRAFT"] = "1"
        if low_cpu:
            os.environ["VIDEOGEN_LOW_CPU"] = "1"
            if not prev_workers:
                os.environ["VIDEOGEN_WORKERS"] = "1"
            os.environ["OMP_NUM_THREADS"] = "2"
            os.environ["OPENBLAS_NUM_THREADS"] = "2"
            os.environ["MKL_NUM_THREADS"] = "2"
        script_override = Path(args.script_override) if getattr(args, "script_override", "") else None
        plan_only = bool(getattr(args, "plan_only", False))
        render_from_blueprint = bool(getattr(args, "render_from_blueprint", False))
        ep_arg = getattr(args, "episode", "") or getattr(args, "episode_id", "")
        if not ep_arg:
            raise SystemExit("Provide episode_id or --episode <path>")
        ep_dir = _resolve_episode_dir(ep_arg)
        res = run_pipeline_stages(
            episode_dir=ep_dir,
            start_from=args.start_from,
            stop_after=args.stop_after or None,
            force=args.force,
            clean_work=args.clean_work,
            include_companions=args.include_companions,
            script_override=script_override,
            plan_only=plan_only,
            render_from_blueprint=render_from_blueprint,
            low_cpu=low_cpu,
        )
    finally:
        for k, prev_val in (
            ("VIDEOGEN_ENCODER", prev_enc),
            ("VIDEOGEN_DRAFT", prev_draft),
            ("VIDEOGEN_LOW_CPU", prev_low_cpu),
            ("VIDEOGEN_WORKERS", prev_workers),
            ("OMP_NUM_THREADS", prev_omp),
            ("OPENBLAS_NUM_THREADS", prev_openblas),
            ("MKL_NUM_THREADS", prev_mkl),
        ):
            if prev_val is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev_val
    print(f"\nPipeline finished in {res['total_duration_sec']}s -> {res['episode_dir']}")
    if res.get("blueprint_path"):
        bp_path = Path(res["blueprint_path"])
        summary = res.get("blueprint_summary") or {}
        print(f"Render Blueprint -> {bp_path}")
        print(
            f"Beats: {summary.get('ready_beats', 0)} ready / "
            f"{summary.get('missing_manual_beats', 0)} missing_manual "
            f"(total={summary.get('total_beats', 0)}, missing_sfx={summary.get('missing_sfx_count', 0)})"
        )
        try:
            import json as _json
            bp_data = _json.loads(bp_path.read_text(encoding="utf-8"))
            checklist = bp_data.get("manual_assets_checklist") or {}
            to_prepare = [
                h["expected_path"] for h in checklist.get("hero_clips", []) if not h.get("exists")
            ] + [
                c["expected_path"] for c in checklist.get("cutaway_assets", []) if not c.get("exists")
            ] + [
                s["expected_path"] for s in checklist.get("sfx_files", []) if not s.get("exists")
            ]
            if to_prepare:
                print("Manual files to prepare before --render-from-blueprint:")
                for item in to_prepare:
                    print(f"  - {item}")
        except Exception:
            pass
    if res.get("capcut_draft_dir"):
        print(f"CapCut Draft -> {res['capcut_draft_dir']}")
    for comp in res.get("companions", []):
        print(f"Companion finished in {comp['total_duration_sec']}s -> {comp['episode_dir']}")
    return 0


def cmd_package(args: argparse.Namespace) -> int:
    from studio.packaging import generate_youtube_package

    ep_id = Path(args.episode).name
    pkg = generate_youtube_package(ep_id, force=args.force)
    print(f"\n=== YOUTUBE PACKAGE: {pkg['episode_id']} ({pkg['upload_target']} / {pkg['canvas_format']}) ===")
    print("Top Titles:")
    for idx, t in enumerate(pkg.get("titles", []), start=1):
        print(f"  {idx}. {t}")
    print(f"\nTags ({len(pkg.get('tags_csv', ''))} chars): {pkg.get('tags_csv', '')}")
    print("\nCompliance:")
    for c in pkg.get("compliance", []):
        print(f"  [{c['status']}] {c['item']}: {c['detail']}")
    return 0


def cmd_export_capcut(args: argparse.Namespace) -> int:
    from src.capcut_exporter import export_capcut_draft

    inc_subs = True if getattr(args, "include_subtitles", False) else None
    sub_mode = getattr(args, "subtitle_mode", None) or None
    res = export_capcut_draft(
        episode_dir=Path(args.episode),
        copy_to_capcut=bool(args.copy_to_capcut),
        include_subtitles=inc_subs,
        subtitle_mode=sub_mode,
    )
    print(f"\nCapCut Draft exported -> {res['draft_dir']} ({res['media_count']} media files)")
    if res.get("copied_to_capcut"):
        print(f"Copied to CapCut PC Projects -> {res['copied_to_capcut']}")
    return 0


def cmd_audition_voice(args: argparse.Namespace) -> int:
    from src.tts_kokoro import synthesize_kokoro_wav

    sample_text = (
        "Every time you step onto an escalator, a hidden second steel rail forces forty-wheel assemblies "
        "to flatten seamlessly into a moving sidewalk. "
        "Meanwhile, the rubber handrail above deliberately outruns your feet by up to two percent."
    )
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    speed = float(args.speed)

    audition_voices = [
        ("01_am_michael.wav", "am_michael"),
        ("02_am_fenrir.wav", "am_fenrir"),
        ("03_bm_george.wav", "bm_george"),
        ("04_bm_lewis.wav", "bm_lewis"),
        ("05_blend_michael_george.wav", "blend:am_michael:0.65,bm_george:0.35"),
    ]
    for filename, voice_spec in audition_voices:
        out_path = out_dir / filename
        synthesize_kokoro_wav(
            text=sample_text,
            out_wav=out_path,
            voice=voice_spec,
            speed=speed,
        )
        print(f"Generated voice sample: {out_path} ({voice_spec})")
    return 0


def _resolve_episode_dir(ep_arg: str) -> Path:
    p = Path(ep_arg)
    if p.exists():
        return p.resolve()
    cand = Path("episodes") / ep_arg
    if cand.exists():
        return cand.resolve()
    return p.resolve()


def cmd_fetch_sfx(args: argparse.Namespace) -> int:
    import json as _json
    from src.sfx_fetcher import fetch_sfx_for_episode
    from src.render_blueprint import _resolve_sfx_exists

    ep_dir = _resolve_episode_dir(args.episode_id)
    res = fetch_sfx_for_episode(ep_dir)
    bp_path = ep_dir / "work" / "render_blueprint.json"
    if bp_path.exists():
        try:
            bp_data = _json.loads(bp_path.read_text(encoding="utf-8"))
            sfx_items = (bp_data.get("manual_assets_checklist") or {}).get("sfx_files") or []
            missing_cnt = 0
            for item in sfx_items:
                cue = str(item.get("sfx_cue") or "").strip()
                exists, _ = _resolve_sfx_exists(ep_dir, cue)
                item["exists"] = exists
                if not exists:
                    missing_cnt += 1
            if isinstance(bp_data.get("summary"), dict):
                bp_data["summary"]["missing_sfx_count"] = missing_cnt
            bp_path.write_text(_json.dumps(bp_data, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    print(
        f"Auto-SFX ({ep_dir.name}): downloaded={len(res['downloaded'])}, "
        f"cached={len(res['cached'])}, failed={len(res['failed'])}"
    )
    if res["failed"]:
        print(f"Missing SFX: {', '.join(res['failed'])}")
    print(f"Credits -> {res['credits_path']}")
    return 0


def cmd_prompts(args: argparse.Namespace) -> int:
    import json as _json
    from src.editorial_prompt_pack import build_editorial_prompt_pack, format_prompts_terminal

    ep_dir = _resolve_episode_dir(args.episode_id)
    prompts_path = ep_dir / "work" / "editorial_asset_prompts.json"
    if args.rebuild or not prompts_path.exists():
        prompts_path = build_editorial_prompt_pack(ep_dir)
    raw_text = prompts_path.read_text(encoding="utf-8")
    if args.json:
        print(raw_text)
        return 0
    pack = _json.loads(raw_text)
    print(format_prompts_terminal(pack, slot=args.slot or None, only_missing=bool(args.only_missing)))
    print(f"JSON file: {prompts_path}")
    return 0


def cmd_ingest_asset(args: argparse.Namespace) -> int:
    from src.editorial_prompt_pack import ingest_editorial_assets

    ep_dir = _resolve_episode_dir(args.episode_id)
    mappings: dict[str, Path] = {}
    if getattr(args, "slot", "") and getattr(args, "file", ""):
        mappings[args.slot.strip()] = Path(args.file)
    for item in getattr(args, "map", None) or []:
        if "=" not in item:
            raise ValueError(f"--map must be SLOT=PATH, got {item!r}")
        slot_id, src_str = item.split("=", 1)
        mappings[slot_id.strip()] = Path(src_str.strip())
    if not mappings:
        raise ValueError("Provide --slot/--file or at least one --map SLOT=PATH")

    res = ingest_editorial_assets(ep_dir, mappings)
    for entry in res["ingested"]:
        print(f"[INGESTED] {entry['slot_id']} -> {entry['dst']}")
    if res.get("thumbnail_final"):
        print(f"[THUMBNAIL] Composed -> {res['thumbnail_final']}")
    print(f"Updated prompt pack -> {res['prompts_path']}")
    return 0


def cmd_build_thumbnail(args: argparse.Namespace) -> int:
    from src.thumbnail_composer import build_episode_thumbnail

    ep_dir = _resolve_episode_dir(args.episode_id)
    out_png = build_episode_thumbnail(ep_dir)
    print(f"Thumbnail composed -> {out_png}")
    return 0


def cmd_keys(args: argparse.Namespace) -> int:
    from studio.config import add_key, delete_key, list_keys, update_key

    action = args.keys_action
    if action == "list":
        print(json.dumps({"ok": True, "keys": list_keys(masked=True)}, indent=2))
        return 0
    if action == "add":
        created = add_key(
            label=args.label,
            api_key=args.api_key,
            priority=args.priority,
            enabled=not args.disabled,
            model=args.model or "",
        )
        print(json.dumps({"ok": True, "key": created}, indent=2))
        return 0
    if action == "update":
        updates: dict[str, Any] = {}
        if args.label is not None:
            updates["label"] = args.label
        if args.api_key is not None:
            updates["api_key"] = args.api_key
        if args.priority is not None:
            updates["priority"] = args.priority
        if args.model is not None:
            updates["model"] = args.model
        if args.enable:
            updates["enabled"] = True
        elif args.disable:
            updates["enabled"] = False
        updated = update_key(args.id, updates)
        if not updated:
            print(json.dumps({"ok": False, "error": f"Key {args.id!r} not found"}, indent=2))
            return 1
        print(json.dumps({"ok": True, "key": updated}, indent=2))
        return 0
    if action == "delete":
        ok = delete_key(args.id)
        print(json.dumps({"ok": ok}, indent=2))
        return 0 if ok else 1
    return 1


def cmd_settings(args: argparse.Namespace) -> int:
    from studio.config import load_settings, save_settings

    if args.settings_action == "show":
        print(json.dumps({"ok": True, "settings": load_settings()}, indent=2))
        return 0
    if args.settings_action == "set":
        updates: dict[str, Any] = {}
        if args.primary_model is not None:
            updates["primary_model"] = args.primary_model
        if args.fallback_models is not None:
            updates["fallback_models"] = [s.strip() for s in args.fallback_models.split(",") if s.strip()]
        if args.tts_model is not None:
            updates["gemini_tts_model"] = args.tts_model
        if args.routing_mode is not None:
            updates["routing_mode"] = args.routing_mode
        if args.cooldown_seconds is not None:
            updates["cooldown_seconds"] = args.cooldown_seconds
        saved = save_settings(updates)
        print(json.dumps({"ok": True, "settings": saved}, indent=2))
        return 0
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cli.py",
        description="Videogen Documentary Studio Workbench Unified CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_serve = sub.add_parser("serve", help="Start the local Studio Web UI server")
    p_serve.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p_serve.add_argument("--port", type=int, default=8766, help="Bind port (default: 8766)")
    p_serve.add_argument("--open", action="store_true", help="Open browser automatically")
    p_serve.set_defaults(func=cmd_serve)

    p_trend = sub.add_parser("trend", help="Run Hybrid Niche & Topic Research")
    p_trend.add_argument("--seed", default="", help="Seed topic keyword for discovery")
    p_trend.add_argument("--check", default="", help="Specific niche for deep-dive Niche Checker")
    p_trend.add_argument("--lang", default="en", help="Language code (en/id, default: en)")
    p_trend.add_argument(
        "--target",
        default="youtube_main",
        choices=["youtube_main", "youtube_shorts", "both"],
        help="Upload target format",
    )
    p_trend.add_argument("--notes", default="", help="Optional competitor/studio notes")
    p_trend.add_argument("--json", action="store_true", help="Print full JSON output")
    p_trend.set_defaults(func=cmd_trend)

    p_brief = sub.add_parser("brief", help="Generate brief.json and optional thumbnail prompts")
    p_brief.add_argument("--topic", required=True, help="Documentary topic")
    p_brief.add_argument("--episode-id", default="", help="Optional episode folder ID")
    p_brief.add_argument("--title", default="", help="Optional episode title")
    p_brief.add_argument("--lang", default="en", help="Language code (en/id)")
    p_brief.add_argument("--target", default="youtube_main", choices=["youtube_main", "youtube_shorts"])
    p_brief.add_argument("--canvas", default="", choices=["", "landscape", "portrait"])
    p_brief.add_argument("--duration", type=float, default=None, help="Target duration in minutes")
    p_brief.add_argument("--voice", default="", help="edge-tts voice ID")
    p_brief.add_argument("--preset", default="", help="Style preset ID")
    p_brief.add_argument(
        "--narrative-style",
        default=None,
        choices=["storytelling_4act", "explainer", "scale_mechanics_editorial"],
        help="Narrative script style",
    )
    p_brief.add_argument("--tts-provider", default="edge_tts", choices=["edge_tts", "gemini_tts", "kokoro"])
    p_brief.add_argument("--tts-mode", default="single", choices=["single", "dialogue"])
    p_brief.add_argument("--tts-style", default="", help="Speaking style instruction for Gemini TTS")
    p_brief.add_argument("--vocal-tags", action="store_true", help="Allow vocal tags in Gemini TTS script")
    p_brief.add_argument(
        "--guardrail",
        default=None,
        choices=["off", "halal_modest", "objects_only", "custom"],
        help="Visual guardrail mode",
    )
    p_brief.add_argument("--guardrail-strict", action="store_true", help="Use strict guardrail sensitivity")
    p_brief.add_argument(
        "--audio-mode",
        default=None,
        choices=["bgm", "voice_only", "ambient_sfx"],
        help="Background audio mode",
    )
    p_brief.add_argument("--no-archive-badge", action="store_true", help="Hide on-screen archive badge")
    p_brief.add_argument(
        "--chapter-style",
        default=None,
        choices=["lower_third", "clean_title_card", "none"],
        help="Chapter transition overlay style",
    )
    p_brief.add_argument(
        "--color-grade",
        default=None,
        choices=["none", "engineering_slate", "documentary_warm", "archival_film"],
        help="Color grade preset",
    )
    p_brief.add_argument("--hook-pacing", action="store_true", help="Enable fast 45s hook pacing")
    p_brief.add_argument("--stat-callouts", action="store_true", help="Enable kinetic stat callouts")
    p_brief.add_argument("--auto-sfx", action="store_true", help="Enable automatic non-music foley SFX")
    p_brief.add_argument("--fact-grounding", action="store_true", help="Enable Wikipedia fact-grounding before script generation")
    p_brief.add_argument("--vision-qc", action="store_true", help="Enable Gemini Vision contact-sheet Auto-QC & Auto-Swap")
    p_brief.add_argument("--companion-of", default="", help="Parent episode_id for companion Shorts asset reuse")
    p_brief.add_argument("--portrait-framing", default="", choices=["", "smart_crop_pan", "blur_fit"], help="Portrait framing mode")
    p_brief.add_argument("--motion-diagrams", action="store_true", help="Enable Remotion Motion Diagrams (Patch S10)")
    p_brief.add_argument("--motion-diagram-ratio", type=float, default=None, help="Target ratio of diagram beats (0.10-0.45)")
    p_brief.add_argument("--auto-shorts", type=int, default=0, choices=[0, 1, 2], help="Auto-generate 0-2 Companion Shorts for youtube_main")
    p_brief.add_argument("--create-episode", action="store_true", help="Create episodes/<id>/brief.json")
    p_brief.add_argument("--thumbnails-out", default="", help="Export thumbnail prompts to .txt or .json")
    p_brief.set_defaults(func=cmd_brief)

    p_spawn = sub.add_parser("spawn-shorts", help="Plan and create Companion Short folder(s) for an existing Main episode")
    p_spawn.add_argument("--episode", required=True, help="Path to Main episode directory")
    p_spawn.add_argument("--count", type=int, default=1, choices=[1, 2], help="Number of companion Shorts to create (1 or 2)")
    p_spawn.set_defaults(func=cmd_spawn_shorts)

    p_run = sub.add_parser("run", help="Run documentary pipeline stages for an episode")
    p_run.add_argument("episode_id", nargs="?", default="", help="Optional episode ID or path")
    p_run.add_argument("--episode", default="", help="Path to episode directory")
    p_run.add_argument(
        "--start-from",
        default="00a",
        choices=["00a", "00b", "00c", "01a", "01b", "02", "02b", "03", "04"],
        help="Start stage (default: 00a)",
    )
    p_run.add_argument(
        "--stop-after",
        default="",
        choices=["", "00a", "00b", "00c", "01a", "01b", "02", "02b", "03", "04"],
        help="Optional checkpoint stage to stop after",
    )
    p_run.add_argument("--force", action="store_true", help="Force re-run stages")
    p_run.add_argument("--clean-work", action="store_true", help="Clean temporary beat clips after 04")
    p_run.add_argument("--include-companions", action="store_true", help="Run linked Companion Shorts sequentially after Main episode")
    p_run.add_argument("--encoder", choices=["auto", "cpu", "nvenc", "qsv", "amf"], default="auto", help="H.264 encoder selection")
    p_run.add_argument("--draft", action="store_true", help="Fast 720p ultrafast draft render -> final_output_draft.mp4")
    p_run.add_argument("--low-cpu", action="store_true", help="Throttle workers/FFmpeg/OpenCV threads and use below-normal priority")
    p_run.add_argument("--script-override", default="", help="Path to external editorial_script_package.json (bypasses LLM)")
    p_run.add_argument("--plan-only", action="store_true", help="Phase 1: stop after 02b and write work/render_blueprint.json")
    p_run.add_argument("--render-from-blueprint", action="store_true", help="Phase 2: sync work/render_blueprint.json and run 02b -> 04 + CapCut")
    p_run.set_defaults(func=cmd_run)

    p_pkg = sub.add_parser("package", help="Generate YouTube upload package & compliance checklist")
    p_pkg.add_argument("--episode", required=True, help="Path to episode directory")
    p_pkg.add_argument("--force", action="store_true", help="Overwrite existing youtube_package files")
    p_pkg.set_defaults(func=cmd_package)

    p_cc = sub.add_parser("export-capcut", help="Export episode as self-contained CapCut PC Draft")
    p_cc.add_argument("--episode", required=True, help="Path to episode directory")
    p_cc.add_argument(
        "--copy-to-capcut",
        action="store_true",
        help="Copy generated draft into %LOCALAPPDATA%\\CapCut\\User Data\\Projects\\com.lveditor.draft",
    )
    p_cc.add_argument(
        "--include-subtitles",
        action="store_true",
        help="Include Text 1 (Subtitles) track even on 16:9 landscape drafts",
    )
    p_cc.add_argument(
        "--subtitle-mode",
        default="",
        choices=["", "karaoke", "keyword", "plain"],
        help="Override subtitle highlight mode (karaoke | keyword | plain)",
    )
    p_cc.set_defaults(func=cmd_export_capcut)

    p_aud = sub.add_parser("audition-voice", help="Generate 5 short Kokoro-82M voice samples in work/voice_audition/")
    p_aud.add_argument("--out-dir", default="work/voice_audition", help="Output folder (default: work/voice_audition)")
    p_aud.add_argument("--speed", type=float, default=0.96, help="Speech speed (default: 0.96)")
    p_aud.set_defaults(func=cmd_audition_voice)

    p_keys = sub.add_parser("keys", help="Manage masked Gemini API keys & per-key model overrides")
    ksub = p_keys.add_subparsers(dest="keys_action", required=True)
    k_list = ksub.add_parser("list", help="List Gemini keys (masked)")
    k_list.set_defaults(func=cmd_keys)
    k_add = ksub.add_parser("add", help="Add a Gemini API key")
    k_add.add_argument("--label", required=True, help="Key label")
    k_add.add_argument("--api-key", required=True, help="Raw Gemini API key")
    k_add.add_argument("--priority", type=int, default=10, help="Priority (lower = first)")
    k_add.add_argument("--model", default="", help="Optional per-key model override")
    k_add.add_argument("--disabled", action="store_true", help="Create key disabled")
    k_add.set_defaults(func=cmd_keys)
    k_upd = ksub.add_parser("update", help="Edit an existing Gemini API key or its model")
    k_upd.add_argument("--id", required=True, help="Key ID")
    k_upd.add_argument("--label", default=None, help="New label")
    k_upd.add_argument("--api-key", default=None, help="New Gemini API key")
    k_upd.add_argument("--priority", type=int, default=None, help="New priority")
    k_upd.add_argument("--model", default=None, help="Per-key model override (pass '' to clear)")
    k_upd.add_argument("--enable", action="store_true", help="Enable key")
    k_upd.add_argument("--disable", action="store_true", help="Disable key")
    k_upd.set_defaults(func=cmd_keys)
    k_del = ksub.add_parser("delete", help="Delete a Gemini API key")
    k_del.add_argument("--id", required=True, help="Key ID")
    k_del.set_defaults(func=cmd_keys)

    p_set = sub.add_parser("settings", help="Show or edit Studio Gemini model & routing settings")
    ssub = p_set.add_subparsers(dest="settings_action", required=True)
    s_show = ssub.add_parser("show", help="Show current settings")
    s_show.set_defaults(func=cmd_settings)
    s_set = ssub.add_parser("set", help="Update primary/fallback/TTS models or routing")
    s_set.add_argument("--primary-model", default=None, help="Primary Gemini model")
    s_set.add_argument("--fallback-models", default=None, help="Comma-separated fallback models")
    s_set.add_argument("--tts-model", default=None, help="Gemini TTS model")
    s_set.add_argument("--routing-mode", choices=["priority_failover", "round_robin"], default=None)
    s_set.add_argument("--cooldown-seconds", type=int, default=None)
    s_set.set_defaults(func=cmd_settings)

    p_sfx = sub.add_parser("fetch-sfx", help="Auto-fetch missing SFX cues (Freesound/Wikimedia) into assets/sfx/")
    p_sfx.add_argument("episode_id", help="Episode ID or path")
    p_sfx.set_defaults(func=cmd_fetch_sfx)

    p_prm = sub.add_parser("prompts", help="Display or rebuild work/editorial_asset_prompts.json")
    p_prm.add_argument("episode_id", help="Episode ID or path")
    p_prm.add_argument("--json", action="store_true", help="Print raw JSON to stdout")
    p_prm.add_argument("--slot", default="", help="Filter by slot_id (e.g. S01, master_cutaway, thumbnail_base)")
    p_prm.add_argument("--only-missing", action="store_true", help="Show only slots with exists=false")
    p_prm.add_argument("--rebuild", action="store_true", help="Regenerate work/editorial_asset_prompts.json")
    p_prm.set_defaults(func=cmd_prompts)

    p_ing = sub.add_parser("ingest-asset", help="Copy downloaded manual assets into episode slots & sync blueprint")
    p_ing.add_argument("episode_id", help="Episode ID or path")
    p_ing.add_argument("--slot", default="", help="Slot ID (e.g. S01, master_cutaway, thumbnail_base)")
    p_ing.add_argument("--file", default="", help="Source file path for --slot")
    p_ing.add_argument("--map", action="append", default=[], help="Multi-mapping SLOT=PATH (repeatable)")
    p_ing.set_defaults(func=cmd_ingest_asset)

    p_th = sub.add_parser("build-thumbnail", help="Render assets/thumbnail_final.png (1280x720) locally")
    p_th.add_argument("episode_id", help="Episode ID or path")
    p_th.set_defaults(func=cmd_build_thumbnail)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    raise SystemExit(args.func(args))


if __name__ == "__main__":
    main()
