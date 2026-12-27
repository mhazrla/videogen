"""Unit and integration tests for Fase S8 (Cinematic Auto-Polish Engine — Zero-CapCut)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import server as studio_server
from src.cinematic_polish import (
    ensure_starter_sfx,
    extract_stat_callouts,
    get_color_grade_vf,
    render_chapter_title_card_png,
    render_stat_callout_png,
    trim_scan_border,
)
from src.schemas import AssetMetadata, BriefConfig, ChapterOutline, OutlineData, VisualBeat, VisualPlan


class TestFaseS8(unittest.TestCase):
    def test_stat_callouts_png_sfx_and_color_grade(self) -> None:
        beats = [
            VisualBeat(
                beat_index=1,
                start_sec=0.0,
                end_sec=4.0,
                duration_sec=4.0,
                narration_text="The Saturn V weighed 3,000 tons at liftoff.",
                asset_filename="a.jpg",
                media_type="image",
                similarity_score=0.3,
            ),
            VisualBeat(
                beat_index=2,
                start_sec=20.0,
                end_sec=24.0,
                duration_sec=4.0,
                narration_text="Its five F-1 engines burned 20 tons of fuel every second.",
                asset_filename="b.jpg",
                media_type="image",
                similarity_score=0.3,
            ),
            VisualBeat(
                beat_index=3,
                start_sec=75.0,
                end_sec=80.0,
                duration_sec=5.0,
                narration_text="In 1969, it carried astronauts 240,000 miles to the Moon.",
                asset_filename="c.jpg",
                media_type="image",
                similarity_score=0.3,
            ),
        ]
        callouts = extract_stat_callouts(beats, max_callouts=6)
        self.assertIn(1, callouts)
        self.assertIn("3,000 TONS", callouts[1]["value"])
        self.assertEqual(callouts[1]["label"], "TOTAL WEIGHT")
        self.assertIn(2, callouts)
        self.assertIn(3, callouts)

        # Patch S8.1: model codes like F-1 must NOT become "1 ENGINES", and clean_title_card avoids collision
        edge_beats = [
            VisualBeat(
                beat_index=1,
                start_sec=0.0,
                end_sec=5.5,
                duration_sec=5.5,
                narration_text="In 1961, NASA began.",
                is_chapter_start=True,
                asset_filename="a.jpg",
                media_type="image",
                similarity_score=0.3,
            ),
            VisualBeat(
                beat_index=2,
                start_sec=5.5,
                end_sec=10.5,
                duration_sec=5.0,
                narration_text="Unleashing the F-1 engines stood ready to perform with 1,500 tons of thrust.",
                is_chapter_start=False,
                asset_filename="b.jpg",
                media_type="image",
                similarity_score=0.3,
            ),
        ]
        edge_callouts = extract_stat_callouts(edge_beats, chapter_transition_style="clean_title_card")
        for c in edge_callouts.values():
            self.assertNotIn("1 ENGINES", c["value"])
        self.assertIn(2, edge_callouts)
        self.assertEqual(edge_callouts[2]["value"], "1,500 TONS")
        self.assertEqual(edge_callouts[2]["label"], "TOTAL WEIGHT")
        if 1 in edge_callouts:
            self.assertGreaterEqual(edge_callouts[1]["start_offset_s"], 1.9)

        self.assertIn("format=yuv420p", get_color_grade_vf("engineering_slate"))
        self.assertIn("format=yuv420p", get_color_grade_vf("documentary_warm"))
        self.assertIn("format=yuv420p", get_color_grade_vf("archival_film"))
        self.assertEqual(get_color_grade_vf("none"), "")

        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            stat_png = render_stat_callout_png("3,000 TONS", "LIFTOFF WEIGHT", tdir / "stat.png", "landscape")
            card_png = render_chapter_title_card_png(1, "The F-1 Engine", tdir / "card.png", "landscape")
            with Image.open(stat_png) as im:
                self.assertEqual(im.size, (1920, 1080))
            with Image.open(card_png) as im:
                self.assertEqual(im.size, (1920, 1080))

            sfx = ensure_starter_sfx(tdir / "sfx")
            for k in ("whoosh", "chapter", "stat"):
                self.assertTrue(sfx[k].exists())
                with wave.open(str(sfx[k]), "rb") as wf:
                    self.assertEqual(wf.getframerate(), 48000)
                    self.assertGreater(wf.getnframes(), 0)

    def test_03_and_04_auto_polish_zero_drift_and_audio_mix(self) -> None:
        spec3 = importlib.util.spec_from_file_location("m03_s8", PROJECT_ROOT / "scripts" / "03_compose_beats.py")
        m03 = importlib.util.module_from_spec(spec3)
        sys.modules["m03_s8"] = m03
        assert spec3 and spec3.loader
        spec3.loader.exec_module(m03)

        spec4 = importlib.util.spec_from_file_location("m04_s8", PROJECT_ROOT / "scripts" / "04_assemble_video.py")
        m04 = importlib.util.module_from_spec(spec4)
        sys.modules["m04_s8"] = m04
        assert spec4 and spec4.loader
        spec4.loader.exec_module(m04)

        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            img_path = tdir / "sample.jpg"
            Image.new("RGB", (1280, 720), (40, 80, 120)).save(img_path)

            card_png = render_chapter_title_card_png(1, "Test Chapter", tdir / "card.png", "landscape")
            stat_png = render_stat_callout_png("50,000 TONS", "WEIGHT", tdir / "stat.png", "landscape")
            out_mp4 = tdir / "beat_001.mp4"

            task = m03.BeatRenderTask(
                beat_index=1,
                n_frames=60,  # exactly 2.00s at 30fps
                width=1920,
                height=1080,
                media_path=img_path,
                media_type="image",
                camera_motion="zoom_in",
                clip_start_sec=0.0,
                badge_png=None,
                lower_third_png=None,
                title_card_png=card_png,
                stat_callout_png=stat_png,
                stat_start_s=0.35,
                stat_dur_s=1.4,
                color_grade_preset="engineering_slate",
                out_mp4=out_mp4,
            )
            m03._render_photo_beat(task)
            dur, nb_frames, w, h = m03._probe_video_info(out_mp4)
            self.assertEqual((w, h), (1920, 1080))
            self.assertEqual(nb_frames, 60)
            self.assertAlmostEqual(dur, 2.0, places=1)

            # Test 04 room tone fallback + auto SFX mix (normalize=0)
            vo_wav = tdir / "vo.wav"
            subprocess.run(
                [
                    "ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=2.0",
                    "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(vo_wav),
                ],
                capture_output=True,
                check=True,
            )
            brief = BriefConfig(
                episode_id="ep_s8_tmp",
                title="Tmp",
                topic="Engineering test",
                target_duration_minutes=1.0,
                era_context="1960s",
                search_era_keywords=["rocket"],
                audio_mode="ambient_sfx",
                enable_auto_sfx=True,
                enable_room_tone_fallback=True,
                enable_stat_callouts=True,
                chapter_transition_style="clean_title_card",
            )
            plan = VisualPlan(
                episode_id="ep_s8_tmp",
                total_duration_sec=2.0,
                beats=[
                    VisualBeat(
                        beat_index=1,
                        start_sec=0.0,
                        end_sec=2.0,
                        duration_sec=2.0,
                        narration_text="Weighed 50,000 tons.",
                        is_chapter_start=True,
                        asset_filename="sample.jpg",
                        media_type="image",
                        similarity_score=0.3,
                        stat_callout={"value": "50,000 TONS", "label": "WEIGHT", "start_offset_s": 0.35, "duration_s": 1.4},
                    )
                ],
            )
            mixed_wav = tdir / "mixed.wav"
            with patch.object(m04, "ASSETS_AMBIENT_DIR", tdir / "empty_ambient"), patch.object(
                m04, "ASSETS_SFX_DIR", tdir / "sfx_tmp"
            ):
                m04.mix_episode_audio(vo_wav, brief, plan, 2.0, mixed_wav)
            self.assertTrue(mixed_wav.exists())
            self.assertGreater(mixed_wav.stat().st_size, 100_000)

    def test_flask_sfx_endpoint_and_backward_compat(self) -> None:
        app = studio_server.create_app()
        client = app.test_client()
        r = client.get("/api/assets")
        self.assertEqual(r.status_code, 200)
        self.assertIn("sfx", r.get_json())

        for ep in ("ep00_smoke_test", "ep01_e2e_test", "ep02_shorts_test", "ep03_gemini_tts_test", "ep04_halal_guardrail_test"):
            b = BriefConfig.model_validate(
                {
                    "episode_id": ep,
                    "title": f"Legacy {ep}",
                    "topic": "Historical engineering documentary",
                    "target_duration_minutes": 2.0,
                    "era_context": "1960s",
                    "search_era_keywords": ["apollo", "nasa"],
                }
            )
            self.assertEqual(b.color_grade_preset, "none")
            self.assertTrue(b.show_archive_badge)

    def test_patch_s82_topic_relevance_aspect_and_trim_border(self) -> None:
        import numpy as np
        import torch

        spec2 = importlib.util.spec_from_file_location("m02_s8", PROJECT_ROOT / "scripts" / "02_visual_matcher.py")
        m02 = importlib.util.module_from_spec(spec2)
        sys.modules["m02_s8"] = m02
        assert spec2 and spec2.loader
        spec2.loader.exec_module(m02)

        spec3 = importlib.util.spec_from_file_location("m03_s82", PROJECT_ROOT / "scripts" / "03_compose_beats.py")
        m03 = importlib.util.module_from_spec(spec3)
        sys.modules["m03_s82"] = m03
        assert spec3 and spec3.loader
        spec3.loader.exec_module(m03)

        self.assertGreaterEqual(m02.MIN_VIDEO_SIMILARITY, 0.25)

        # 1. Topic overlap & aspect ratio penalty
        terms = m02.extract_topic_terms("Saturn V moon rocket", "Apollo Launch", "1969 spaceflight")
        vid_meta = AssetMetadata(
            filename="prelinger_zeppelin.mp4",
            media_type="video",
            title="Hindenburg Zeppelin Flight 1937",
            source_name="Prelinger",
            license="Public Domain",
            url="https://example.org/vid.mp4",
            keywords=["airship", "zeppelin"],
            width=1280,
            height=720,
        )
        self.assertEqual(m02.compute_topic_overlap_score(vid_meta, vid_meta.filename, terms), 0)

        vert_meta = AssetMetadata(
            filename="vert_rocket.jpg",
            media_type="image",
            title="Saturn V vertical",
            source_name="Wikimedia",
            license="Public Domain",
            url="https://example.org/vert.jpg",
            keywords=["saturn", "rocket"],
            width=800,
            height=1200,
        )
        land_meta = AssetMetadata(
            filename="land_rocket.jpg",
            media_type="image",
            title="Saturn V launchpad",
            source_name="Wikimedia",
            license="Public Domain",
            url="https://example.org/land.jpg",
            keywords=["saturn", "rocket"],
            width=1920,
            height=1080,
        )
        self.assertLess(m02.compute_aspect_penalty(vert_meta, None, "landscape", True, 1.65), 0.0)
        self.assertEqual(m02.compute_aspect_penalty(land_meta, None, "landscape", True, 1.65), 0.0)

        # 2. trim_scan_border: trims 4-sided white border, leaves normal photo intact
        normal_bgr = np.full((200, 300, 3), 80, dtype=np.uint8)
        normal_bgr[0:30, :] = 245  # bright sky at top only
        self.assertEqual(trim_scan_border(normal_bgr).shape, normal_bgr.shape)

        bordered_bgr = np.full((200, 300, 3), 250, dtype=np.uint8)
        bordered_bgr[10:190, 12:288] = 60
        trimmed = trim_scan_border(bordered_bgr)
        self.assertEqual(trimmed.shape, (180, 276, 3))

        # 3. Full-bleed anti-pillarbox render on 2:3 vertical photo in 1920x1080 landscape
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            vert_img = tdir / "vert.jpg"
            Image.new("RGB", (600, 900), (20, 60, 180)).save(vert_img)
            canvas = m03._prepare_photo_canvas(
                vert_img, 1920, 1080, apply_default_vignette=False, prevent_pillarbox=True
            )
            self.assertEqual(canvas.shape, (1080, 1920, 3))
            # BGR blue channel at far-left and far-right edges must remain bright (no dark pillarbox)
            self.assertGreater(int(canvas[540, 5, 0]), 140)
            self.assertGreater(int(canvas[540, 1915, 0]), 140)

            # 4. Mocked matcher run: off-topic low-sim video (0.23) is rejected on rhythm switch
            ep_dir = tdir / "ep_s82"
            (ep_dir / "work").mkdir(parents=True)
            brief = BriefConfig(
                episode_id="ep_s82",
                title="Apollo Saturn V",
                topic="Saturn V moon rocket engineering",
                target_duration_minutes=1.0,
                era_context="1969 spaceflight",
                search_era_keywords=["saturn", "rocket"],
                prevent_pillarbox=True,
            )
            (ep_dir / "brief.json").write_text(brief.model_dump_json(), encoding="utf-8")
            outline = OutlineData(
                episode_id="ep_s82",
                title="Apollo Saturn V",
                total_target_words=60,
                chapters=[
                    ChapterOutline(
                        chapter_number=1,
                        title="Rocket Launch",
                        summary="Launching the Saturn V rocket.",
                        target_words=60,
                        visual_keywords=["saturn", "rocket", "launchpad"],
                    )
                ],
            )
            (ep_dir / "outline.json").write_text(outline.model_dump_json(), encoding="utf-8")
            srt_text = (
                "1\n00:00:00,000 --> 00:00:05,000\nFirst sentence about rocket.\n\n"
                "2\n00:00:05,000 --> 00:00:10,000\nSecond sentence about rocket.\n\n"
                "3\n00:00:10,000 --> 00:00:15,000\nThird sentence about rocket.\n\n"
                "4\n00:00:15,000 --> 00:00:20,000\nFourth sentence about rocket.\n\n"
            )
            (ep_dir / "narasi.srt").write_text(srt_text, encoding="utf-8")
            vo_wav = ep_dir / "vo.wav"
            vo_wav.write_bytes(b"0")

            # Construct deterministic normalized vectors: query = [1, 0, ...], photo = [0.4, ...], video = [0.23, ...]
            q_vec = np.zeros(512, dtype=np.float32)
            q_vec[0] = 1.0
            p_vec = np.zeros(512, dtype=np.float32)
            p_vec[0] = 0.40
            p_vec[1] = float(np.sqrt(1.0 - 0.40**2))
            v_vec = np.zeros(512, dtype=np.float32)
            v_vec[0] = 0.23
            v_vec[2] = float(np.sqrt(1.0 - 0.23**2))

            (tdir / "media").mkdir(parents=True, exist_ok=True)
            for k in range(4):
                Image.new("RGB", (64, 36), (30, 50, 90)).save(tdir / "media" / f"saturn_photo_{k}.jpg")

            cands = [
                m02.CandidateItem(
                    filename=f"saturn_photo_{k}.jpg",
                    media_type="image",
                    keyframe_sec=0.0,
                    embedding=p_vec.copy(),
                    meta=AssetMetadata(
                        filename=f"saturn_photo_{k}.jpg",
                        media_type="image",
                        title="Saturn V Rocket",
                        source_name="Wikimedia",
                        license="Public Domain",
                        url=f"https://example.org/p{k}.jpg",
                        keywords=["saturn", "rocket"],
                        width=1920,
                        height=1080,
                    ),
                )
                for k in range(4)
            ]
            cands.append(
                m02.CandidateItem(
                    filename="prelinger_zeppelin.mp4",
                    media_type="video",
                    keyframe_sec=5.0,
                    embedding=v_vec.copy(),
                    meta=vid_meta,
                )
            )

            class _FakeModel:
                def encode_text(self, tokens):
                    return torch.from_numpy(np.tile(q_vec, (len(tokens), 1)))

            with (
                patch.object(m02, "get_audio_duration", return_value=20.0),
                patch.object(
                    m02,
                    "load_clip_model",
                    return_value=(_FakeModel(), None, lambda x: torch.zeros((len(x), 77), dtype=torch.long), "cpu"),
                ),
                patch.object(m02, "build_or_load_index", return_value=(cands, {"cache_hits": 5, "newly_indexed": 0, "total_vectors": 5})),
                patch.object(m02, "USAGE_HISTORY_PATH", tdir / "usage_history.json"),
                patch.object(m02, "VAULT_MEDIA_DIR", tdir / "media"),
            ):
                m02.run(ep_dir, force=True)

            plan = VisualPlan.model_validate_json((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))
            self.assertEqual(len(plan.beats), 4)
            self.assertTrue(all(b.media_type == "image" for b in plan.beats))
            pacing = (ep_dir / "work" / "pacing_report.txt").read_text(encoding="utf-8")
            self.assertIn("Low-Sim Video Skips", pacing)
            self.assertIn("Topic-Mismatch Skips", pacing)

    def test_patch_s83_two_tier_video_photo_isolation_and_fetch_limits(self) -> None:
        import json
        import numpy as np
        import torch

        spec1 = importlib.util.spec_from_file_location("m01a_s83", PROJECT_ROOT / "scripts" / "01a_fetch_assets.py")
        m01a = importlib.util.module_from_spec(spec1)
        sys.modules["m01a_s83"] = m01a
        assert spec1 and spec1.loader
        spec1.loader.exec_module(m01a)

        spec2 = importlib.util.spec_from_file_location("m02_s83", PROJECT_ROOT / "scripts" / "02_visual_matcher.py")
        m02 = importlib.util.module_from_spec(spec2)
        sys.modules["m02_s83"] = m02
        assert spec2 and spec2.loader
        spec2.loader.exec_module(m02)

        # 1. Dynamic fetch quota & source_episodes tagging
        short_lim = m01a.compute_fetch_limits(1.0)
        long_lim = m01a.compute_fetch_limits(10.0)
        self.assertLess(short_lim["wikimedia_queries"], long_lim["wikimedia_queries"])
        self.assertLess(short_lim["wikimedia_limit"], long_lim["wikimedia_limit"])
        self.assertLess(short_lim["prelinger_limit"], long_lim["prelinger_limit"])

        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            sample_img = tdir / "canal.jpg"
            sample_img.write_bytes(b"img")
            meta_p = tdir / "canal.meta.json"
            meta_p.write_text(
                json.dumps(
                    {
                        "filename": "canal.jpg",
                        "media_type": "image",
                        "title": "Panama Canal Lock",
                        "source_name": "Wikimedia",
                        "license": "Public Domain",
                        "url": "https://example.org/canal.jpg",
                    }
                ),
                encoding="utf-8",
            )
            m01a.tag_asset_source_episode(sample_img, "ep_panama")
            m01a.tag_asset_source_episode(sample_img, "ep_panama")
            saved_meta = AssetMetadata.model_validate_json(meta_p.read_text(encoding="utf-8"))
            self.assertEqual(saved_meta.source_episodes, ["ep_panama"])

            # 2. Two-tier video threshold + photo topic isolation + controlled in-topic repeat
            ep_dir = tdir / "ep_panama"
            (ep_dir / "work").mkdir(parents=True)
            (tdir / "media").mkdir(parents=True)

            brief = BriefConfig(
                episode_id="ep_panama",
                title="Panama Canal Locks",
                topic="Panama Canal lock engineering",
                target_duration_minutes=2.0,
                era_context="1914 engineering",
                search_era_keywords=["panama", "canal", "locks"],
                strict_unique_scenes=False,
            )
            (ep_dir / "brief.json").write_text(brief.model_dump_json(), encoding="utf-8")
            outline = OutlineData(
                episode_id="ep_panama",
                title="Panama Canal Locks",
                total_target_words=100,
                chapters=[
                    ChapterOutline(
                        chapter_number=1,
                        title="Miraflores Locks",
                        summary="Building the Panama Canal locks.",
                        target_words=100,
                        visual_keywords=["panama", "canal", "locks"],
                    )
                ],
            )
            (ep_dir / "outline.json").write_text(outline.model_dump_json(), encoding="utf-8")

            # 19 beats of 5s each (95s total) so Beat 19 triggers controlled in-topic repeat after 13 photos + 5 videos
            srt_blocks = []
            for b in range(19):
                s_t = b * 5
                e_t = (b + 1) * 5
                srt_blocks.append(f"{b + 1}\n00:{s_t // 60:02d}:{s_t % 60:02d},000 --> 00:{e_t // 60:02d}:{e_t % 60:02d},000\nPanama canal lock gate number {b + 1}.\n")
            (ep_dir / "narasi.srt").write_text("\n".join(srt_blocks), encoding="utf-8")
            (ep_dir / "vo.wav").write_bytes(b"0")

            def _vec_with_sim(sim: float, orth_idx: int) -> np.ndarray:
                v = np.zeros(512, dtype=np.float32)
                v[0] = sim
                v[orth_idx] = float(np.sqrt(max(0.0, 1.0 - sim**2)))
                return v

            q_vec = _vec_with_sim(1.0, 1)
            cands = []
            # 13 in-topic photos (sim=0.22)
            for k in range(13):
                fn = f"panama_photo_{k:02d}.jpg"
                Image.new("RGB", (64, 36), (40, 70, 110)).save(tdir / "media" / fn)
                cands.append(
                    m02.CandidateItem(
                        filename=fn,
                        media_type="image",
                        keyframe_sec=0.0,
                        embedding=_vec_with_sim(0.22, 2 + k),
                        meta=AssetMetadata(
                            filename=fn,
                            media_type="image",
                            title=f"Panama Canal Lock {k}",
                            source_name="Wikimedia",
                            license="Public Domain",
                            url=f"https://example.org/{fn}",
                            keywords=["panama", "canal"],
                            width=1920,
                            height=1080,
                            source_episodes=["ep_panama"],
                        ),
                    )
                )
            # Off-topic photo (Apollo, sim=0.24 < 0.26) -> must be rejected
            Image.new("RGB", (64, 36), (20, 20, 20)).save(tdir / "media" / "apollo_offtopic.jpg")
            cands.append(
                m02.CandidateItem(
                    filename="apollo_offtopic.jpg",
                    media_type="image",
                    keyframe_sec=0.0,
                    embedding=_vec_with_sim(0.24, 30),
                    meta=AssetMetadata(
                        filename="apollo_offtopic.jpg",
                        media_type="image",
                        title="Apollo Saturn V Rocket",
                        source_name="Wikimedia",
                        license="Public Domain",
                        url="https://example.org/apollo.jpg",
                        keywords=["apollo", "rocket"],
                        width=1920,
                        height=1080,
                    ),
                )
            )
            # Off-topic video (sim=0.24 < 0.28) -> must be rejected
            cands.append(
                m02.CandidateItem(
                    filename="zeppelin_offtopic.mp4",
                    media_type="video",
                    keyframe_sec=5.0,
                    embedding=_vec_with_sim(0.24, 31),
                    meta=AssetMetadata(
                        filename="zeppelin_offtopic.mp4",
                        media_type="video",
                        title="Hindenburg Zeppelin 1937",
                        source_name="Prelinger",
                        license="Public Domain",
                        url="https://example.org/zep.mp4",
                        keywords=["zeppelin"],
                        width=1280,
                        height=720,
                    ),
                )
            )
            # In-topic video (sim=0.21 >= 0.20) -> MUST PASS
            cands.append(
                m02.CandidateItem(
                    filename="panama_lock_video.mp4",
                    media_type="video",
                    keyframe_sec=4.0,
                    embedding=_vec_with_sim(0.21, 32),
                    meta=AssetMetadata(
                        filename="panama_lock_video.mp4",
                        media_type="video",
                        title="Panama Canal Ship Transit",
                        source_name="Prelinger",
                        license="Public Domain",
                        url="https://example.org/panama.mp4",
                        keywords=["panama", "canal"],
                        width=1280,
                        height=720,
                        duration_sec=30.0,
                        source_episodes=["ep_panama"],
                    ),
                )
            )

            class _FakeModel:
                def encode_text(self, tokens):
                    return torch.from_numpy(np.tile(q_vec, (len(tokens), 1)))

            with (
                patch.object(m02, "get_audio_duration", return_value=95.0),
                patch.object(
                    m02,
                    "load_clip_model",
                    return_value=(_FakeModel(), None, lambda x: torch.zeros((len(x), 77), dtype=torch.long), "cpu"),
                ),
                patch.object(
                    m02,
                    "build_or_load_index",
                    return_value=(cands, {"cache_hits": len(cands), "newly_indexed": 0, "total_vectors": len(cands)}),
                ),
                patch.object(m02, "USAGE_HISTORY_PATH", tdir / "usage_history.json"),
                patch.object(m02, "VAULT_MEDIA_DIR", tdir / "media"),
            ):
                m02.run(ep_dir, force=True)

            plan = VisualPlan.model_validate_json((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))
            self.assertEqual(len(plan.beats), 19)
            used_names = [b.asset_filename for b in plan.beats]
            self.assertNotIn("apollo_offtopic.jpg", used_names)
            self.assertNotIn("zeppelin_offtopic.mp4", used_names)
            self.assertIn("panama_lock_video.mp4", used_names)

            # Verify repeated in-topic photos use a different camera_motion
            seen_motions: dict[str, list[str]] = {}
            for b in plan.beats:
                if b.media_type == "image":
                    seen_motions.setdefault(b.asset_filename, []).append(b.camera_motion or "")
            repeated = {fn: mots for fn, mots in seen_motions.items() if len(mots) > 1}
            self.assertGreaterEqual(len(repeated), 1)
            for fn, mots in repeated.items():
                self.assertEqual(len(set(mots)), len(mots), f"Repeated photo {fn} reused same camera_motion: {mots}")

            pacing = (ep_dir / "work" / "pacing_report.txt").read_text(encoding="utf-8")
            self.assertIn("Photo Topic-Mismatch Skips", pacing)
            self.assertIn("Controlled In-Topic Repeats", pacing)

    def test_patch_s84_thumb_keying_video_antirepeat_and_no_prelinger_blind_trust(self) -> None:
        import numpy as np
        import torch
        from src.cinematic_polish import asset_thumb_filename
        import studio.storyboard as sb_mod
        import studio.config as studio_cfg

        spec2 = importlib.util.spec_from_file_location("m02_s84", PROJECT_ROOT / "scripts" / "02_visual_matcher.py")
        m02 = importlib.util.module_from_spec(spec2)
        sys.modules["m02_s84"] = m02
        assert spec2 and spec2.loader
        spec2.loader.exec_module(m02)

        # 1. Asset-keyed thumbnail naming (never collides across different assets)
        t1 = asset_thumb_filename("archive_6309_U_S_S_Macon.mp4", 4.0)
        t2 = asset_thumb_filename("pixabay_32052.mp4", 4.0)
        self.assertNotEqual(t1, t2)
        self.assertNotIn("beat_", t1)

        # 2. Storyboard JS sync check: zoom_out in MOTION_OPTIONS & thumb_url used
        js_text = (PROJECT_ROOT / "web" / "modules" / "storyboard.js").read_text(encoding="utf-8")
        self.assertIn('"zoom_out"', js_text)
        self.assertIn("b.thumb_url", js_text)

        # 3. Prelinger blind-trust removal & video anti-repeat
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            ep_dir = tdir / "ep01_panama_canal_locks"
            (ep_dir / "work").mkdir(parents=True)
            media_dir = tdir / "vault" / "media"
            media_dir.mkdir(parents=True)

            brief = BriefConfig(
                episode_id="ep01_panama_canal_locks",
                title="Panama Canal Locks",
                topic="Panama Canal locks engineering",
                target_duration_minutes=1.0,
                era_context="1914 Panama Canal",
                search_era_keywords=["panama", "canal", "locks"],
            )
            (ep_dir / "brief.json").write_text(brief.model_dump_json(), encoding="utf-8")
            outline = OutlineData(
                episode_id="ep01_panama_canal_locks",
                title="Panama Canal Locks",
                total_target_words=80,
                chapters=[
                    ChapterOutline(
                        chapter_number=1,
                        title="Miraflores Locks",
                        summary="Building the Panama Canal locks.",
                        target_words=80,
                        visual_keywords=["panama", "canal", "locks"],
                    )
                ],
            )
            (ep_dir / "outline.json").write_text(outline.model_dump_json(), encoding="utf-8")

            # 8 beats (40s)
            srt_blocks = [
                f"{b + 1}\n00:00:{b * 5:02d},000 --> 00:00:{(b + 1) * 5:02d},000\nPanama canal lock gate {b + 1}.\n"
                for b in range(8)
            ]
            (ep_dir / "narasi.srt").write_text("\n".join(srt_blocks), encoding="utf-8")
            (ep_dir / "vo.wav").write_bytes(b"0")

            def _vec(sim: float, orth_idx: int) -> np.ndarray:
                v = np.zeros(512, dtype=np.float32)
                v[0] = sim
                v[orth_idx] = float(np.sqrt(max(0.0, 1.0 - sim**2)))
                return v

            q_vec = _vec(1.0, 1)
            cands = []
            for k in range(6):
                fn = f"panama_img_{k}.jpg"
                Image.new("RGB", (64, 36), (30, 60, 90)).save(media_dir / fn)
                cands.append(
                    m02.CandidateItem(
                        filename=fn,
                        media_type="image",
                        keyframe_sec=0.0,
                        embedding=_vec(0.22, 2 + k),
                        meta=AssetMetadata(
                            filename=fn,
                            media_type="image",
                            title=f"Panama Canal Lock {k}",
                            source_name="Wikimedia",
                            license="Public Domain",
                            url=f"https://example.org/{fn}",
                            keywords=["panama", "canal"],
                            width=1920,
                            height=1080,
                            source_episodes=["ep01_panama_canal_locks"],
                        ),
                    )
                )

            # Noisy Prelinger video tagged with source_episodes=["ep01_panama_canal_locks"] MUST still be off-topic
            tanks_meta = AssetMetadata(
                filename="archive_0950AmericanTanksInChina.mp4",
                media_type="video",
                title="American Tanks in China 1945",
                source_name="Internet Archive (Prelinger)",
                license="Public Domain",
                url="https://archive.org/tanks.mp4",
                keywords=["tanks", "china"],
                width=1280,
                height=720,
                duration_sec=30.0,
                source_episodes=["ep01_panama_canal_locks"],
            )
            self.assertTrue(m02.is_noisy_archive_asset(tanks_meta, tanks_meta.filename))
            cands.append(
                m02.CandidateItem(
                    filename="archive_0950AmericanTanksInChina.mp4",
                    media_type="video",
                    keyframe_sec=5.0,
                    embedding=_vec(0.25, 20),  # < 0.28 off-topic threshold
                    meta=tanks_meta,
                )
            )
            # 2 valid in-topic Panama videos
            for vk in range(2):
                vfn = f"panama_transit_{vk}.mp4"
                cands.append(
                    m02.CandidateItem(
                        filename=vfn,
                        media_type="video",
                        keyframe_sec=4.0,
                        embedding=_vec(0.24 - vk * 0.01, 21 + vk),
                        meta=AssetMetadata(
                            filename=vfn,
                            media_type="video",
                            title=f"Panama Canal Transit {vk}",
                            source_name="Prelinger",
                            license="Public Domain",
                            url=f"https://archive.org/{vfn}",
                            keywords=["panama", "canal"],
                            width=1280,
                            height=720,
                            duration_sec=30.0,
                            source_episodes=["ep01_panama_canal_locks"],
                        ),
                    )
                )

            class _FakeModel:
                def encode_text(self, tokens):
                    return torch.from_numpy(np.tile(q_vec, (len(tokens), 1)))

            with (
                patch.object(m02, "get_audio_duration", return_value=40.0),
                patch.object(
                    m02,
                    "load_clip_model",
                    return_value=(_FakeModel(), None, lambda x: torch.zeros((len(x), 77), dtype=torch.long), "cpu"),
                ),
                patch.object(
                    m02,
                    "build_or_load_index",
                    return_value=(cands, {"cache_hits": len(cands), "newly_indexed": 0, "total_vectors": len(cands)}),
                ),
                patch.object(m02, "USAGE_HISTORY_PATH", tdir / "usage_history.json"),
                patch.object(m02, "VAULT_MEDIA_DIR", tdir / "media"),
                patch.object(m02, "_generate_thumbnail", return_value=None),
            ):
                m02.run(ep_dir, force=True)

            plan = VisualPlan.model_validate_json((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))
            used_names = [b.asset_filename for b in plan.beats]
            self.assertNotIn("archive_0950AmericanTanksInChina.mp4", used_names)
            # Both in-topic videos used at most once each (no repeat within 8 beats)
            vid_used = [fn for fn in used_names if fn.endswith(".mp4")]
            self.assertEqual(len(vid_used), len(set(vid_used)))
            self.assertGreaterEqual(len(vid_used), 1)

            pacing = (ep_dir / "work" / "pacing_report.txt").read_text(encoding="utf-8")
            self.assertIn("Unique Videos Used", pacing)

            # Verify get_storyboard returns asset-keyed thumb_url with ?v= cache buster
            with patch.object(studio_cfg, "PROJECT_ROOT", tdir):
                (tdir / "episodes").mkdir(parents=True, exist_ok=True)
                # Point episodes/ep01_panama_canal_locks under tdir/episodes
                ep_sub = tdir / "episodes" / "ep01_panama_canal_locks"
                ep_sub.mkdir(parents=True)
                (ep_sub / "brief.json").write_text(brief.model_dump_json(), encoding="utf-8")
                (ep_sub / "visual_plan.json").write_text(plan.model_dump_json(), encoding="utf-8")
                sb_data = sb_mod.get_storyboard("ep01_panama_canal_locks")
                b_img = next(b for b in sb_data["visual_plan"]["beats"] if b["media_type"] == "image")
                self.assertIn("?v=", b_img["thumb_url"])
                self.assertNotIn("beat_001.jpg", b_img["thumb_url"])

    def test_patch_s85_source_filter_generic_stopwords_and_unique_thumbs(self) -> None:
        import numpy as np
        import torch
        import studio.briefs as briefs_mod
        import studio.storyboard as sb_mod
        import studio.config as studio_cfg

        spec2 = importlib.util.spec_from_file_location("m02_s85", PROJECT_ROOT / "scripts" / "02_visual_matcher.py")
        m02 = importlib.util.module_from_spec(spec2)
        sys.modules["m02_s85"] = m02
        assert spec2 and spec2.loader
        spec2.loader.exec_module(m02)

        # 1. Generic stopwords excluded from topic_terms
        terms = m02.extract_topic_terms("American historical 1900s Panama Canal locks footage")
        for generic in ("american", "historical", "1900s", "footage"):
            self.assertNotIn(generic, terms)
        self.assertIn("panama", terms)
        self.assertIn("canal", terms)

        # 2. halal_mega_engineering preset defaults sources_enabled without prelinger
        preset = briefs_mod.get_preset("halal_mega_engineering")
        self.assertIsNotNone(preset)
        self.assertNotIn("prelinger", preset["sources_enabled"])
        self.assertTrue({"wikimedia", "wikimedia_video", "pexels"}.issubset(set(preset["sources_enabled"])))

        # 3. storyboard.js never falls back to beat_XXX.jpg
        js_text = (PROJECT_ROOT / "web" / "modules" / "storyboard.js").read_text(encoding="utf-8")
        self.assertNotIn("beat_${String(b.beat_index)", js_text)

        # 4. Source filter in 02_visual_matcher skips all Prelinger archive_*.mp4 + unique thumbnails per asset
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            ep_dir = tdir / "episodes" / "ep_s85"
            (ep_dir / "work").mkdir(parents=True)
            media_dir = tdir / "vault" / "media"
            media_dir.mkdir(parents=True)

            brief = BriefConfig(
                episode_id="ep_s85",
                title="Panama Canal",
                topic="Panama Canal lock engineering",
                target_duration_minutes=1.0,
                era_context="1914 Panama",
                search_era_keywords=["panama", "canal"],
                asset_sources=["wikimedia", "pixabay", "pexels"],
            )
            self.assertEqual(brief.sources_enabled, ["wikimedia", "pixabay", "pexels"])
            (ep_dir / "brief.json").write_text(brief.model_dump_json(), encoding="utf-8")
            outline = OutlineData(
                episode_id="ep_s85",
                title="Panama Canal",
                total_target_words=60,
                chapters=[
                    ChapterOutline(
                        chapter_number=1,
                        title="Canal Locks",
                        summary="Panama canal locks.",
                        target_words=40,
                        visual_keywords=["panama", "canal", "locks"],
                    )
                ],
            )
            (ep_dir / "outline.json").write_text(outline.model_dump_json(), encoding="utf-8")
            (ep_dir / "narasi.srt").write_text(
                "1\n00:00:00,000 --> 00:00:05,000\nPanama canal lock gate one.\n\n"
                "2\n00:00:05,000 --> 00:00:10,000\nPanama canal lock gate two.\n",
                encoding="utf-8",
            )
            (ep_dir / "vo.wav").write_bytes(b"0")

            # Distinct colored images for wikimedia & pixabay + prelinger video that must be skipped
            Image.new("RGB", (64, 36), (200, 30, 30)).save(media_dir / "wikimedia_17624625.jpg")
            Image.new("RGB", (64, 36), (30, 200, 30)).save(media_dir / "pixabay_3318008.jpg")

            def _vec(sim: float, orth_idx: int) -> np.ndarray:
                v = np.zeros(512, dtype=np.float32)
                v[0] = sim
                v[orth_idx] = float(np.sqrt(max(0.0, 1.0 - sim**2)))
                return v

            q_vec = _vec(1.0, 1)
            cands = [
                m02.CandidateItem(
                    filename="wikimedia_17624625.jpg",
                    media_type="image",
                    keyframe_sec=0.0,
                    embedding=_vec(0.25, 2),
                    meta=AssetMetadata(
                        filename="wikimedia_17624625.jpg",
                        media_type="image",
                        title="Panama Canal Lock Red",
                        source_name="Wikimedia Commons",
                        license="Public Domain",
                        url="https://example.org/w.jpg",
                        keywords=["panama", "canal"],
                        width=1280,
                        height=720,
                    ),
                ),
                m02.CandidateItem(
                    filename="pixabay_3318008.jpg",
                    media_type="image",
                    keyframe_sec=0.0,
                    embedding=_vec(0.24, 3),
                    meta=AssetMetadata(
                        filename="pixabay_3318008.jpg",
                        media_type="image",
                        title="Panama Canal Lock Green",
                        source_name="Pixabay",
                        license="Pixabay License",
                        url="https://example.org/p.jpg",
                        keywords=["panama", "canal"],
                        width=1280,
                        height=720,
                    ),
                ),
                m02.CandidateItem(
                    filename="archive_005675-4.mp4",
                    media_type="video",
                    keyframe_sec=4.0,
                    embedding=_vec(0.95, 4),  # super high sim, but prelinger is disabled!
                    meta=AssetMetadata(
                        filename="archive_005675-4.mp4",
                        media_type="video",
                        title="Panama Canal Archive Film",
                        source_name="Internet Archive (Prelinger)",
                        license="Public Domain",
                        url="https://archive.org/v.mp4",
                        keywords=["panama", "canal"],
                        width=1280,
                        height=720,
                        duration_sec=30.0,
                    ),
                ),
            ]

            class _FakeModel:
                def encode_text(self, tokens):
                    return torch.from_numpy(np.tile(q_vec, (len(tokens), 1)))

            with (
                patch.object(m02, "get_audio_duration", return_value=10.0),
                patch.object(
                    m02,
                    "load_clip_model",
                    return_value=(_FakeModel(), None, lambda x: torch.zeros((len(x), 77), dtype=torch.long), "cpu"),
                ),
                patch.object(
                    m02,
                    "build_or_load_index",
                    return_value=(cands, {"cache_hits": 3, "newly_indexed": 0, "total_vectors": 3}),
                ),
                patch.object(m02, "USAGE_HISTORY_PATH", tdir / "vault" / "usage_history.json"),
                patch.object(m02, "VAULT_MEDIA_DIR", media_dir),
            ):
                m02.run(ep_dir, force=True)

            plan = VisualPlan.model_validate_json((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))
            used = [b.asset_filename for b in plan.beats]
            self.assertNotIn("archive_005675-4.mp4", used)
            pacing = (ep_dir / "work" / "pacing_report.txt").read_text(encoding="utf-8")
            self.assertIn("Source-Filter Skips  : 1", pacing)

            # Remove generated thumbs to test on-demand unique thumbnail generation in get_storyboard
            for tp in (ep_dir / "work" / "thumbs").glob("*.jpg"):
                tp.unlink()
            with patch.object(studio_cfg, "PROJECT_ROOT", tdir):
                sb = sb_mod.get_storyboard("ep_s85")
                b1, b2 = sb["visual_plan"]["beats"][0], sb["visual_plan"]["beats"][1]
                self.assertNotEqual(b1["thumb_filename"], b2["thumb_filename"])
                t1_bytes = (ep_dir / "work" / "thumbs" / b1["thumb_filename"]).read_bytes()
                t2_bytes = (ep_dir / "work" / "thumbs" / b2["thumb_filename"]).read_bytes()
                self.assertNotEqual(t1_bytes, t2_bytes)


if __name__ == "__main__":
    unittest.main()
