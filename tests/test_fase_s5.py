"""Unit and integration tests for Fase S5 (YouTube Packaging & Compliance)."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import cli
import server as studio_server
import studio.config as cfg
from src.schemas import VisualPlan
from studio.packaging import (
    clamp_tags_500,
    collect_unique_attributions,
    compute_chapter_timestamps,
    generate_youtube_package,
)


FIXTURES_DIR = PROJECT_ROOT / "tests" / "fixtures"


class TestFaseS5(unittest.TestCase):
    def test_timestamps_attributions_and_tags_limit(self) -> None:
        plan = VisualPlan.model_validate_json(
            (FIXTURES_DIR / "sample_landscape" / "visual_plan.json").read_text(
                encoding="utf-8"
            )
        )
        ts = compute_chapter_timestamps(plan)
        self.assertGreaterEqual(len(ts), 1)
        self.assertEqual(ts[0]["time"], "00:00")

        attrs = collect_unique_attributions(plan)
        self.assertGreaterEqual(len(attrs), 1)
        self.assertIn("source_name", attrs[0])

        long_tags = [f"documentary_tag_{i:03d}" for i in range(60)]
        kept, csv_str = clamp_tags_500(long_tags)
        self.assertLessEqual(len(csv_str), 500)
        self.assertGreater(len(kept), 10)

    def test_generate_package_main_and_shorts_isolated(self) -> None:
        fake_llm = MagicMock()
        fake_llm.generate.return_value = json.dumps(
            {
                "titles": ["Title A", "Title B", "Title C", "Title D", "Title E"],
                "seo_intro": "Inside NASA Mission Control in 1969.",
                "hashtags": ["#Apollo11", "#NASA"],
                "tags": ["apollo 11", "nasa", "space race", "documentary"],
                "pinned_comment": "Which Apollo moment amazed you most?",
            }
        )

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ep_dir = tmp / "episodes" / "ep_s"
            ep_dir.mkdir(parents=True)
            for fname in ("brief.json", "outline.json", "narasi.txt", "vo.wav", "visual_plan.json"):
                shutil.copy(
                    FIXTURES_DIR / "sample_short" / fname,
                    ep_dir / fname,
                )

            with patch.object(cfg, "PROJECT_ROOT", tmp):
                pkg = generate_youtube_package("ep_s", force=True, llm_client=fake_llm)
                self.assertEqual(pkg["upload_target"], "youtube_shorts")
                self.assertIn("#Shorts", pkg["hashtags"])
                self.assertLessEqual(len(pkg["tags_csv"]), 500)
                self.assertTrue((ep_dir / "youtube_package.json").exists())
                self.assertTrue((ep_dir / "youtube_package.md").exists())
                self.assertTrue(any(c["status"] == "PASS" for c in pkg["compliance"]))

    def test_flask_packaging_and_cli(self) -> None:
        app = studio_server.create_app()
        client = app.test_client()
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ep_dir = tmp / "episodes" / "ep_fixture_pkg"
            ep_dir.mkdir(parents=True)
            for fname in ("brief.json", "outline.json", "narasi.txt", "vo.wav", "visual_plan.json"):
                shutil.copy(FIXTURES_DIR / "sample_short" / fname, ep_dir / fname)
            with patch.object(cfg, "PROJECT_ROOT", tmp):
                r = client.get("/api/packaging/ep_fixture_pkg")
                self.assertEqual(r.status_code, 200)

        r_bad = client.get("/api/packaging/..%2F..%2F.env")
        self.assertIn(r_bad.status_code, (400, 403, 404))

        with patch(
            "studio.packaging.generate_youtube_package",
            return_value={
                "episode_id": "ep_fixture_pkg",
                "upload_target": "youtube_main",
                "canvas_format": "landscape",
                "titles": ["T1"],
                "tags_csv": "apollo, nasa",
                "compliance": [{"status": "PASS", "item": "Test", "detail": "OK"}],
            },
        ):
            parser = cli.build_parser()
            args = parser.parse_args(["package", "--episode", "episodes/ep_fixture_pkg"])
            self.assertEqual(args.func(args), 0)

    def test_no_tests_read_real_episodes_dir(self) -> None:
        """Guardrail: unit tests must use tests/fixtures/ or tempfile, never real PROJECT_ROOT/episodes/<ep>."""
        import re

        tests_dir = PROJECT_ROOT / "tests"
        pat = re.compile(r'PROJECT_ROOT\s*/\s*["\']episodes["\']\s*/')
        for py in sorted(tests_dir.glob("test_*.py")):
            txt = py.read_text(encoding="utf-8")
            self.assertIsNone(
                pat.search(txt),
                f"{py.name} reads directly from real episodes folder; use tests/fixtures/ or tempfile instead.",
            )


if __name__ == "__main__":
    unittest.main()
