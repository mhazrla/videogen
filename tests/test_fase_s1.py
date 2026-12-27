"""Unit and integration tests for Fase S1 (Config, GeminiPool, JobManager, Server, Backward Compat)."""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import server as studio_server
import studio.config as cfg
from src.schemas import BriefConfig
from studio.gemini_pool import GeminiKeyPool
from studio.jobs import JobManager


class TestFaseS1(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.keys_path = self.tmp_dir / "gemini_keys.json"
        self.settings_path = self.tmp_dir / "studio_settings.json"
        self.jobs_path = self.tmp_dir / "jobs.json"

        self.p1 = patch.object(cfg, "DATA_DIR", self.tmp_dir)
        self.p2 = patch.object(cfg, "GEMINI_KEYS_PATH", self.keys_path)
        self.p3 = patch.object(cfg, "STUDIO_SETTINGS_PATH", self.settings_path)
        self.p4 = patch.object(cfg, "JOBS_PATH", self.jobs_path)
        self.p1.start()
        self.p2.start()
        self.p3.start()
        self.p4.start()

    def tearDown(self) -> None:
        self.p4.stop()
        self.p3.stop()
        self.p2.stop()
        self.p1.stop()
        self._tmp.cleanup()

    def test_key_crud_and_masking(self) -> None:
        k1 = cfg.add_key("Primary", "AIzaSySecretKey1234567890", priority=1)
        self.assertNotIn("api_key", k1)
        self.assertEqual(k1["api_key_masked"], "AIza...7890")

        listed = cfg.list_keys(masked=True)
        self.assertEqual(len(listed), 1)
        self.assertNotIn("api_key", listed[0])

        updated = cfg.update_key(k1["id"], {"label": "Primary Renamed", "priority": 5})
        self.assertIsNotNone(updated)
        self.assertEqual(updated["label"], "Primary Renamed")
        self.assertEqual(updated["priority"], 5)

        self.assertTrue(cfg.delete_key(k1["id"]))
        self.assertEqual(cfg.list_keys(), [])

    def test_pool_failover_cooldown_invalid_and_model_fallback(self) -> None:
        k1 = cfg.add_key("Key1", "AIzaKeyOne111111111", priority=1)
        k2 = cfg.add_key("Key2", "AIzaKeyTwo222222222", priority=2)
        cfg.save_settings(
            {
                "routing_mode": "priority_failover",
                "primary_model": "gemini-3.5-flash-lite",
                "fallback_models": ["gemini-2.0-flash"],
                "cooldown_seconds": 60,
            }
        )

        calls: list[tuple[str, str]] = []

        def fake_caller(api_key, model, prompt, system_prompt, temperature, json_mode):
            calls.append((api_key, model))
            if api_key == "AIzaKeyOne111111111":
                raise RuntimeError("429 RESOURCE_EXHAUSTED: rate limit exceeded")
            if model == "gemini-3.5-flash-lite":
                raise RuntimeError("404 NOT_FOUND: model not supported")
            return "SUCCESS_FROM_KEY2_FALLBACK"

        pool = GeminiKeyPool(caller=fake_caller)
        out = pool.generate("hello")
        self.assertEqual(out, "SUCCESS_FROM_KEY2_FALLBACK")
        self.assertEqual(
            calls,
            [
                ("AIzaKeyOne111111111", "gemini-3.5-flash-lite"),
                ("AIzaKeyTwo222222222", "gemini-3.5-flash-lite"),
                ("AIzaKeyTwo222222222", "gemini-2.0-flash"),
            ],
        )

        status = {item["id"]: item for item in pool.get_pool_status()}
        self.assertEqual(status[k1["id"]]["runtime_status"], "cooldown")
        self.assertEqual(status[k2["id"]]["runtime_status"], "ready")

        # Now test 401/403 invalid key marking
        def invalid_caller(api_key, model, *args):
            if api_key == "AIzaKeyTwo222222222":
                raise RuntimeError("403 PERMISSION_DENIED: API_KEY_INVALID")
            return "OK"

        pool2 = GeminiKeyPool(caller=invalid_caller)
        health = pool2.test_key_health(k2["id"])
        self.assertFalse(health["ok"])
        status2 = {item["id"]: item for item in pool2.get_pool_status()}
        self.assertEqual(status2[k2["id"]]["runtime_status"], "invalid")

    def test_pool_round_robin(self) -> None:
        cfg.add_key("K1", "AIzaRR11111111", priority=1)
        cfg.add_key("K2", "AIzaRR22222222", priority=2)
        cfg.save_settings({"routing_mode": "round_robin"})

        used: list[str] = []

        def ok_caller(api_key, *args):
            used.append(api_key)
            return "OK"

        pool = GeminiKeyPool(caller=ok_caller)
        pool.generate("p1")
        pool.generate("p2")
        self.assertEqual(used, ["AIzaRR11111111", "AIzaRR22222222"])

    def test_job_manager_persistence_and_restart_recovery(self) -> None:
        jm = JobManager(jobs_path=self.jobs_path, max_workers=1)

        def sample_job(ctx):
            ctx.log("Step 1 running")
            ctx.set_progress(50)
            return {"done": True}

        job = jm.submit("test", "Sample Job", sample_job, episode_id="ep00_smoke_test")
        for _ in range(40):
            cur = jm.get_job(job["id"])
            if cur and cur["status"] == "completed":
                break
            time.sleep(0.05)

        cur = jm.get_job(job["id"])
        self.assertIsNotNone(cur)
        self.assertEqual(cur["status"], "completed")
        self.assertEqual(cur["progress"], 100)
        self.assertTrue(self.jobs_path.exists())

        # Simulate stale running job from unexpected restart
        saved = json.loads(self.jobs_path.read_text(encoding="utf-8"))
        saved[0]["status"] = "running"
        self.jobs_path.write_text(json.dumps(saved), encoding="utf-8")

        jm_restarted = JobManager(jobs_path=self.jobs_path, max_workers=1)
        recovered = jm_restarted.get_job(job["id"])
        self.assertEqual(recovered["status"], "failed")
        self.assertIn("restart", recovered["error"].lower())

    def test_flask_api_never_leaks_raw_keys(self) -> None:
        secret = "AIzaSuperSecretNeverLeak9999"
        app = studio_server.create_app()
        client = app.test_client()

        r_post = client.post(
            "/api/keys",
            json={"label": "TestAcct", "api_key": secret, "priority": 1},
        )
        self.assertEqual(r_post.status_code, 201)
        self.assertNotIn(secret, r_post.get_data(as_text=True))

        r_get = client.get("/api/keys")
        self.assertEqual(r_get.status_code, 200)
        body = r_get.get_data(as_text=True)
        self.assertNotIn(secret, body)
        self.assertIn("AIza...9999", body)

        r_health = client.get("/api/health")
        self.assertEqual(r_health.status_code, 200)
        self.assertTrue(r_health.get_json()["ok"])

        r_idx = client.get("/")
        self.assertEqual(r_idx.status_code, 200)
        self.assertIn("Videogen Documentary Studio", r_idx.get_data(as_text=True))

    def test_backward_compatibility_ep00_brief(self) -> None:
        legacy_brief = {
            "episode_id": "ep00_smoke_test",
            "title": "Legacy Smoke Test",
            "topic": "Historical engineering documentary",
            "target_duration_minutes": 1.5,
            "era_context": "1960s",
            "search_era_keywords": ["apollo", "nasa"],
        }
        brief = BriefConfig.model_validate(legacy_brief)
        self.assertEqual(brief.episode_id, "ep00_smoke_test")
        self.assertEqual(brief.canvas_format, "landscape")
        self.assertEqual(brief.upload_target, "youtube_main")

    def test_edit_key_and_per_key_model_override(self) -> None:
        app = studio_server.create_app()
        client = app.test_client()
        r_post = client.post(
            "/api/keys",
            json={"label": "Orig", "api_key": "AIzaOldSecret1111", "priority": 5, "model": "gemini-2.5-flash"},
        )
        self.assertEqual(r_post.status_code, 201)
        kid = r_post.get_json()["key"]["id"]
        self.assertEqual(r_post.get_json()["key"]["model"], "gemini-2.5-flash")

        r_patch = client.patch(
            f"/api/keys/{kid}",
            json={"label": "Edited", "api_key": "AIzaNewSecret2222", "priority": 2, "model": "gemini-2.0-flash"},
        )
        self.assertEqual(r_patch.status_code, 200)
        body = r_patch.get_data(as_text=True)
        self.assertNotIn("AIzaNewSecret2222", body)
        self.assertEqual(r_patch.get_json()["key"]["api_key_masked"], "AIza...2222")
        self.assertEqual(r_patch.get_json()["key"]["model"], "gemini-2.0-flash")

        seen_models: list[str] = []

        def fake_caller(api_key, model, *args):
            seen_models.append(model)
            return "OK"

        pool = GeminiKeyPool(caller=fake_caller)
        pool.generate("ping")
        self.assertEqual(seen_models[0], "gemini-2.0-flash")


if __name__ == "__main__":
    unittest.main()
