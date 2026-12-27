"""Flask + Waitress HTTP server and REST API for Videogen Documentary Studio Workbench."""

from __future__ import annotations

import logging
from pathlib import Path

from flask import Flask, jsonify, request, send_file, send_from_directory
from waitress import serve

from src.companion_planner import create_companion_short_folders
from studio.briefs import (
    AVAILABLE_VOICES,
    analyze_reference_style,
    delete_custom_preset,
    generate_brief,
    generate_thumbnail_prompts,
    generate_voice_preview,
    list_brief_history,
    list_episodes,
    list_presets,
    save_custom_preset,
)
from studio.config import (
    GEMINI_VOICES_ALL,
    GEMINI_VOICES_FEMALE,
    GEMINI_VOICES_MALE,
    GEMINI_VOCAL_TAGS,
    PROJECT_ROOT as STUDIO_ROOT,
    TTS_STYLE_PRESETS,
    add_key,
    delete_key,
    load_settings,
    save_settings,
    update_key,
)
from studio.gemini_pool import get_pool
from studio.jobs import get_job_manager
from studio.packaging import generate_youtube_package, load_youtube_package
from studio.pipeline_bridge import run_pipeline_stages
from studio.storyboard import (
    get_episode_script,
    get_storyboard,
    list_studio_assets,
    safe_resolve_under,
    save_episode_script,
    save_uploaded_asset,
    swap_beat_asset,
)
from studio.trends import (
    delete_trend_history_item,
    get_upcoming_seasonal_hooks,
    list_trends_history,
    run_niche_check,
    run_trend_research,
)
from studio.workflows import get_workflow_overview

PROJECT_ROOT = Path(__file__).resolve().parent
WEB_DIR = PROJECT_ROOT / "web"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("studio.server")


def create_app() -> Flask:
    app = Flask(__name__, static_folder=str(WEB_DIR), static_url_path="")
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0

    @app.after_request
    def _no_cache_spa_assets(resp):
        path = request.path or ""
        if path == "/" or path.endswith((".js", ".css", ".html")):
            resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        return resp

    @app.get("/api/health")
    def api_health():
        pool = get_pool()
        jm = get_job_manager()
        active_jobs = sum(1 for j in jm.list_jobs(limit=50) if j["status"] in ("queued", "running"))
        return jsonify(
            {
                "ok": True,
                "service": "videogen-studio-workbench",
                "keys_configured": len(pool.get_pool_status()),
                "active_jobs": active_jobs,
            }
        )

    # --- Settings ---
    @app.get("/api/settings")
    def api_get_settings():
        return jsonify({"ok": True, "settings": load_settings()})

    @app.post("/api/settings")
    def api_post_settings():
        payload = request.get_json(silent=True) or {}
        updated = save_settings(payload)
        return jsonify({"ok": True, "settings": updated})

    # --- Multi-Gemini Key Pool ---
    @app.get("/api/keys")
    def api_list_keys():
        return jsonify({"ok": True, "keys": get_pool().get_pool_status()})

    @app.post("/api/keys")
    def api_add_key():
        payload = request.get_json(silent=True) or {}
        try:
            created = add_key(
                label=str(payload.get("label", "Gemini Key")),
                api_key=str(payload.get("api_key", "")),
                priority=int(payload.get("priority", 10)),
                enabled=bool(payload.get("enabled", True)),
                model=str(payload.get("model", "")),
            )
            return jsonify({"ok": True, "key": created}), 201
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.patch("/api/keys/<key_id>")
    def api_update_key(key_id: str):
        payload = request.get_json(silent=True) or {}
        updated = update_key(key_id, payload)
        if not updated:
            return jsonify({"ok": False, "error": "Key not found"}), 404
        get_pool().reset_runtime_state(key_id)
        return jsonify({"ok": True, "key": updated})

    @app.delete("/api/keys/<key_id>")
    def api_delete_key(key_id: str):
        if not delete_key(key_id):
            return jsonify({"ok": False, "error": "Key not found"}), 404
        get_pool().reset_runtime_state(key_id)
        return jsonify({"ok": True})

    @app.post("/api/keys/<key_id>/test")
    def api_test_key(key_id: str):
        try:
            result = get_pool().test_key_health(key_id)
            return jsonify(result)
        except KeyError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 404

    @app.post("/api/keys/reset")
    def api_reset_keys():
        get_pool().reset_runtime_state()
        return jsonify({"ok": True, "keys": get_pool().get_pool_status()})

    # --- Background Jobs ---
    @app.get("/api/jobs")
    def api_list_jobs():
        limit = int(request.args.get("limit", 25))
        return jsonify({"ok": True, "jobs": get_job_manager().list_jobs(limit=limit)})

    @app.get("/api/jobs/<job_id>")
    def api_get_job(job_id: str):
        job = get_job_manager().get_job(job_id)
        if not job:
            return jsonify({"ok": False, "error": "Job not found"}), 404
        return jsonify({"ok": True, "job": job})

    # --- Trend & Niche Research ---
    @app.get("/api/trends/history")
    def api_trends_history():
        return jsonify(
            {
                "ok": True,
                "history": list_trends_history(),
                "seasonal_hooks": get_upcoming_seasonal_hooks(months_ahead=3),
            }
        )

    @app.delete("/api/trends/history/<item_id>")
    def api_delete_trend_history(item_id: str):
        if not delete_trend_history_item(item_id):
            return jsonify({"ok": False, "error": "History item not found"}), 404
        return jsonify({"ok": True})

    @app.post("/api/trends/research")
    def api_trends_research():
        payload = request.get_json(silent=True) or {}
        seed = str(payload.get("seed", "")).strip()
        if not seed:
            return jsonify({"ok": False, "error": "seed is required"}), 400
        lang = str(payload.get("lang", "en")).strip() or "en"
        target = str(payload.get("target", "youtube_main")).strip() or "youtube_main"
        notes = str(payload.get("competitor_notes", ""))

        job = get_job_manager().submit(
            job_type="trend_research",
            title=f"Trend Research: {seed}",
            fn=lambda ctx: run_trend_research(
                seed=seed, lang=lang, target=target, competitor_notes=notes, job_ctx=ctx
            ),
        )
        return jsonify({"ok": True, "job": job}), 202

    @app.post("/api/trends/check")
    def api_trends_check():
        payload = request.get_json(silent=True) or {}
        niche = str(payload.get("niche", "")).strip()
        if not niche:
            return jsonify({"ok": False, "error": "niche is required"}), 400
        lang = str(payload.get("lang", "en")).strip() or "en"

        job = get_job_manager().submit(
            job_type="niche_check",
            title=f"Niche Check: {niche}",
            fn=lambda ctx: run_niche_check(niche=niche, lang=lang, job_ctx=ctx),
        )
        return jsonify({"ok": True, "job": job}), 202

    # --- Brief & Prompt Studio ---
    @app.get("/api/briefs/episodes")
    def api_briefs_episodes():
        return jsonify({"ok": True, "episodes": list_episodes(), "history": list_brief_history()})

    @app.post("/api/briefs/episodes/<episode_id>/spawn-shorts")
    def api_spawn_companion_shorts(episode_id: str):
        payload = request.get_json(silent=True) or {}
        try:
            ep_dir = safe_resolve_under(STUDIO_ROOT / "episodes", Path(episode_id).name)
        except ValueError:
            return jsonify({"ok": False, "error": "Invalid episode_id"}), 400
        if not (ep_dir / "brief.json").exists():
            return jsonify({"ok": False, "error": "Episode brief.json not found"}), 404
        count = max(1, min(2, int(payload.get("count", 1))))

        def _spawn_task(ctx):
            ctx.log(f"Planning {count} companion Short(s) for {episode_id}...")
            ctx.set_progress(40)
            created = create_companion_short_folders(ep_dir, count=count)
            ctx.set_progress(100)
            return {
                "episode_id": episode_id,
                "created": [p.name for p in created],
                "paths": [str(p) for p in created],
            }

        job = get_job_manager().submit(
            job_type="spawn_shorts",
            title=f"Spawn Shorts: {episode_id}",
            episode_id=episode_id,
            fn=_spawn_task,
        )
        return jsonify({"ok": True, "job": job}), 202

    @app.get("/api/briefs/voices")
    def api_briefs_voices():
        return jsonify(
            {
                "ok": True,
                "voices": AVAILABLE_VOICES,
                "edge_tts": AVAILABLE_VOICES,
                "gemini_tts": {
                    "female": list(GEMINI_VOICES_FEMALE),
                    "male": list(GEMINI_VOICES_MALE),
                    "all": GEMINI_VOICES_ALL,
                },
                "vocal_tags": GEMINI_VOCAL_TAGS,
                "tts_style_presets": TTS_STYLE_PRESETS,
            }
        )

    @app.get("/api/briefs/presets")
    def api_briefs_presets():
        return jsonify({"ok": True, "presets": list_presets()})

    @app.post("/api/briefs/presets")
    def api_briefs_save_preset():
        payload = request.get_json(silent=True) or {}
        try:
            preset = save_custom_preset(payload)
            return jsonify({"ok": True, "preset": preset}), 201
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.delete("/api/briefs/presets/<preset_id>")
    def api_briefs_delete_preset(preset_id: str):
        try:
            if not delete_custom_preset(preset_id):
                return jsonify({"ok": False, "error": "Preset not found"}), 404
            return jsonify({"ok": True})
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.post("/api/briefs/analyze-style")
    def api_briefs_analyze_style():
        payload = request.get_json(silent=True) or {}
        sample = str(payload.get("transcript_sample", "")).strip()
        if len(sample) < 30:
            return jsonify({"ok": False, "error": "transcript_sample minimal 30 karakter"}), 400
        job = get_job_manager().submit(
            job_type="style_analyze",
            title="Analyze Reference Transcript Style",
            fn=lambda ctx: analyze_reference_style(sample),
        )
        return jsonify({"ok": True, "job": job}), 202

    @app.post("/api/briefs/generate")
    def api_briefs_generate():
        payload = request.get_json(silent=True) or {}
        topic = str(payload.get("topic", "")).strip()
        if len(topic) < 5:
            return jsonify({"ok": False, "error": "topic minimal 5 karakter"}), 400

        def _task(ctx):
            ctx.log(f"Membuat brief.json untuk '{topic[:50]}'...")
            ctx.set_progress(40)
            raw_motion_flag = payload.get("enable_motion_diagrams")
            eff_motion_flag = bool(raw_motion_flag) if raw_motion_flag is not None else None
            raw_motion_ratio = payload.get("motion_diagram_ratio")
            eff_motion_ratio = (
                float(raw_motion_ratio)
                if raw_motion_ratio is not None and str(raw_motion_ratio).strip() != ""
                else None
            )
            eff_color_grade = payload.get("color_grade_preset") or payload.get("color_grade")

            raw_auto_src = payload.get("auto_select_sources")
            eff_auto_src = bool(raw_auto_src) if raw_auto_src is not None else None

            res = generate_brief(
                topic=topic,
                episode_id=payload.get("episode_id"),
                title=payload.get("title"),
                lang=payload.get("lang"),
                upload_target=payload.get("upload_target", "youtube_main"),
                canvas_format=payload.get("canvas_format"),
                target_duration_minutes=payload.get("target_duration_minutes"),
                narrative_style=payload.get("narrative_style"),
                voice=payload.get("voice"),
                style_preset_id=payload.get("style_preset_id"),
                hook_angle=payload.get("hook_angle"),
                era_context=payload.get("era_context"),
                search_era_keywords=payload.get("search_era_keywords"),
                custom_system_prompt=payload.get("custom_system_prompt"),
                forbidden_cliches=payload.get("forbidden_cliches"),
                burn_subtitles=payload.get("burn_subtitles"),
                include_end_credits=payload.get("include_end_credits"),
                sources_enabled=payload.get("sources_enabled"),
                tts_provider=payload.get("tts_provider", "edge_tts"),
                tts_mode=payload.get("tts_mode", "single"),
                tts_style=payload.get("tts_style"),
                speaker_voices=payload.get("speaker_voices"),
                enable_vocal_tags=bool(payload.get("enable_vocal_tags", False)),
                tts_fallback_edge=bool(payload.get("tts_fallback_edge", True)),
                visual_guardrail_mode=payload.get("visual_guardrail_mode"),
                negative_visual_prompts=payload.get("negative_visual_prompts"),
                guardrail_sensitivity=payload.get("guardrail_sensitivity"),
                audio_mode=payload.get("audio_mode"),
                ambient_track=payload.get("ambient_track"),
                show_archive_badge=payload.get("show_archive_badge"),
                show_chapter_lower_third=payload.get("show_chapter_lower_third"),
                chapter_transition_style=payload.get("chapter_transition_style"),
                color_grade_preset=eff_color_grade,
                enable_hook_pacing=payload.get("enable_hook_pacing"),
                enable_stat_callouts=payload.get("enable_stat_callouts"),
                enable_auto_sfx=payload.get("enable_auto_sfx"),
                enable_fact_grounding=payload.get("enable_fact_grounding"),
                enable_vision_qc=payload.get("enable_vision_qc"),
                vision_qc_max_retries=payload.get("vision_qc_max_retries"),
                companion_of=payload.get("companion_of"),
                portrait_framing=payload.get("portrait_framing"),
                enable_motion_diagrams=eff_motion_flag,
                motion_diagram_ratio=eff_motion_ratio,
                auto_companion_shorts=int(payload.get("auto_companion_shorts") or 0),
                auto_select_sources=eff_auto_src,
                enable_room_tone_fallback=payload.get("enable_room_tone_fallback"),
                create_episode=bool(payload.get("create_episode", True)),
            )
            ctx.set_progress(100)
            return res

        job = get_job_manager().submit(
            job_type="brief_generate",
            title=f"Generate Brief: {topic[:40]}",
            fn=_task,
            episode_id=str(payload.get("episode_id") or ""),
        )
        return jsonify({"ok": True, "job": job}), 202

    @app.post("/api/briefs/thumbnails")
    def api_briefs_thumbnails():
        payload = request.get_json(silent=True) or {}
        topic = str(payload.get("topic", "")).strip()
        if not topic:
            return jsonify({"ok": False, "error": "topic is required"}), 400
        job = get_job_manager().submit(
            job_type="thumbnail_prompts",
            title=f"Thumbnail Prompts: {topic[:40]}",
            fn=lambda ctx: generate_thumbnail_prompts(
                topic=topic,
                title=str(payload.get("title", "")),
                canvas_format=str(payload.get("canvas_format", "landscape")),
                style_notes=str(payload.get("style_notes", "")),
                count=int(payload.get("count", 4)),
            ),
        )
        return jsonify({"ok": True, "job": job}), 202

    @app.post("/api/briefs/voice-preview")
    def api_briefs_voice_preview():
        payload = request.get_json(silent=True) or {}
        voice = str(payload.get("voice", "en-US-AndrewNeural")).strip()
        lang = str(payload.get("lang", "en")).strip()
        provider = str(payload.get("provider", "edge_tts")).strip()
        tts_style = payload.get("tts_style")
        try:
            audio_path = generate_voice_preview(
                voice=voice, lang=lang, provider=provider, tts_style=tts_style
            )
            return jsonify({"ok": True, "url": f"/api/briefs/voice-preview/{audio_path.name}"})
        except Exception as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.get("/api/briefs/voice-preview/<filename>")
    def api_briefs_voice_preview_file(filename: str):
        import studio.config as cfg

        target = (cfg.DATA_DIR / "voice_previews" / Path(filename).name).resolve()
        if not target.exists():
            return jsonify({"ok": False, "error": "Preview not found"}), 404
        mime = "audio/wav" if target.suffix.lower() == ".wav" else "audio/mpeg"
        return send_file(str(target), mimetype=mime)

    # --- Workflow & Pipeline Bridge ---
    @app.get("/api/workflow/<episode_id>")
    def api_workflow_overview(episode_id: str):
        try:
            return jsonify({"ok": True, **get_workflow_overview(episode_id)})
        except FileNotFoundError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 404

    @app.post("/api/workflow/<episode_id>/run")
    def api_workflow_run(episode_id: str):
        payload = request.get_json(silent=True) or {}
        try:
            ep_dir = safe_resolve_under(STUDIO_ROOT / "episodes", Path(episode_id).name)
        except ValueError:
            return jsonify({"ok": False, "error": "Invalid episode_id"}), 400
        if not ep_dir.exists():
            return jsonify({"ok": False, "error": "Episode not found"}), 404

        start_from = str(payload.get("start_from", "00a"))
        stop_after = payload.get("stop_after") or None
        force = bool(payload.get("force", False))
        clean_work = bool(payload.get("clean_work", False))
        include_companions = bool(payload.get("include_companions", False))
        auto_shutdown = bool(payload.get("auto_shutdown", False))
        script_override = Path(payload["script_override"]) if payload.get("script_override") else None
        plan_only = bool(payload.get("plan_only", False))
        render_from_blueprint = bool(payload.get("render_from_blueprint", False))
        low_cpu = bool(payload.get("low_cpu", False))

        def _run_with_optional_shutdown(ctx):
            res = run_pipeline_stages(
                episode_dir=ep_dir,
                start_from=start_from,
                stop_after=stop_after,
                force=force,
                clean_work=clean_work,
                job_ctx=ctx,
                include_companions=include_companions,
                script_override=script_override,
                plan_only=plan_only,
                render_from_blueprint=render_from_blueprint,
                low_cpu=low_cpu,
            )
            if auto_shutdown and sys.platform == "win32":
                import subprocess
                ctx.log("Auto-Shutdown enabled: scheduling Windows shutdown in 60s (use Cancel Shutdown to abort).")
                subprocess.run(["shutdown", "/s", "/t", "60"], check=False)
                res["auto_shutdown_scheduled"] = True
            return res

        job = get_job_manager().submit(
            job_type="pipeline_run",
            title=f"Pipeline {episode_id} ({start_from} -> {stop_after or '04'})",
            episode_id=episode_id,
            fn=_run_with_optional_shutdown,
        )
        return jsonify({"ok": True, "job": job}), 202

    # --- Storyboard & Script Editor ---
    @app.get("/api/storyboard/<episode_id>")
    def api_get_storyboard(episode_id: str):
        try:
            return jsonify({"ok": True, **get_storyboard(episode_id)})
        except (FileNotFoundError, ValueError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 404

    @app.post("/api/storyboard/<episode_id>/swap")
    def api_swap_storyboard_asset(episode_id: str):
        payload = request.get_json(silent=True) or {}
        try:
            updated = swap_beat_asset(
                episode_id=episode_id,
                beat_index=int(payload["beat_index"]),
                new_asset_filename=str(payload["asset_filename"]),
                motion_effect=payload.get("motion_effect"),
            )
            return jsonify({"ok": True, "beat": updated})
        except (FileNotFoundError, KeyError, ValueError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.get("/api/storyboard/<episode_id>/script")
    def api_get_script(episode_id: str):
        try:
            return jsonify({"ok": True, **get_episode_script(episode_id)})
        except (FileNotFoundError, ValueError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 404

    @app.post("/api/storyboard/<episode_id>/script")
    def api_save_script(episode_id: str):
        payload = request.get_json(silent=True) or {}
        try:
            res = save_episode_script(episode_id, str(payload.get("narasi_text", "")))
            return jsonify({"ok": True, **res})
        except (FileNotFoundError, ValueError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    # --- Studio Assets (Fonts & BGM) ---
    @app.get("/api/assets")
    def api_list_assets():
        return jsonify({"ok": True, **list_studio_assets()})

    @app.post("/api/assets/upload")
    def api_upload_asset():
        category = str(request.form.get("category", "")).strip()
        f = request.files.get("file")
        if not f or not f.filename:
            return jsonify({"ok": False, "error": "No file provided"}), 400
        try:
            saved = save_uploaded_asset(category, f.filename, f.read())
            return jsonify({"ok": True, "asset": saved}), 201
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    # --- Safe Media Streaming (Path-Traversal Protected) ---
    @app.get("/api/media/episode/<episode_id>/<path:rel_path>")
    def api_stream_episode_media(episode_id: str, rel_path: str):
        try:
            clean_rel = rel_path.replace("\\", "/")
            ep_dir = safe_resolve_under(STUDIO_ROOT / "episodes", Path(episode_id).name)
            target = safe_resolve_under(ep_dir, clean_rel)
        except ValueError:
            return jsonify({"ok": False, "error": "Forbidden path"}), 403
        if not target.exists() or not target.is_file() or target.stat().st_size == 0:
            return jsonify({"ok": False, "error": "File not found"}), 404
        mime = "image/jpeg" if target.suffix.lower() in (".jpg", ".jpeg") else None
        return send_file(str(target), mimetype=mime, conditional=True)

    @app.get("/api/media/vault/<path:filename>")
    def api_stream_vault_media(filename: str):
        try:
            target = safe_resolve_under(STUDIO_ROOT / "vault" / "media", filename)
        except ValueError:
            return jsonify({"ok": False, "error": "Forbidden path"}), 403
        if not target.exists() or not target.is_file():
            return jsonify({"ok": False, "error": "File not found"}), 404
        return send_file(str(target), conditional=True)

    # --- YouTube Packaging & Compliance ---
    @app.get("/api/packaging/<episode_id>")
    def api_get_packaging(episode_id: str):
        try:
            safe_resolve_under(STUDIO_ROOT / "episodes", Path(episode_id).name)
        except ValueError:
            return jsonify({"ok": False, "error": "Invalid episode_id"}), 400
        pkg = load_youtube_package(episode_id)
        return jsonify({"ok": True, "package": pkg})

    @app.post("/api/packaging/<episode_id>/generate")
    def api_generate_packaging(episode_id: str):
        payload = request.get_json(silent=True) or {}
        force = bool(payload.get("force", True))
        try:
            ep_dir = safe_resolve_under(STUDIO_ROOT / "episodes", Path(episode_id).name)
        except ValueError:
            return jsonify({"ok": False, "error": "Invalid episode_id"}), 400
        if not ep_dir.exists():
            return jsonify({"ok": False, "error": "Episode not found"}), 404

        job = get_job_manager().submit(
            job_type="youtube_packaging",
            title=f"YouTube Packaging: {episode_id}",
            episode_id=episode_id,
            fn=lambda ctx: generate_youtube_package(episode_id, force=force),
        )
        return jsonify({"ok": True, "job": job}), 202

    @app.get("/api/packaging/<episode_id>/export")
    def api_export_packaging(episode_id: str):
        fmt = request.args.get("format", "md").lower()
        fname = "youtube_package.json" if fmt == "json" else "youtube_package.md"
        try:
            ep_dir = safe_resolve_under(STUDIO_ROOT / "episodes", Path(episode_id).name)
            target = safe_resolve_under(ep_dir, fname)
        except ValueError:
            return jsonify({"ok": False, "error": "Forbidden path"}), 403
        if not target.exists():
            return jsonify({"ok": False, "error": f"{fname} not found"}), 404
        return send_file(str(target), as_attachment=True, download_name=f"{episode_id}_{fname}")

    # --- Fase S11: CapCut Draft Exporter, Multi-Channel Profiles, Niche Presets & Auto-Shutdown ---
    @app.post("/api/episodes/<episode_id>/export-capcut")
    def api_export_capcut(episode_id: str):
        from src.capcut_exporter import export_capcut_draft

        payload = request.get_json(silent=True) or {}
        try:
            ep_dir = safe_resolve_under(STUDIO_ROOT / "episodes", Path(episode_id).name)
        except ValueError:
            return jsonify({"ok": False, "error": "Invalid episode_id"}), 400
        if not ep_dir.exists():
            return jsonify({"ok": False, "error": "Episode not found"}), 404
        try:
            res = export_capcut_draft(ep_dir, copy_to_capcut=bool(payload.get("copy_to_capcut", False)))
            return jsonify({"ok": True, **res})
        except Exception as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.post("/api/system/cancel-shutdown")
    def api_cancel_shutdown():
        if sys.platform == "win32":
            import subprocess
            subprocess.run(["shutdown", "/a"], check=False)
        return jsonify({"ok": True, "cancelled": True})

    @app.get("/api/niche-presets")
    def api_niche_presets():
        from studio.profiles import list_niche_presets
        return jsonify({"ok": True, "presets": list_niche_presets()})

    @app.get("/api/profiles")
    def api_list_profiles():
        from studio.profiles import list_profiles
        return jsonify({"ok": True, "profiles": list_profiles()})

    @app.post("/api/profiles")
    def api_save_profile():
        from studio.profiles import save_profile
        payload = request.get_json(silent=True) or {}
        try:
            saved = save_profile(payload)
            return jsonify({"ok": True, "profile": saved})
        except Exception as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.get("/api/profiles/<profile_id>")
    def api_get_profile(profile_id: str):
        from studio.profiles import get_profile
        try:
            return jsonify({"ok": True, "profile": get_profile(profile_id)})
        except FileNotFoundError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 404

    @app.delete("/api/profiles/<profile_id>")
    def api_delete_profile(profile_id: str):
        from studio.profiles import delete_profile
        deleted = delete_profile(profile_id)
        return jsonify({"ok": True, "deleted": deleted})

    @app.post("/api/profiles/<profile_id>/duplicate")
    def api_duplicate_profile(profile_id: str):
        from studio.profiles import duplicate_profile
        payload = request.get_json(silent=True) or {}
        try:
            dup = duplicate_profile(profile_id, new_name=payload.get("name"))
            return jsonify({"ok": True, "profile": dup})
        except FileNotFoundError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 404

    @app.get("/api/profiles/<profile_id>/export")
    def api_export_profile(profile_id: str):
        from studio.profiles import export_profile_json
        try:
            raw = export_profile_json(profile_id)
            return app.response_class(raw, mimetype="application/json")
        except FileNotFoundError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 404

    @app.post("/api/profiles/import")
    def api_import_profile():
        from studio.profiles import import_profile_json
        payload = request.get_json(silent=True) or {}
        try:
            raw = payload.get("json")
            raw_str = json.dumps(raw) if isinstance(raw, dict) else str(raw or json.dumps(payload))
            prof = import_profile_json(raw_str)
            return jsonify({"ok": True, "profile": prof})
        except Exception as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    # --- SPA Static Files ---
    @app.get("/")
    def index():
        return send_from_directory(str(WEB_DIR), "index.html")

    @app.get("/<path:filename>")
    def static_files(filename: str):
        target = WEB_DIR / filename
        if target.exists() and target.is_file():
            return send_from_directory(str(WEB_DIR), filename)
        return send_from_directory(str(WEB_DIR), "index.html")

    return app


def run_server(host: str = "127.0.0.1", port: int = 8766) -> None:
    app = create_app()
    logger.info("Starting Videogen Studio Workbench on http://%s:%d/", host, port)
    serve(app, host=host, port=port, threads=8)


if __name__ == "__main__":
    run_server()
