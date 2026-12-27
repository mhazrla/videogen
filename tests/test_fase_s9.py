"""Unit and integration tests for Fase S9 (Autonomous Editorial Engine)."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import server as studio_server
import studio.briefs as briefs_mod
import studio.config as studio_cfg
import studio.packaging as pkg_mod
from src.fact_grounder import build_fact_grounding, format_fact_sheet_prompt_block
from src.pd_fetchers import fetch_dvids_assets, fetch_nasa_assets, fetch_wikimedia_videos
from src.schemas import AssetMetadata, BriefConfig, VisualBeat, VisualPlan
from src.vision_qc import (
    build_contact_sheet,
    parse_vision_qc_response,
    run_vision_qc_and_autoswap,
)


class TestFaseS9(unittest.TestCase):
    def test_fact_grounder_wikipedia_and_offline_fallback(self) -> None:
        brief = BriefConfig(
            episode_id="ep_s9_facts",
            title="Panama Canal",
            topic="Panama Canal lock engineering",
            target_duration_minutes=5.0,
            era_context="1914 Panama",
            search_era_keywords=["panama canal"],
            enable_fact_grounding=True,
        )

        def _mock_get(url, params=None, headers=None, timeout=10):
            resp = MagicMock()
            resp.raise_for_status.return_value = None
            if (params or {}).get("list") == "search":
                resp.json.return_value = {
                    "query": {"search": [{"title": "Panama Canal"}]}
                }
            else:
                resp.json.return_value = {
                    "query": {
                        "pages": {
                            "1": {
                                "title": "Panama Canal",
                                "extract": (
                                    "== Locks ==\n"
                                    "The Panama Canal opened in 1914 and lifts ships 85 feet above sea level. "
                                    "Each lock chamber is 1,000 feet long and 110 feet wide, using 52 million gallons of water per transit."
                                ),
                            }
                        }
                    }
                }
            return resp

        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            ep_dir = Path(td)
            with patch("src.fact_grounder.requests.get", side_effect=_mock_get):
                facts = build_fact_grounding(brief, ep_dir, force=True)
            self.assertTrue((ep_dir / "facts.json").exists())
            self.assertEqual(facts["sources"][0]["title"], "Panama Canal")
            self.assertTrue(any("1914" in n for n in facts["verified_numbers"]))
            self.assertTrue(any("85 feet" in n.lower() for n in facts["verified_numbers"]))
            block = format_fact_sheet_prompt_block(facts)
            self.assertIn("VERIFIED FACT SHEET", block)

            # Offline fallback must not crash
            with patch("src.fact_grounder.requests.get", side_effect=RuntimeError("offline")):
                fb = build_fact_grounding(brief, ep_dir, force=True)
            self.assertEqual(fb["sources"], [])

    def test_pd_fetchers_and_matcher_source_prefixes(self) -> None:
        spec2 = importlib.util.spec_from_file_location("m02_s9", PROJECT_ROOT / "scripts" / "02_visual_matcher.py")
        m02 = importlib.util.module_from_spec(spec2)
        sys.modules["m02_s9"] = m02
        assert spec2 and spec2.loader
        spec2.loader.exec_module(m02)

        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            media_dir = Path(td)
            # DVIDS empty key skips cleanly
            with patch.dict(os.environ, {"DVIDS_API_KEY": ""}):
                self.assertEqual(fetch_dvids_assets("dam", media_dir), [])

            # NASA mock (1 video + 1 oversized video skipped)
            def _mock_nasa_get(url, params=None, headers=None, timeout=15):
                resp = MagicMock()
                resp.raise_for_status.return_value = None
                if "images-api.nasa.gov/search" in url:
                    resp.json.return_value = {
                        "collection": {
                            "items": [
                                {
                                    "data": [{"nasa_id": "ARC-1969", "media_type": "video", "title": "Saturn V Test"}],
                                    "href": "https://images-assets.nasa.gov/video/ARC-1969/collection.json",
                                },
                                {
                                    "data": [{"nasa_id": "ARC-BIG", "media_type": "video", "title": "Too Big"}],
                                    "href": "https://images-assets.nasa.gov/video/ARC-BIG/collection.json",
                                },
                            ]
                        }
                    }
                else:
                    resp.json.return_value = [f"https://images-assets.nasa.gov/{'ARC-BIG' if 'ARC-BIG' in url else 'ARC-1969'}~medium.mp4"]
                return resp

            def _mock_head(url, headers=None, timeout=10, allow_redirects=True):
                r = MagicMock()
                r.headers = {"Content-Length": str(60 * 1024 * 1024) if "ARC-BIG" in url else str(2 * 1024 * 1024)}
                return r

            def _mock_dl(url, dest, timeout=60):
                dest.write_bytes(b"0" * 10000)

            with (
                patch("src.pd_fetchers.requests.get", side_effect=_mock_nasa_get),
                patch("src.pd_fetchers.requests.head", side_effect=_mock_head),
                patch("src.pd_fetchers.download_file", side_effect=_mock_dl),
                patch("src.pd_fetchers.time.sleep", return_value=None),
            ):
                nasa_saved = fetch_nasa_assets("Saturn V", media_dir, limit=3, max_mb=45.0, force=True)
            self.assertEqual(len(nasa_saved), 1)
            self.assertEqual(nasa_saved[0].name, "nasa_ARC-1969.mp4")

            # Wikimedia video mock (.webm -> converted to .mp4)
            def _mock_wiki_get(url, params=None, headers=None, timeout=15):
                resp = MagicMock()
                resp.raise_for_status.return_value = None
                resp.json.return_value = {
                    "query": {
                        "pages": {
                            "99": {
                                "pageid": 99,
                                "title": "File:Panama_Lock_Gate.webm",
                                "imageinfo": [
                                    {
                                        "url": "https://upload.wikimedia.org/Panama_Lock_Gate.webm",
                                        "size": 2_000_000,
                                        "descriptionurl": "https://commons.wikimedia.org/wiki/File:Panama_Lock_Gate.webm",
                                        "extmetadata": {
                                            "LicenseShortName": {"value": "Public domain"},
                                            "Artist": {"value": "USACE"},
                                        },
                                    }
                                ],
                            }
                        }
                    }
                }
                return resp

            def _mock_convert(src_p: Path, dst_p: Path) -> bool:
                dst_p.write_bytes(b"mp4data" * 1000)
                return True

            with (
                patch("src.pd_fetchers.requests.get", side_effect=_mock_wiki_get),
                patch("src.pd_fetchers.download_file", side_effect=_mock_dl),
                patch("src.pd_fetchers._convert_video_to_mp4", side_effect=_mock_convert),
                patch("src.pd_fetchers.time.sleep", return_value=None),
            ):
                wiki_saved = fetch_wikimedia_videos("Panama lock", media_dir, limit=2, force=True)
            self.assertEqual(len(wiki_saved), 1)
            self.assertTrue(wiki_saved[0].name.startswith("wikivid_"))

            # Verify infer_asset_source recognizes new prefixes
            nasa_meta = AssetMetadata.model_validate_json((media_dir / "nasa_ARC-1969.meta.json").read_text(encoding="utf-8"))
            wiki_meta = AssetMetadata.model_validate_json((media_dir / f"{wiki_saved[0].stem}.meta.json").read_text(encoding="utf-8"))
            self.assertEqual(m02.infer_asset_source(nasa_meta, nasa_saved[0].name), "nasa")
            self.assertEqual(m02.infer_asset_source(wiki_meta, wiki_saved[0].name), "wikimedia_video")

    def test_vision_qc_contact_sheet_autoswap_and_fallback(self) -> None:
        # 1. Contact sheet 3x2 assembly (6 cells x 640x360 = 1920x720)
        thumbs = [(i, Image.new("RGB", (320, 180), (30 * i, 50, 80))) for i in range(1, 7)]
        sheet_bytes = build_contact_sheet(thumbs)
        with Image.open(io.BytesIO(sheet_bytes)) as sheet_im:
            self.assertEqual(sheet_im.size, (1920, 720))

        # 2. JSON response parsing
        parsed = parse_vision_qc_response('```json\n[{"beat_index": 1, "status": "fail", "reason": "person visible", "issue_type": "human_detected"}]\n```')
        self.assertEqual(parsed[0]["status"], "fail")

        # 3. Auto-swap end-to-end with mocked Gemini Vision caller
        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            vault_dir = tdir / "vault" / "media"
            ep_dir = tdir / "episodes" / "ep_vqc"
            vault_dir.mkdir(parents=True)
            (ep_dir / "work").mkdir(parents=True)

            for fn, col in (("bad_human.jpg", (200, 50, 50)), ("good_dam.jpg", (50, 150, 200)), ("good_gate.jpg", (60, 180, 90))):
                Image.new("RGB", (64, 36), col).save(vault_dir / fn)
                (vault_dir / f"{Path(fn).stem}.meta.json").write_text(
                    AssetMetadata(
                        filename=fn,
                        media_type="image",
                        title=fn,
                        source_name="Wikimedia",
                        license="Public Domain",
                        url=f"https://example.org/{fn}",
                    ).model_dump_json(),
                    encoding="utf-8",
                )

            brief = BriefConfig(
                episode_id="ep_vqc",
                title="Dam",
                topic="Concrete dam engineering",
                target_duration_minutes=1.0,
                era_context="1930s",
                search_era_keywords=["dam"],
                visual_guardrail_mode="objects_only",
                sources_enabled=["wikimedia", "wikimedia_video", "pixabay", "pexels"],
                enable_vision_qc=True,
                vision_qc_max_retries=1,
            )
            plan = VisualPlan(
                episode_id="ep_vqc",
                total_duration_sec=10.0,
                beats=[
                    VisualBeat(
                        beat_index=1,
                        start_sec=0.0,
                        end_sec=5.0,
                        duration_sec=5.0,
                        narration_text="Concrete spillways held back the river.",
                        asset_filename="bad_human.jpg",
                        media_type="image",
                        similarity_score=0.25,
                        candidate_backups=["good_dam.jpg"],
                    ),
                    VisualBeat(
                        beat_index=2,
                        start_sec=5.0,
                        end_sec=10.0,
                        duration_sec=5.0,
                        narration_text="Steel intake gates controlled the flow.",
                        asset_filename="good_gate.jpg",
                        media_type="image",
                        similarity_score=0.27,
                        candidate_backups=[],
                    ),
                ],
            )

            call_count = {"n": 0}

            def _mock_vision(prompt: str, img_bytes: bytes) -> str:
                call_count["n"] += 1
                if call_count["n"] == 1:
                    return json.dumps([
                        {"beat_index": 1, "status": "fail", "reason": "worker visible", "issue_type": "human_detected"},
                        {"beat_index": 2, "status": "pass", "reason": "clean", "issue_type": "ok"},
                    ])
                return json.dumps([{"beat_index": 1, "status": "pass", "reason": "clean dam", "issue_type": "ok"}])

            report = run_vision_qc_and_autoswap(plan, brief, vault_dir, ep_dir, vision_caller=_mock_vision)
            self.assertEqual(call_count["n"], 2)  # initial batch + retry verification
            self.assertEqual(report["checked"], 2)
            self.assertEqual(report["flagged"], 1)
            self.assertEqual(report["auto_swapped"], 1)
            self.assertEqual(plan.beats[0].asset_filename, "good_dam.jpg")
            self.assertEqual(plan.beats[0].vision_qc_status, "auto_swapped")
            self.assertIn("re-verified", plan.beats[0].vision_qc_note)
            self.assertEqual(plan.beats[1].vision_qc_status, "pass")
            self.assertTrue((ep_dir / "work" / "vision_qc_report.json").exists())

            # Safe fallback on API failure
            def _failing_vision(prompt: str, img_bytes: bytes) -> str:
                raise RuntimeError("429 quota exceeded")

            fb_report = run_vision_qc_and_autoswap(plan, brief, vault_dir, ep_dir, vision_caller=_failing_vision)
            self.assertEqual(fb_report["checked"], 0)

    def test_presets_packaging_flask_and_backward_compat(self) -> None:
        p_eng = briefs_mod.get_preset("halal_mega_engineering")
        self.assertIsNotNone(p_eng)
        self.assertTrue(p_eng["enable_fact_grounding"])
        self.assertTrue(p_eng["enable_vision_qc"])
        self.assertIn("wikimedia", p_eng["sources_enabled"])
        self.assertIn("wikimedia_video", p_eng["sources_enabled"])

        # Backward compatibility of ep00..ep05
        for ep in ("ep00_smoke_test", "ep01_e2e_test", "ep02_shorts_test", "ep03_gemini_tts_test", "ep04_halal_guardrail_test", "ep05_zero_capcut_test"):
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
            self.assertFalse(b.enable_fact_grounding)
            self.assertFalse(b.enable_vision_qc)

        # Flask endpoints check
        app = studio_server.create_app()
        client = app.test_client()
        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ep_dir = tmp / "episodes" / "ep_fixture_s9"
            ep_dir.mkdir(parents=True)
            fix_dir = PROJECT_ROOT / "tests" / "fixtures" / "sample_short"
            for fname in ("brief.json", "visual_plan.json"):
                shutil.copy(fix_dir / fname, ep_dir / fname)
            with patch.object(cfg, "PROJECT_ROOT", tmp):
                r = client.get("/api/storyboard/ep_fixture_s9")
                self.assertEqual(r.status_code, 200)
                self.assertIn("vision_qc_report", r.get_json())

        # Packaging checklist includes Fact Grounding & Vision QC when enabled
        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            ep_dir = tdir / "episodes" / "ep_pkg_s9"
            (ep_dir / "work").mkdir(parents=True)
            (ep_dir / "facts.json").write_text("{}", encoding="utf-8")
            (ep_dir / "work" / "vision_qc_report.json").write_text(
                json.dumps({"checked": 5, "flagged": 1, "auto_swapped": 1}), encoding="utf-8"
            )
            brief = BriefConfig(
                episode_id="ep_pkg_s9",
                title="T",
                topic="Engineering test",
                target_duration_minutes=1.0,
                era_context="1960s",
                search_era_keywords=["dam"],
                enable_fact_grounding=True,
                enable_vision_qc=True,
            )
            plan = VisualPlan(
                episode_id="ep_pkg_s9",
                total_duration_sec=5.0,
                beats=[
                    VisualBeat(
                        beat_index=1,
                        start_sec=0.0,
                        end_sec=5.0,
                        duration_sec=5.0,
                        narration_text="Dam.",
                        asset_filename="nasa_1.jpg",
                        media_type="image",
                        similarity_score=0.3,
                    )
                ],
            )
            with patch.object(studio_cfg, "PROJECT_ROOT", tdir):
                checks = pkg_mod.build_compliance_checklist(ep_dir, brief, plan, [])
            items = {c["item"]: c["status"] for c in checks}
            self.assertEqual(items.get("Fact Grounding (facts.json)"), "PASS")
            self.assertEqual(items.get("Vision QC Auto-Swap"), "PASS")

    def test_gemini_pool_generate_vision_direct_and_cooldown(self) -> None:
        from studio.gemini_pool import GeminiKeyPool

        pool = GeminiKeyPool()
        fake_keys = [
            {"id": "k1", "label": "K1", "api_key": "AIzaFake1"},
            {"id": "k2", "label": "K2", "api_key": "AIzaFake2"},
        ]
        fake_settings = {
            "routing_mode": "priority_failover",
            "primary_model": "gemini-2.5-flash",
            "fallback_models": ["gemini-2.5-flash-lite"],
            "cooldown_seconds": 60,
        }

        class _FakeModels:
            def __init__(self, api_key: str) -> None:
                self.api_key = api_key

            def generate_content(self, model: str, contents, config):
                if self.api_key == "AIzaFake1":
                    raise RuntimeError("429 RESOURCE_EXHAUSTED: quota limit")
                resp = MagicMock()
                resp.text = '```json\n[{"beat_index": 1, "status": "pass", "reason": "ok", "issue_type": "ok"}]\n```'
                return resp

        class _FakeClient:
            def __init__(self, api_key: str) -> None:
                self.models = _FakeModels(api_key)

        with (
            patch("studio.gemini_pool.get_raw_enabled_keys", return_value=fake_keys),
            patch("studio.gemini_pool.load_settings", return_value=fake_settings),
            patch("studio.gemini_pool.genai.Client", side_effect=lambda api_key, **kwargs: _FakeClient(api_key)),
        ):
            out = pool.generate_vision(
                prompt="Audit contact sheet",
                image_bytes=b"\xff\xd8\xff\xe0testjpeg",
                json_mode=True,
            )

        self.assertFalse(out.startswith("```"))
        parsed = parse_vision_qc_response(out)
        self.assertEqual(parsed[0]["beat_index"], 1)
        self.assertEqual(parsed[0]["status"], "pass")
        self.assertIn("k1", pool._cooldown_until)

    def test_patch_s92_persistent_blacklist_antirepeat_and_post_qc_metrics(self) -> None:
        import numpy as np
        import torch

        spec2 = importlib.util.spec_from_file_location("m02_s92", PROJECT_ROOT / "scripts" / "02_visual_matcher.py")
        m02 = importlib.util.module_from_spec(spec2)
        sys.modules["m02_s92"] = m02
        assert spec2 and spec2.loader
        spec2.loader.exec_module(m02)

        from src.schemas import ChapterOutline, OutlineData
        from src.visual_guardrail import GuardrailDecision

        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            vault_dir = tdir / "vault" / "media"
            ep_dir = tdir / "episodes" / "ep_s92"
            vault_dir.mkdir(parents=True)
            (ep_dir / "work").mkdir(parents=True)

            # Create 4 photos + 1 video (which will fail Vision QC with human_detected and swap to unused photo)
            def _vec(sim: float, orth_idx: int) -> np.ndarray:
                v = np.zeros(512, dtype=np.float32)
                v[0] = sim
                v[orth_idx] = float(np.sqrt(max(0.0, 1.0 - sim**2)))
                return v

            q_vec = _vec(1.0, 1)
            cands = []
            for k, fn in enumerate(("dam_vid_bad.mp4", "dam_img_1.jpg", "dam_img_2.jpg", "dam_img_3.jpg", "dam_img_4.jpg")):
                is_vid = fn.endswith(".mp4")
                if not is_vid:
                    Image.new("RGB", (64, 36), (40 + k * 20, 80, 120)).save(vault_dir / fn)
                else:
                    (vault_dir / fn).write_bytes(b"vid")
                meta = AssetMetadata(
                    filename=fn,
                    media_type="video" if is_vid else "image",
                    title=f"Panama Dam {k}",
                    source_name="Wikimedia",
                    license="Public Domain",
                    url=f"https://example.org/{fn}",
                    keywords=["dam", "concrete"],
                    width=1280,
                    height=720,
                    duration_sec=20.0 if is_vid else None,
                )
                (vault_dir / f"{Path(fn).stem}.meta.json").write_text(meta.model_dump_json(), encoding="utf-8")
                cands.append(
                    m02.CandidateItem(
                        filename=fn,
                        media_type=meta.media_type,
                        keyframe_sec=2.0 if is_vid else 0.0,
                        embedding=_vec(0.35 if is_vid else (0.30 - k * 0.01), 2 + k),
                        meta=meta,
                    )
                )

            brief = BriefConfig(
                episode_id="ep_s92",
                title="Concrete Dam",
                topic="Concrete dam engineering",
                target_duration_minutes=1.0,
                era_context="1930s engineering",
                search_era_keywords=["dam", "concrete"],
                visual_guardrail_mode="objects_only",
                sources_enabled=["wikimedia", "wikimedia_video", "pixabay", "pexels"],
                enable_vision_qc=True,
                vision_qc_max_retries=1,
            )
            (ep_dir / "brief.json").write_text(brief.model_dump_json(), encoding="utf-8")
            outline = OutlineData(
                episode_id="ep_s92",
                title="Concrete Dam",
                total_target_words=60,
                chapters=[
                    ChapterOutline(
                        chapter_number=1,
                        title="Spillway",
                        summary="Building the dam.",
                        target_words=60,
                        visual_keywords=["dam", "concrete", "spillway"],
                    )
                ],
            )
            (ep_dir / "outline.json").write_text(outline.model_dump_json(), encoding="utf-8")
            (ep_dir / "narasi.srt").write_text(
                "1\n00:00:00,000 --> 00:00:05,000\nDam spillway concrete one.\n\n"
                "2\n00:00:05,000 --> 00:00:10,000\nDam spillway concrete two.\n",
                encoding="utf-8",
            )
            (ep_dir / "vo.wav").write_bytes(b"0")

            class _FakeModel:
                def encode_text(self, tokens):
                    return torch.from_numpy(np.tile(q_vec, (len(tokens), 1)))

            def _mock_vqc(plan_in, brief_in, vdir, edir):
                # Beat 1 has dam_vid_bad.mp4 -> fail with human_detected -> swaps to unused dam_img_3.jpg
                return run_vision_qc_and_autoswap(
                    plan_in,
                    brief_in,
                    vdir,
                    edir,
                    vision_caller=lambda prompt, sheet: (
                        json.dumps([
                            {"beat_index": 1, "status": "fail", "reason": "worker visible", "issue_type": "human_detected"},
                            {"beat_index": 2, "status": "pass", "reason": "ok", "issue_type": "ok"},
                        ])
                        if "#02" in prompt
                        else json.dumps([{"beat_index": 1, "status": "pass", "reason": "clean", "issue_type": "ok"}])
                    ),
                )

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
                    return_value=(cands, {"cache_hits": len(cands), "newly_indexed": 0, "total_vectors": len(cands)}),
                ),
                patch.object(m02, "USAGE_HISTORY_PATH", tdir / "usage_history.json"),
                patch.object(m02, "VAULT_MEDIA_DIR", vault_dir),
                patch.object(m02, "run_vision_qc_and_autoswap", side_effect=_mock_vqc),
                patch.object(m02, "evaluate_asset", return_value=GuardrailDecision(is_blocked=False, reason="ok", matched_rule="none", score=0.0)),
                patch.object(m02, "_generate_thumbnail", return_value=None),
            ):
                m02.run(ep_dir, force=True)

            # 1. Persistent flag saved to dam_vid_bad.meta.json
            bad_meta = AssetMetadata.model_validate_json((vault_dir / "dam_vid_bad.meta.json").read_text(encoding="utf-8"))
            self.assertTrue(bad_meta.vision_has_human)
            self.assertIn("human_detected", bad_meta.vision_flags)

            # 2. Post-QC pacing_report metrics are consistent (Unique Photos <= Photo Beats, Unique Videos <= Video Beats)
            pacing = (ep_dir / "work" / "pacing_report.txt").read_text(encoding="utf-8")
            self.assertIn("Photo Beats          : 2", pacing)
            self.assertIn("Video Beats          : 0", pacing)
            self.assertIn("Unique Photos Used   : 2", pacing)
            self.assertIn("Unique Videos Used   : 0", pacing)

            # 3. Re-running 02 with objects_only skips dam_vid_bad.mp4 via Persistent Vision Blacklist
            cands[0].meta = bad_meta
            brief.enable_vision_qc = False
            (ep_dir / "brief.json").write_text(brief.model_dump_json(), encoding="utf-8")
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
                    return_value=(cands, {"cache_hits": len(cands), "newly_indexed": 0, "total_vectors": len(cands)}),
                ),
                patch.object(m02, "USAGE_HISTORY_PATH", tdir / "usage_history.json"),
                patch.object(m02, "VAULT_MEDIA_DIR", vault_dir),
                patch.object(m02, "evaluate_asset", return_value=GuardrailDecision(is_blocked=False, reason="ok", matched_rule="none", score=0.0)),
                patch.object(m02, "_generate_thumbnail", return_value=None),
            ):
                m02.run(ep_dir, force=True)

            plan2 = VisualPlan.model_validate_json((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))
            self.assertNotIn("dam_vid_bad.mp4", [b.asset_filename for b in plan2.beats])
            pacing2 = (ep_dir / "work" / "pacing_report.txt").read_text(encoding="utf-8")
            self.assertIn("Guardrail Skips      : 1", pacing2)

    def test_patch_s93_chapter_alignment_title_card_and_vo_pause(self) -> None:
        spec0b = importlib.util.spec_from_file_location("m00b_s93", PROJECT_ROOT / "scripts" / "00b_generate_vo.py")
        m00b = importlib.util.module_from_spec(spec0b)
        sys.modules["m00b_s93"] = m00b
        assert spec0b and spec0b.loader
        spec0b.loader.exec_module(m00b)
        self.assertGreaterEqual(m00b.CHAPTER_PAUSE_SEC, 1.8)

        spec2 = importlib.util.spec_from_file_location("m02_s93", PROJECT_ROOT / "scripts" / "02_visual_matcher.py")
        m02 = importlib.util.module_from_spec(spec2)
        sys.modules["m02_s93"] = m02
        assert spec2 and spec2.loader
        spec2.loader.exec_module(m02)

        from src.schemas import ChapterOutline, OutlineData
        from src.cinematic_polish import extract_stat_callouts

        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            ep_dir = Path(td)
            (ep_dir / "narasi.txt").write_text(
                "Opening sentence of chapter one.\n\n\n"
                "Miraflores locks lifted massive ships eighty feet above sea level.",
                encoding="utf-8",
            )
            outline = OutlineData(
                episode_id="ep_align",
                title="Canal",
                total_target_words=60,
                chapters=[
                    ChapterOutline(chapter_number=1, title="Intro", summary="Intro chapter.", target_words=20, visual_keywords=["a", "b", "c"]),
                    ChapterOutline(chapter_number=2, title="Miraflores", summary="Locks chapter.", target_words=40, visual_keywords=["d", "e", "f"]),
                ],
            )
            # Even though Ch1 is short by word count, Ch2 text actually starts at t=25.0s in SRT
            beats_raw = [
                (0.0, 12.0, "Opening sentence of chapter one."),
                (12.0, 25.0, "Still chapter one narration."),
                (25.0, 35.0, "Miraflores locks lifted massive ships eighty feet above sea level."),
            ]
            bounds = m02.compute_chapter_boundaries(ep_dir, outline, 35.0, beats_raw=beats_raw)
            self.assertEqual(bounds[1][0], 2)
            self.assertAlmostEqual(bounds[1][2], 25.0, places=3)

        # Verify 2.7s title card in 03_compose_beats and stat callout offset >= 2.9s
        compose_src = (PROJECT_ROOT / "scripts" / "03_compose_beats.py").read_text(encoding="utf-8")
        self.assertIn("2.7 * FPS", compose_src)
        self.assertIn("between(t,0,2.7)", compose_src)
        stats = extract_stat_callouts(
            [
                VisualBeat(
                    beat_index=1,
                    start_sec=0.0,
                    end_sec=6.0,
                    duration_sec=6.0,
                    narration_text="The locks lifted ships 85 feet high.",
                    is_chapter_start=True,
                    asset_filename="a.jpg",
                    media_type="image",
                    similarity_score=0.3,
                )
            ],
            chapter_transition_style="clean_title_card",
        )
        self.assertGreaterEqual(stats[1]["start_offset_s"], 2.9)

    def test_patch_s93_vision_qc_3x2_geo_prompt_and_strict_retry_swap(self) -> None:
        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            vault_dir = tdir / "vault" / "media"
            ep_dir = tdir / "episodes" / "ep_s93_vqc"
            vault_dir.mkdir(parents=True)
            (ep_dir / "work").mkdir(parents=True)

            for fn in ("bad_venice.jpg", "bad_retry_human.jpg", "clean_panama.jpg"):
                Image.new("RGB", (64, 36), (50, 100, 150)).save(vault_dir / fn)
                (vault_dir / f"{Path(fn).stem}.meta.json").write_text(
                    AssetMetadata(
                        filename=fn,
                        media_type="image",
                        title=fn,
                        source_name="Wikimedia",
                        license="Public Domain",
                        url=f"https://example.org/{fn}",
                    ).model_dump_json(),
                    encoding="utf-8",
                )

            brief = BriefConfig(
                episode_id="ep_s93_vqc",
                title="Panama Canal",
                topic="Panama Canal lock engineering",
                target_duration_minutes=1.0,
                era_context="1914 tropical Panama",
                search_era_keywords=["panama canal"],
                visual_guardrail_mode="objects_only",
                enable_vision_qc=True,
                vision_qc_max_retries=1,
            )
            plan = VisualPlan(
                episode_id="ep_s93_vqc",
                total_duration_sec=5.0,
                beats=[
                    VisualBeat(
                        beat_index=1,
                        start_sec=0.0,
                        end_sec=5.0,
                        duration_sec=5.0,
                        narration_text="Panama locks lifted ships.",
                        asset_filename="bad_venice.jpg",
                        media_type="image",
                        similarity_score=0.25,
                        candidate_backups=["bad_retry_human.jpg", "clean_panama.jpg"],
                    )
                ],
            )

            seen_prompts: list[str] = []

            def _mock_vision(prompt: str, img_bytes: bytes) -> str:
                seen_prompts.append(prompt)
                if len(seen_prompts) == 1:
                    return json.dumps([
                        {"beat_index": 1, "status": "fail", "reason": "Venice tourist canal", "issue_type": "off_topic"}
                    ])
                # Retry pass catches bad_retry_human.jpg -> must blacklist & swap to clean_panama.jpg!
                return json.dumps([
                    {"beat_index": 1, "status": "fail", "reason": "person visible", "issue_type": "human_detected"}
                ])

            report = run_vision_qc_and_autoswap(plan, brief, vault_dir, ep_dir, vision_caller=_mock_vision)
            self.assertIn("1914 tropical Panama", seen_prompts[0])
            self.assertIn("Venice/Amsterdam", seen_prompts[0])
            self.assertEqual(plan.beats[0].asset_filename, "clean_panama.jpg")
            self.assertNotIn(plan.beats[0].asset_filename, report["session_blacklisted"])
            self.assertIn("bad_retry_human.jpg", report["session_blacklisted"])

    def test_patch_s93_wikimedia_video_429_and_preserve_meta_json(self) -> None:
        from src.fetchers.base import save_metadata
        from src.pd_fetchers import WikimediaRateLimitError

        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            media_dir = Path(td)
            img_p = media_dir / "wikimedia_test.jpg"
            img_p.write_bytes(b"img")

            # Existing .meta.json has persistent vision flags + ep_old
            save_metadata(
                img_p,
                AssetMetadata(
                    filename="wikimedia_test.jpg",
                    media_type="image",
                    title="Old",
                    source_name="Wikimedia",
                    license="Public Domain",
                    url="https://example.org/1.jpg",
                    vision_flags=["human_detected"],
                    vision_has_human=True,
                    source_episodes=["ep_old"],
                ),
            )
            # Re-saving metadata (simulating 01a --force) MUST preserve vision_has_human & union source_episodes
            save_metadata(
                img_p,
                AssetMetadata(
                    filename="wikimedia_test.jpg",
                    media_type="image",
                    title="Refetched",
                    source_name="Wikimedia",
                    license="Public Domain",
                    url="https://example.org/1.jpg",
                    source_episodes=["ep_new"],
                ),
            )
            merged = AssetMetadata.model_validate_json((media_dir / "wikimedia_test.meta.json").read_text(encoding="utf-8"))
            self.assertTrue(merged.vision_has_human)
            self.assertIn("human_detected", merged.vision_flags)
            self.assertEqual(set(merged.source_episodes), {"ep_old", "ep_new"})

            # HTTP 429 Retry-After handling
            resp_429 = MagicMock()
            resp_429.status_code = 429
            resp_429.headers = {"Retry-After": "3"}
            sleep_calls: list[float] = []
            with (
                patch("src.pd_fetchers.requests.get", return_value=resp_429),
                patch("src.pd_fetchers.time.sleep", side_effect=lambda s: sleep_calls.append(s)),
            ):
                with self.assertRaises(WikimediaRateLimitError):
                    fetch_wikimedia_videos("panama", media_dir)
            self.assertIn(3.0, sleep_calls)

    def test_patch_s93_mp4_thumbnail_ffmpeg_and_qc_status(self) -> None:
        import subprocess
        import studio.storyboard as sb_mod

        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            ep_dir = tdir / "episodes" / "ep_mp4_thumb"
            vault_dir = tdir / "vault" / "media"
            (ep_dir / "work").mkdir(parents=True)
            vault_dir.mkdir(parents=True)

            mp4_path = vault_dir / "nasa_test.mp4"
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=blue:s=320x180:d=1.5", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(mp4_path)],
                capture_output=True,
                check=True,
            )
            brief = BriefConfig(
                episode_id="ep_mp4_thumb",
                title="Test",
                topic="NASA rocket test",
                target_duration_minutes=1.0,
                era_context="1969",
                search_era_keywords=["rocket"],
            )
            (ep_dir / "brief.json").write_text(brief.model_dump_json(), encoding="utf-8")
            plan = VisualPlan(
                episode_id="ep_mp4_thumb",
                total_duration_sec=3.0,
                beats=[
                    VisualBeat(
                        beat_index=1,
                        start_sec=0.0,
                        end_sec=3.0,
                        duration_sec=3.0,
                        narration_text="Rocket ignition.",
                        asset_filename="nasa_test.mp4",
                        media_type="video",
                        similarity_score=0.3,
                        clip_start_sec=0.5,
                        vision_qc_status="auto_swapped",
                        vision_qc_note="Swapped from bad.jpg",
                    )
                ],
            )
            (ep_dir / "visual_plan.json").write_text(plan.model_dump_json(), encoding="utf-8")

            with (
                patch.object(studio_cfg, "PROJECT_ROOT", tdir),
                patch.object(studio_server, "STUDIO_ROOT", tdir),
            ):
                app = studio_server.create_app()
                client = app.test_client()
                r_sb = client.get("/api/storyboard/ep_mp4_thumb")
                self.assertEqual(r_sb.status_code, 200)
                b0 = r_sb.get_json()["visual_plan"]["beats"][0]
                self.assertEqual(b0["vision_qc_status"], "auto_swapped")
                self.assertTrue(b0["thumb_url"].startswith("/api/media/episode/ep_mp4_thumb/work/thumbs/"))

                thumb_url_no_q = b0["thumb_url"].split("?")[0]
                r_img = client.get(thumb_url_no_q)
                try:
                    self.assertEqual(r_img.status_code, 200)
                    self.assertEqual(r_img.mimetype, "image/jpeg")
                    self.assertGreater(len(r_img.data), 500)
                finally:
                    r_img.close()
                    r_sb.close()


# --- PATCH S9.4: Exact Chapter Beat Split & TTS Chapter Timestamp Lock -------------------

_S94_NARASI = (
    "The mechanics required no fuel and no external power. Turning the raw topography of Panama "
    "into a self-operating engine of global commerce.\n\n\n"
    "With the Chagres River harnessed behind the Gatun Dam, the final barrier remains. "
    "By harnessing Archimedes alongside industrial metallurgy, the builders of the canal ensured "
    "that thirty million pounds of steel could move with the touch of a single switch.\n\n\n"
    "Unmoored from the ocean tides, a fifty-thousand-ton steel freighter enters the first chamber "
    "of the Gatun locks."
)

# Mirrors ep01_panama_canal_locks: ch2 opens at a cue boundary with the "Shagers" typo,
# ch3 opens in the MIDDLE of cue 9 ("a single switch. Unmoored from the ocean tides,").
_S94_SRT = (
    "1\n00:00:00,000 --> 00:00:04,200\nThe mechanics required no fuel and no external power.\n\n"
    "2\n00:00:04,200 --> 00:00:06,000\nTurning the raw topography of Panama into a\n\n"
    "3\n00:00:06,000 --> 00:00:07,500\nself-operating engine of global commerce.\n\n"
    "4\n00:00:09,500 --> 00:00:12,000\nWith the Shagers River harnessed behind the\n\n"
    "5\n00:00:12,000 --> 00:00:15,000\nGatun Dam, the final barrier remains.\n\n"
    "6\n00:00:15,000 --> 00:00:18,000\nBy harnessing Archimedes alongside industrial metallurgy,\n\n"
    "7\n00:00:18,000 --> 00:00:21,000\nthe builders of the canal ensured that 30 million pounds\n\n"
    "8\n00:00:21,000 --> 00:00:24,000\nof steel could move with the touch of\n\n"
    "9\n00:00:24,000 --> 00:00:28,060\na single switch. Unmoored from the ocean tides,\n\n"
    "10\n00:00:28,340 --> 00:00:31,480\na 50,000-ton steel freighter enters the first chamber\n\n"
    "11\n00:00:31,480 --> 00:00:34,000\nof the Gatun locks.\n"
)
_S94_TOTAL = 34.5
# "a single switch. Unmoored from the ocean tides," -> "Unmoored" at char 17 of 47
_S94_UNMOORED_T = round(24.0 + (28.06 - 24.0) * 17 / 47, 3)


def _load_script_module(alias: str, filename: str):
    spec = importlib.util.spec_from_file_location(alias, PROJECT_ROOT / "scripts" / filename)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def _s94_outline():
    from src.schemas import ChapterOutline, OutlineData

    return OutlineData(
        episode_id="ep_s94",
        title="Canal",
        total_target_words=120,
        chapters=[
            ChapterOutline(chapter_number=1, title="Lake", summary="Chapter summary.", target_words=40, visual_keywords=["a", "b", "c"]),
            ChapterOutline(chapter_number=2, title="Gates", summary="Chapter summary.", target_words=40, visual_keywords=["d", "e", "f"]),
            ChapterOutline(chapter_number=3, title="Mules", summary="Chapter summary.", target_words=40, visual_keywords=["g", "h", "i"]),
        ],
    )


def _s94_episode(td: str) -> Path:
    ep_dir = Path(td)
    (ep_dir / "work").mkdir(parents=True, exist_ok=True)
    (ep_dir / "narasi.txt").write_text(_S94_NARASI, encoding="utf-8")
    (ep_dir / "narasi.srt").write_text(_S94_SRT, encoding="utf-8")
    return ep_dir


class TestPatchS94ExactChapterSplit(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.m02 = _load_script_module("m02_s94", "02_visual_matcher.py")

    def test_ep01_mid_cue_chapter_opening_is_split_cleanly(self) -> None:
        m02 = self.m02
        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            ep_dir = _s94_episode(td)
            srt = ep_dir / "narasi.srt"

            # Backward compatibility: without chapter info the legacy grouping is untouched
            # and reproduces the ep01 bug (tail of ch k + opening of ch k+1 in one beat).
            legacy = m02.segment_srt_into_beats(srt, _S94_TOTAL)
            self.assertTrue(any("a single switch. Unmoored" in t for _, _, t in legacy))
            self.assertTrue(any("commerce. With the Shagers" in t for _, _, t in legacy))

            chapters = m02.load_raw_chapters(ep_dir)
            beats, ch_starts = m02.segment_srt_into_beats_with_chapters(srt, _S94_TOTAL, chapter_texts=chapters)
            texts = [t for _, _, t in beats]

            # Never mix the end of chapter k with the start of chapter k+1
            for t in texts:
                self.assertFalse("switch" in t and "Unmoored" in t, t)
                self.assertFalse("commerce" in t and "Shagers" in t, t)

            # Mid-cue split: tail stays in ch2, ch3 beat starts exactly at "Unmoored..."
            ch3_idx = next(i for i, t in enumerate(texts) if t.startswith("Unmoored from the ocean tides"))
            self.assertTrue(texts[ch3_idx - 1].endswith("a single switch."), texts[ch3_idx - 1])
            self.assertAlmostEqual(beats[ch3_idx][0], _S94_UNMOORED_T, places=3)
            self.assertAlmostEqual(beats[ch3_idx - 1][1], _S94_UNMOORED_T, places=3)
            self.assertGreater(beats[ch3_idx][0], 24.0)  # shifted past the cue start (24.0s)

            # Cue-boundary split with transcription typo ("Shagers" vs "Chagres")
            ch2_idx = next(i for i, t in enumerate(texts) if t.startswith("With the Shagers River"))
            self.assertTrue(texts[ch2_idx - 1].endswith("global commerce."))
            self.assertAlmostEqual(beats[ch2_idx][0], 9.5, places=3)

            self.assertEqual(ch_starts, {0: 0.0, 1: 9.5, 2: _S94_UNMOORED_T})

            # Contiguity and no unnaturally short beats
            self.assertEqual(beats[0][0], 0.0)
            self.assertAlmostEqual(beats[-1][1], _S94_TOTAL, places=3)
            for (_, e1, _), (s2, _, _) in zip(beats, beats[1:]):
                self.assertAlmostEqual(e1, s2, places=3)
            self.assertGreaterEqual(min(e - s for s, e, _ in beats), 1.2)

            # Chapter bounds + is_chapter_start flags land exactly on the split beats
            bounds = m02.compute_chapter_boundaries(
                ep_dir,
                _s94_outline(),
                _S94_TOTAL,
                beats_raw=beats,
                chapter_start_times=[ch_starts[i] for i in range(3)],
            )
            self.assertAlmostEqual(bounds[1][2], 9.5, places=3)
            self.assertAlmostEqual(bounds[2][2], _S94_UNMOORED_T, places=3)
            flags = m02.assign_beat_chapters(beats, bounds)
            self.assertEqual([i for i, f in enumerate(flags) if f[2]], [0, ch2_idx, ch3_idx])
            self.assertEqual(flags[ch3_idx][0], 3)
            self.assertEqual(flags[ch3_idx - 1][0], 2)
            self.assertFalse(flags[ch3_idx - 1][2])

    def test_short_chapter_tail_merges_into_previous_beat(self) -> None:
        m02 = self.m02
        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            ep_dir = Path(td)
            srt = ep_dir / "narasi.srt"
            srt.write_text(
                "1\n00:00:00,000 --> 00:00:04,500\nBy harnessing Archimedes, the builders ensured success.\n\n"
                "2\n00:00:04,500 --> 00:00:09,000\nThirty million pounds of steel could move.\n\n"
                "3\n00:00:09,000 --> 00:00:12,000\na switch. Unmoored from the ocean tides,\n\n"
                "4\n00:00:12,000 --> 00:00:16,000\na steel freighter enters the first chamber.\n",
                encoding="utf-8",
            )
            chapters = [
                "By harnessing Archimedes, the builders ensured success. Thirty million pounds of steel could move a switch.",
                "Unmoored from the ocean tides, a steel freighter enters the first chamber.",
            ]
            beats, ch_starts = m02.segment_srt_into_beats_with_chapters(srt, 16.0, chapter_texts=chapters)
            texts = [t for _, _, t in beats]
            split_t = round(9.0 + 3.0 * 10 / 40, 3)  # "Unmoored" at char 10 of 40

            # 0.75s tail "a switch." must not become its own mini beat
            self.assertNotIn("a switch.", texts)
            self.assertTrue(texts[1].endswith("could move. a switch."), texts[1])
            self.assertTrue(texts[2].startswith("Unmoored from the ocean tides"))
            self.assertAlmostEqual(beats[2][0], split_t, places=3)
            self.assertEqual(ch_starts[1], beats[2][0])
            self.assertGreaterEqual(min(e - s for s, e, _ in beats), 1.2)

    def test_chapter_timestamps_json_has_priority(self) -> None:
        m02 = self.m02
        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            ep_dir = _s94_episode(td)
            srt = ep_dir / "narasi.srt"
            outline = _s94_outline()
            ts_payload = {
                "version": 1,
                "chapter_pause_sec": 2.0,
                "total_duration_sec": _S94_TOTAL,
                "chapters": [
                    {"chapter_number": 1, "pause_start_sec": 0.0, "speech_start_sec": 0.0, "speech_end_sec": 7.45},
                    {"chapter_number": 2, "pause_start_sec": 7.45, "speech_start_sec": 9.45, "speech_end_sec": 25.3},
                    {"chapter_number": 3, "pause_start_sec": 25.3, "speech_start_sec": 25.3, "speech_end_sec": 34.4},
                ],
            }
            ts_path = ep_dir / "work" / "chapter_timestamps.json"
            ts_path.write_text(json.dumps(ts_payload), encoding="utf-8")

            ts = m02.load_chapter_timestamps(ep_dir, expected_count=3, total_duration=_S94_TOTAL)
            self.assertIsNotNone(ts)
            speech_starts = [c["speech_start_sec"] for c in ts]

            # Beat splitter: exact TTS times win over proportional SRT text estimates
            beats, ch_starts = m02.segment_srt_into_beats_with_chapters(
                srt,
                _S94_TOTAL,
                chapter_texts=m02.load_raw_chapters(ep_dir),
                chapter_speech_starts=speech_starts,
            )
            texts = [t for _, _, t in beats]
            ch2_idx = next(i for i, t in enumerate(texts) if t.startswith("With the Shagers River"))
            ch3_idx = next(i for i, t in enumerate(texts) if t.startswith("Unmoored from the ocean tides"))
            self.assertAlmostEqual(beats[ch2_idx][0], 9.45, places=3)
            self.assertAlmostEqual(beats[ch3_idx][0], 25.3, places=3)
            self.assertTrue(texts[ch3_idx - 1].endswith("a single switch."))
            self.assertEqual(ch_starts, {0: 0.0, 1: 9.45, 2: 25.3})

            # Time-only hard split when narasi.txt openings are unavailable
            beats_t, _ = m02.segment_srt_into_beats_with_chapters(
                srt, _S94_TOTAL, chapter_texts=None, chapter_speech_starts=[0.0, 9.45, 25.5]
            )
            ch3_t = next(i for i, (_, _, t) in enumerate(beats_t) if t.startswith("Unmoored"))
            self.assertAlmostEqual(beats_t[ch3_t][0], 25.5, places=3)
            self.assertTrue(beats_t[ch3_t - 1][2].endswith("a single switch."))

            # compute_chapter_boundaries: JSON beats both the beat-split times and SRT text
            bounds = m02.compute_chapter_boundaries(
                ep_dir, outline, _S94_TOTAL, beats_raw=beats, chapter_start_times=[0.0, 9.5, _S94_UNMOORED_T]
            )
            self.assertEqual([round(b[2], 3) for b in bounds], [0.0, 9.45, 25.3])
            flags = m02.assign_beat_chapters(beats, bounds)
            self.assertEqual([i for i, f in enumerate(flags) if f[2]], [0, ch2_idx, ch3_idx])

            # Stale JSON (vo.wav re-rendered, duration drifted) is ignored -> exact SRT split
            self.assertIsNone(m02.load_chapter_timestamps(ep_dir, expected_count=3, total_duration=60.0))
            bounds_stale = m02.compute_chapter_boundaries(
                ep_dir, outline, 60.0, beats_raw=beats, chapter_start_times=[0.0, 9.5, _S94_UNMOORED_T]
            )
            self.assertAlmostEqual(bounds_stale[2][2], _S94_UNMOORED_T, places=3)

            # Wrong chapter count is ignored too
            self.assertIsNone(m02.load_chapter_timestamps(ep_dir, expected_count=5, total_duration=_S94_TOTAL))

    def test_00b_writes_exact_chapter_timestamps(self) -> None:
        import wave

        m00b = _load_script_module("m00b_s94", "00b_generate_vo.py")
        rate = m00b.SAMPLE_RATE

        def _write_wav(path: Path, seconds: float) -> None:
            with wave.open(str(path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(rate)
                wf.writeframes(b"\x00\x00" * int(round(seconds * rate)))

        # chunk text -> deterministic speech duration
        durations = {"Alpha one.": 3.25, "Alpha two.": 1.5, "Bravo one.": 4.0, "Charlie one.": 2.75}

        def _fake_synth(text, voice, out_mp3, max_retries=4):
            out_mp3.write_text(text, encoding="utf-8")

        def _fake_convert(src, dst):
            _write_wav(dst, durations[src.read_text(encoding="utf-8")])

        def _fake_silence(out_wav, duration_sec):
            _write_wav(out_wav, duration_sec)

        def _fake_concat(entries, chunks_dir, vo_path):
            vo_path.write_bytes(b"RIFFfake")
            lines = [f"file '{p.resolve().as_posix()}'" for p in entries]
            (chunks_dir / "concat_vo.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            ep_dir = Path(td)
            (ep_dir / "brief.json").write_text(
                BriefConfig(
                    episode_id="ep_s94_vo",
                    title="T",
                    topic="Canal",
                    target_duration_minutes=1.0,
                    era_context="1914",
                    search_era_keywords=["canal"],
                ).model_dump_json(),
                encoding="utf-8",
            )
            (ep_dir / "narasi.txt").write_text(
                "Alpha one.\n\nAlpha two.\n\n\nBravo one.\n\n\nCharlie one.", encoding="utf-8"
            )
            with (
                patch.object(m00b, "synthesize_chunk_with_retry", side_effect=_fake_synth),
                patch.object(m00b, "convert_to_wav", side_effect=_fake_convert),
                patch.object(m00b, "create_silence_wav", side_effect=_fake_silence),
                patch.object(m00b, "_concat_and_loudnorm", side_effect=_fake_concat),
            ):
                m00b.run(ep_dir, force=True, provider="edge_tts")

            ts_path = ep_dir / "work" / "chapter_timestamps.json"
            self.assertTrue(ts_path.exists())
            data = json.loads(ts_path.read_text(encoding="utf-8"))
            p, c = m00b.PARAGRAPH_PAUSE_SEC, m00b.CHAPTER_PAUSE_SEC
            ch1_end = 3.25 + p + 1.5
            ch2_start = ch1_end + c
            ch2_end = ch2_start + 4.0
            ch3_start = ch2_end + c
            expected = [
                (1, 0.0, 0.0, ch1_end),
                (2, ch1_end, ch2_start, ch2_end),
                (3, ch2_end, ch3_start, ch3_start + 2.75),
            ]
            self.assertEqual(len(data["chapters"]), 3)
            for got, (num, pause_s, speech_s, speech_e) in zip(data["chapters"], expected):
                self.assertEqual(got["chapter_number"], num)
                self.assertAlmostEqual(got["pause_start_sec"], pause_s, places=3)
                self.assertAlmostEqual(got["speech_start_sec"], speech_s, places=3)
                self.assertAlmostEqual(got["speech_end_sec"], speech_e, places=3)
                self.assertAlmostEqual(got["speech_start_sec"] - got["pause_start_sec"], 0.0 if num == 1 else c, places=3)
            self.assertAlmostEqual(data["total_duration_sec"], ch3_start + 2.75, places=3)

            # Old episodes: idempotent rerun rebuilds the JSON from existing vo_chunks (no re-TTS)
            ts_path.unlink()
            with patch.object(m00b, "synthesize_chunk_with_retry", side_effect=AssertionError("no TTS")):
                m00b.run(ep_dir, force=False)
            rebuilt = json.loads(ts_path.read_text(encoding="utf-8"))
            self.assertEqual(rebuilt["chapters"], data["chapters"])

            # 02 accepts the JSON written by 00b
            m02 = self.m02
            loaded = m02.load_chapter_timestamps(ep_dir, expected_count=3, total_duration=data["total_duration_sec"])
            self.assertEqual([round(x["speech_start_sec"], 3) for x in loaded], [0.0, round(ch2_start, 3), round(ch3_start, 3)])


# --- PATCH S9.5: Tiered Archival Credits & Rich YouTube Tags ------------------------------


class TestPatchS95PackagingCleanCreditsAndTags(unittest.TestCase):
    def test_tiered_credits_cc_by_sa_full_and_tier3_summarized(self) -> None:
        from src.schemas import AssetMetadata, BriefConfig, ChapterOutline, OutlineData, VisualBeat, VisualPlan

        attributions = [
            {
                "filename": "cc_photo.jpg",
                "title": "Panama  Canal   Gatun  Locks  Locks  Control",
                "source_name": "Wikimedia Commons",
                "creator": "Jane Doe",
                "license": "CC BY-SA 4.0",
                "url": "https://commons.wikimedia.org/wiki/File:Gatun.jpg",
            },
            {
                "filename": "loc_1.jpg",
                "title": "Construction of the massive concrete miter gates at Gatun upper locks during the dry season of 1912 in Panama",
                "source_name": "Library of Congress",
                "creator": "Detroit Publishing Co.",
                "license": "Public Domain",
                "url": "https://www.loc.gov/item/1912001/",
            },
            {
                "filename": "loc_bad_id.jpg",
                "title": "00482910",
                "source_name": "NARA",
                "creator": "Unknown",
                "license": "Public Domain",
                "url": "https://catalog.archives.gov/id/482910",
            },
            *[
                {
                    "filename": f"pd_{i}.jpg",
                    "title": f"Historic Archival Blueprint Sheet {i}",
                    "source_name": "Smithsonian",
                    "creator": "Archive",
                    "license": "Public Domain",
                    "url": f"https://si.edu/item/{i}",
                }
                for i in range(8)
            ],
            {
                "filename": "pix_1.mp4",
                "title": "canal ship canal water ship canal lock water",
                "source_name": "Pixabay",
                "creator": "StockUser",
                "license": "Pixabay License",
                "url": "https://pixabay.com/videos/123/",
            },
            {
                "filename": "prelinger_1.mp4",
                "title": "Dollar Store #2",
                "source_name": "Internet Archive (Prelinger)",
                "creator": "Prelinger Archives",
                "license": "Public Domain",
                "url": "https://archive.org/details/dollar_store_2",
            },
        ]

        block = pkg_mod.build_archival_credits_block(attributions)
        # Tier 1: CC BY-SA always appears with full attribution & cleaned title
        self.assertIn("CC BY-SA 4.0", block)
        self.assertIn("Jane Doe", block)
        self.assertIn("https://commons.wikimedia.org/wiki/File:Gatun.jpg", block)
        self.assertIn("Panama Canal Gatun Locks Control", block)

        # Tier 2: Long PD title truncated <= 90 chars at word boundary with "...", bad numeric ID skipped, max 6 Tier 2 entries
        self.assertIn("...", block)
        self.assertNotIn("00482910", block)
        smithsonian_count = block.count("Smithsonian |")
        self.assertEqual(smithsonian_count, 5)  # 1 LoC + 5 Smithsonian = 6 Tier 2 max

        # Tier 3: Pixabay & Prelinger summarized cleanly, never listed per-item
        self.assertNotIn("Dollar Store #2", block)
        self.assertNotIn("canal ship canal water", block)
        self.assertNotIn("StockUser", block)
        self.assertIn("Additional public domain archival clips via Internet Archive (Prelinger Archives)", block)
        self.assertIn("Additional royalty-free stock imagery & footage via Pixabay / Pexels", block)

        # End-to-end generate_youtube_package keeps full compliance count while description uses clean tiered block
        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ep_id = "ep_s95"
            ep_dir = tmp / "episodes" / ep_id
            vault_media = tmp / "vault" / "media"
            ep_dir.mkdir(parents=True)
            vault_media.mkdir(parents=True)

            brief = BriefConfig(
                episode_id=ep_id,
                title="How the Panama Canal Works",
                topic="Panama Canal Gravity Locks Engineering",
                target_duration_minutes=5.0,
                era_context="1904-1914",
                search_era_keywords=["panama canal 1914", "gatun locks", "miter gates"],
            )
            outline = OutlineData(
                episode_id=ep_id,
                title=brief.title,
                total_target_words=600,
                chapters=[
                    ChapterOutline(
                        chapter_number=1,
                        title="The Gravity Engine",
                        summary="How gravity fills the locks.",
                        target_words=300,
                        visual_keywords=["gravity water locks", "gatun lake dam", "ship chamber"],
                    ),
                    ChapterOutline(
                        chapter_number=2,
                        title="Hollow Steel Miter Gates",
                        summary="Buoyant gates sealing millions of gallons.",
                        target_words=300,
                        visual_keywords=["steel miter gates", "electric towing mules", "panama locks"],
                    ),
                ],
            )
            beats = []
            subset_attrs = [attributions[0], attributions[-2], attributions[-1]]
            for idx, a in enumerate(subset_attrs, start=1):
                fname = a["filename"]
                (vault_media / fname).write_bytes(b"fake")
                meta = AssetMetadata(
                    filename=fname,
                    source_url=a["url"],
                    source_name=a["source_name"],
                    title=a["title"],
                    creator=a["creator"],
                    license=a["license"],
                    url=a["url"],
                    media_type="image" if fname.endswith(".jpg") else "video",
                )
                pkg_mod.meta_path_for(vault_media / fname).write_text(meta.model_dump_json(), encoding="utf-8")
                beats.append(
                    VisualBeat(
                        beat_index=idx,
                        start_sec=(idx - 1) * 5.0,
                        end_sec=idx * 5.0,
                        duration_sec=5.0,
                        narration_text="Narration line.",
                        asset_filename=fname,
                        media_type="image" if fname.endswith(".jpg") else "video",
                        similarity_score=0.9,
                        chapter_number=1 if idx == 1 else 2,
                        chapter_title="Ch",
                        is_chapter_start=(idx in (1, 2)),
                    )
                )
            plan = VisualPlan(episode_id=ep_id, total_duration_sec=15.0, beats=beats)
            (ep_dir / "brief.json").write_text(brief.model_dump_json(), encoding="utf-8")
            (ep_dir / "outline.json").write_text(outline.model_dump_json(), encoding="utf-8")
            (ep_dir / "visual_plan.json").write_text(plan.model_dump_json(), encoding="utf-8")
            (ep_dir / "narasi.txt").write_text("Clean narration text.", encoding="utf-8")
            (ep_dir / "vo.wav").write_bytes(b"0" * 2048)

            fake_llm = MagicMock()
            fake_llm.generate.return_value = json.dumps(
                {
                    "titles": ["Title 1", "Title 2"],
                    "seo_intro": "Inside the Panama Canal.",
                    "hashtags": ["#PanamaCanal", "#Engineering"],
                    "tags": ["panama canal", "engineering"],
                    "pinned_comment": "What surprised you?",
                }
            )

            with patch.object(pkg_mod.cfg, "PROJECT_ROOT", tmp):
                pkg = pkg_mod.generate_youtube_package(ep_id, force=True, llm_client=fake_llm)

            # Compliance still checked all 3 unique assets
            self.assertEqual(len(pkg["attributions"]), 3)
            self.assertIn("3 aset unik", pkg["compliance"][0]["detail"])
            # Description has CC BY-SA full credit, Tier 3 summaries, and no Prelinger/Pixabay item spam
            self.assertIn("CC BY-SA 4.0", pkg["description"])
            self.assertNotIn("Dollar Store #2", pkg["description"])
            self.assertNotIn("canal ship canal water", pkg["description"])
            self.assertGreaterEqual(len(pkg["tags_csv"]), 320)
            self.assertLessEqual(len(pkg["tags_csv"]), 500)

    def test_ensure_rich_tags_enriches_short_list_without_duplicates(self) -> None:
        from src.schemas import BriefConfig, ChapterOutline, OutlineData

        brief = BriefConfig(
            episode_id="ep_tags",
            title="How the Panama Canal Works",
            topic="A calm, authoritative documentary explaining how Panama Canal gravity locks work.",
            target_duration_minutes=5.0,
            era_context="1904-1914",
            search_era_keywords=["panama canal 1914", "gatun dam", "ship lock", "canal construction"],
        )
        outline = OutlineData(
            episode_id="ep_tags",
            title=brief.title,
            total_target_words=500,
            chapters=[
                ChapterOutline(
                    chapter_number=1,
                    title="Gravity Water Chambers",
                    summary="Water fills the chamber.",
                    target_words=250,
                    visual_keywords=["water culverts", "gatun lake", "archimedes principle"],
                ),
                ChapterOutline(
                    chapter_number=2,
                    title="The Sea: 50,000-Ton Sea-Level Gates",
                    summary="Buoyant gates.",
                    target_words=250,
                    visual_keywords=["miter gates", "electric mules", "canal locks"],
                ),
            ],
        )

        short_tags = [
            "panama canal",
            "Panama Canal",  # duplicate (case-insensitive)
            "how x works",   # placeholder blacklist
            "Sentence with period.",  # contains "."
            "000",           # numeric-only / < 4 chars
            "The Sea",       # stopword + <4-char word
            "x" * 46,        # > 45 chars, must be dropped
            "",
            "engineering",
        ]
        self.assertLess(len(", ".join([short_tags[0], short_tags[-1]])), 150)

        kept, csv_str = pkg_mod._ensure_rich_tags(short_tags, brief=brief, outline=outline)
        self.assertGreaterEqual(len(csv_str), 320)
        self.assertLessEqual(len(csv_str), 500)
        self.assertEqual(len({t.lower() for t in kept}), len(kept))
        self.assertTrue(all(4 <= len(t) <= 45 and "." not in t for t in kept))
        self.assertNotIn("how x works", [t.lower() for t in kept])
        self.assertNotIn("000", kept)
        self.assertNotIn("The Sea", kept)
        self.assertIn("50,000-Ton Sea-Level Gates", kept)
        self.assertFalse(any("a calm" in t.lower() or "explaining" in t.lower() for t in kept))
        self.assertEqual(csv_str, ", ".join(kept))


# --- PATCH S9.6: Companion YouTube Shorts Upgrade ---------------------------------------


class TestPatchS96CompanionShortsUpgrade(unittest.TestCase):
    def test_patch_s96_companion_shorts_upgrade(self) -> None:
        from src.schemas import UsageHistory

        # (a) Preset parity + UsageHistory bypass with companion_of + 01a companion reuse
        p_short = briefs_mod.get_preset("shorts_mega_engineering")
        self.assertIsNotNone(p_short)
        self.assertEqual(p_short["upload_target"], "youtube_shorts")
        self.assertEqual(p_short["canvas_format"], "portrait")
        self.assertEqual(p_short["visual_guardrail_mode"], "objects_only")
        self.assertEqual(p_short["portrait_framing"], "smart_crop_pan")
        self.assertTrue(p_short["enable_fact_grounding"])
        self.assertTrue(p_short["enable_vision_qc"])

        hist = UsageHistory(
            episodes=["ep01_panama", "ep99_other"],
            asset_usage={"panama.jpg": ["ep01_panama"], "other.jpg": ["ep99_other"]},
        )
        self.assertTrue(hist.is_recently_used("panama.jpg", "ep01_short", window=5))
        self.assertFalse(hist.is_recently_used("panama.jpg", "ep01_short", window=5, ignore_episodes={"ep01_panama"}))
        self.assertTrue(hist.is_recently_used("other.jpg", "ep01_short", window=5, ignore_episodes={"ep01_panama"}))

        spec1a = importlib.util.spec_from_file_location("m01a_s96", PROJECT_ROOT / "scripts" / "01a_fetch_assets.py")
        m01a = importlib.util.module_from_spec(spec1a)
        sys.modules["m01a_s96"] = m01a
        assert spec1a and spec1a.loader
        spec1a.loader.exec_module(m01a)

        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            vault_dir = tdir / "vault" / "media"
            vault_dir.mkdir(parents=True)
            parent_assets = tdir / "episodes" / "ep01_panama" / "assets"
            parent_assets.mkdir(parents=True)
            Image.new("RGB", (64, 36), (10, 20, 30)).save(parent_assets / "lock.jpg")
            (parent_assets / "lock.meta.json").write_text(
                AssetMetadata(
                    filename="lock.jpg",
                    media_type="image",
                    title="Panama Lock",
                    source_name="Wikimedia",
                    license="Public Domain",
                    url="https://example.org/lock.jpg",
                ).model_dump_json(),
                encoding="utf-8",
            )
            reused = m01a.reuse_companion_assets(
                "ep01_panama", "ep01_short", vault_dir, episodes_root=tdir / "episodes"
            )
            self.assertEqual(reused, ["lock.jpg"])
            self.assertTrue((vault_dir / "lock.jpg").exists())

        # (b) SRT chunking 3-5 words for Shorts vs 8-12 for Main
        spec0c = importlib.util.spec_from_file_location("m00c_s96", PROJECT_ROOT / "scripts" / "00c_generate_srt.py")
        m00c = importlib.util.module_from_spec(spec0c)
        sys.modules["m00c_s96"] = m00c
        assert spec0c and spec0c.loader
        spec0c.loader.exec_module(m00c)

        self.assertEqual(m00c.get_srt_word_bounds("youtube_shorts"), (3, 5))
        self.assertEqual(m00c.get_srt_word_bounds("youtube_main"), (8, 12))
        words = [
            m00c.WordToken(text=w, start=i * 0.4, end=(i + 1) * 0.4)
            for i, w in enumerate(["Massive", "steel", "gates", "lifted", "giant", "cargo", "ships", "eighty", "feet", "high."])
        ]
        min_w, max_w = m00c.get_srt_word_bounds("youtube_shorts")
        short_blocks = m00c.group_words_into_srt_blocks(words, min_words=min_w, max_words=max_w)
        self.assertGreaterEqual(len(short_blocks), 2)
        for _, _, b_txt in short_blocks:
            self.assertLessEqual(len(b_txt.split()), 5)

        # (c) Portrait framing smart_crop_pan: 16:9 full-bleed vs wide >1.85 dark slate #0F172A
        spec3 = importlib.util.spec_from_file_location("m03_s96", PROJECT_ROOT / "scripts" / "03_compose_beats.py")
        m03 = importlib.util.module_from_spec(spec3)
        sys.modules["m03_s96"] = m03
        assert spec3 and spec3.loader
        spec3.loader.exec_module(m03)

        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            img_16_9 = tdir / "normal_16_9.jpg"
            Image.new("RGB", (640, 360), (20, 60, 180)).save(img_16_9)
            c_full = m03._prepare_photo_canvas(
                img_16_9, 1080, 1920, apply_default_vignette=False, portrait_framing="smart_crop_pan"
            )
            self.assertEqual(c_full.shape, (1920, 1080, 3))
            self.assertGreater(int(c_full[10, 540, 0]), 140)

            img_wide = tdir / "wide_map.jpg"
            Image.new("RGB", (1200, 400), (20, 60, 180)).save(img_wide)  # aspect = 3.0 -> still full-bleed (Patch S10.7)
            c_slate = m03._prepare_photo_canvas(
                img_wide, 1080, 1920, apply_default_vignette=False, portrait_framing="smart_crop_pan"
            )
            self.assertEqual(c_slate.shape, (1920, 1080, 3))
            self.assertGreater(int(c_slate[10, 540, 0]), 140)

        # (d) Shorts packaging: attributions in description before #Shorts, clean pinned_comment
        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            ep_dir = tdir / "episodes" / "ep_short_pkg"
            vault_dir = tdir / "vault" / "media"
            ep_dir.mkdir(parents=True)
            vault_dir.mkdir(parents=True)

            (vault_dir / "lock.meta.json").write_text(
                AssetMetadata(
                    filename="lock.jpg",
                    media_type="image",
                    title="Panama Lock",
                    source_name="Wikimedia",
                    creator="USACE",
                    license="Public Domain",
                    url="https://commons.wikimedia.org/wiki/File:Lock.jpg",
                ).model_dump_json(),
                encoding="utf-8",
            )
            brief = BriefConfig(
                episode_id="ep_short_pkg",
                title="Panama Canal Short",
                topic="How Panama Canal locks lift ships",
                target_duration_minutes=0.75,
                upload_target="youtube_shorts",
                canvas_format="portrait",
                era_context="1914 Panama",
                search_era_keywords=["panama canal"],
                companion_of="ep01_panama",
            )
            (ep_dir / "brief.json").write_text(brief.model_dump_json(), encoding="utf-8")
            (ep_dir / "vo.wav").write_bytes(b"0" * 2000)
            plan = VisualPlan(
                episode_id="ep_short_pkg",
                total_duration_sec=42.0,
                beats=[
                    VisualBeat(
                        beat_index=1,
                        start_sec=0.0,
                        end_sec=42.0,
                        duration_sec=42.0,
                        narration_text="Ships rise 85 feet.",
                        asset_filename="lock.jpg",
                        media_type="image",
                        similarity_score=0.3,
                    )
                ],
            )
            (ep_dir / "visual_plan.json").write_text(plan.model_dump_json(), encoding="utf-8")

            fake_llm = MagicMock()
            fake_llm.generate.return_value = json.dumps(
                {
                    "titles": ["How Panama Lifts Giant Ships 85 Feet"],
                    "seo_intro": "Gravity alone powers the Panama Canal locks.",
                    "hashtags": ["#Shorts", "#Engineering"],
                    "tags": ["panama canal", "engineering"],
                    "pinned_comment": "Would you cross the canal on a cargo ship?",
                }
            )
            with patch.object(studio_cfg, "PROJECT_ROOT", tdir):
                pkg = pkg_mod.generate_youtube_package("ep_short_pkg", force=True, llm_client=fake_llm)

            self.assertIn("ARCHIVAL SOURCES & CREDITS:", pkg["description"])
            self.assertLess(pkg["description"].index("ARCHIVAL SOURCES & CREDITS:"), pkg["description"].index("#Shorts"))
            self.assertEqual(pkg["pinned_comment"], "Would you cross the canal on a cargo ship?")
            self.assertNotIn("https://", pkg["pinned_comment"])

    def test_microfix_stat_callout_comma_hyphen_and_portrait_y1(self) -> None:
        from src.cinematic_polish import extract_stat_callouts, render_stat_callout_png

        beats = [
            VisualBeat(
                beat_index=1,
                start_sec=0.0,
                end_sec=5.0,
                duration_sec=5.0,
                narration_text="The 50,000-ton battleship entered the lock.",
                asset_filename="lock.jpg",
                media_type="image",
                similarity_score=0.3,
            )
        ]
        callouts = extract_stat_callouts(beats)
        self.assertIn(1, callouts)
        self.assertEqual(callouts[1]["value"], "50,000 TONS")

        import shutil
        import studio.config as cfg
        with tempfile.TemporaryDirectory() as td:
            out_png = Path(td) / "stat_portrait.png"
            render_stat_callout_png("50,000 TONS", "TOTAL WEIGHT", out_png, canvas_format="portrait")
            with Image.open(out_png) as im:
                # y=150 should be transparent (alpha==0); y=215 should be inside the card (alpha>0)
                self.assertEqual(im.getpixel((540, 150))[3], 0)
                self.assertGreater(im.getpixel((540, 215))[3], 100)


if __name__ == "__main__":
    unittest.main()
