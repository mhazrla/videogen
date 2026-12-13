"""Unified CLI for Videogen Documentary Studio Workbench."""

from __future__ import annotations

import argparse
import sys
import threading
import time
import webbrowser
from pathlib import Path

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


def cmd_run(args: argparse.Namespace) -> int:
    from studio.pipeline_bridge import run_pipeline_stages

    res = run_pipeline_stages(
        episode_dir=Path(args.episode),
        start_from=args.start_from,
        stop_after=args.stop_after or None,
        force=args.force,
        clean_work=args.clean_work,
    )
    print(f"\nPipeline finished in {res['total_duration_sec']}s -> {res['episode_dir']}")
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
    p_brief.add_argument("--tts-provider", default="edge_tts", choices=["edge_tts", "gemini_tts"])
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
    p_brief.add_argument("--create-episode", action="store_true", help="Create episodes/<id>/brief.json")
    p_brief.add_argument("--thumbnails-out", default="", help="Export thumbnail prompts to .txt or .json")
    p_brief.set_defaults(func=cmd_brief)

    p_run = sub.add_parser("run", help="Run documentary pipeline stages for an episode")
    p_run.add_argument("--episode", required=True, help="Path to episode directory")
    p_run.add_argument(
        "--start-from",
        default="00a",
        choices=["00a", "00b", "00c", "01a", "01b", "02", "03", "04"],
        help="Start stage (default: 00a)",
    )
    p_run.add_argument(
        "--stop-after",
        default="",
        choices=["", "00a", "00b", "00c", "01a", "01b", "02", "03", "04"],
        help="Optional checkpoint stage to stop after",
    )
    p_run.add_argument("--force", action="store_true", help="Force re-run stages")
    p_run.add_argument("--clean-work", action="store_true", help="Clean temporary beat clips after 04")
    p_run.set_defaults(func=cmd_run)

    p_pkg = sub.add_parser("package", help="Generate YouTube upload package & compliance checklist")
    p_pkg.add_argument("--episode", required=True, help="Path to episode directory")
    p_pkg.add_argument("--force", action="store_true", help="Overwrite existing youtube_package files")
    p_pkg.set_defaults(func=cmd_package)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    raise SystemExit(args.func(args))


if __name__ == "__main__":
    main()
