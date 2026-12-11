"""Unit and integration tests for Fase S2 (Hybrid Niche & Topic Research)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import cli
import server as studio_server
import studio.config as cfg
from studio.trends import (
    delete_trend_history_item,
    fetch_autocomplete_suggestions,
    get_upcoming_seasonal_hooks,
    list_trends_history,
    parse_youtube_autocomplete,
    run_niche_check,
    run_trend_research,
)


class TestFaseS2(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.p1 = patch.object(cfg, "DATA_DIR", self.tmp_dir)
        self.p2 = patch.object(cfg, "JOBS_PATH", self.tmp_dir / "jobs.json")
        self.p1.start()
        self.p2.start()

    def tearDown(self) -> None:
        self.p2.stop()
        self.p1.stop()
        self._tmp.cleanup()

    def test_autocomplete_parser_and_offline_fallback(self) -> None:
        parsed = parse_youtube_autocomplete(["apollo", ["apollo 11 documentary", "apollo 13"]])
        self.assertEqual(parsed, ["apollo 11 documentary", "apollo 13"])
        self.assertEqual(parse_youtube_autocomplete({}), [])

        with patch("studio.trends.requests.get", side_effect=OSError("offline")):
            res = fetch_autocomplete_suggestions("apollo", lang="en")
            self.assertEqual(res, [])

    def test_seasonal_calendar(self) -> None:
        hooks = get_upcoming_seasonal_hooks(ref_date=date(2026, 4, 1), months_ahead=3)
        months = {h["month"] for h in hooks}
        self.assertIn("May", months)
        self.assertIn("June", months)
        self.assertIn("July", months)

    def test_research_niche_check_and_history_persistence(self) -> None:
        fake_llm = MagicMock()
        fake_llm.generate.return_value = json.dumps(
            {
                "ideas": [
                    {
                        "title": "The Apollo Guidance Computer",
                        "topic": "How MIT built a 40-pound computer to land on the Moon.",
                        "ctr_score": 90,
                        "archive_score": 95,
                        "copyright_risk": "low",
                        "recommended_target": "youtube_main",
                        "recommended_duration_minutes": 12.0,
                        "hook_angle": "64 kilobytes of memory vs your phone",
                        "era_context": "1960s NASA MIT",
                        "search_era_keywords": ["Apollo Guidance Computer", "NASA 1969"],
                        "reasoning": "Abundant NASA/Wikimedia public domain photos.",
                    }
                ]
            }
        )

        with patch("studio.trends.fetch_autocomplete_suggestions", return_value=["apollo documentary"]):
            rec = run_trend_research("apollo", lang="en", target="youtube_main", llm_client=fake_llm)

        self.assertEqual(rec["type"], "research")
        self.assertEqual(len(rec["ideas"]), 1)
        self.assertEqual(len(list_trends_history()), 1)

        fake_llm.generate.return_value = json.dumps(
            {
                "niche": "Cold War Submarines",
                "overall_score": 86,
                "archive_strength": "strong",
                "copyright_risk": "low",
                "recommended_target": "youtube_main",
                "competition_gap": "Few technical deep dives.",
                "archive_assessment": "Strong Prelinger Navy footage.",
                "episode_angles": [
                    {
                        "title": "Project Azorian",
                        "topic": "CIA raising a sunken Soviet sub.",
                        "recommended_target": "youtube_main",
                        "recommended_duration_minutes": 15.0,
                        "hook_angle": "3 miles under the Pacific",
                        "era_context": "1970s Cold War",
                        "search_era_keywords": ["Cold War submarine", "US Navy 1970s"],
                    }
                ],
            }
        )
        with patch("studio.trends.fetch_autocomplete_suggestions", return_value=["cold war sub"]):
            nc = run_niche_check("Cold War Submarines", lang="en", llm_client=fake_llm)
        self.assertEqual(nc["type"], "niche_check")
        self.assertEqual(len(list_trends_history()), 2)

        self.assertTrue(delete_trend_history_item(rec["id"]))
        self.assertEqual(len(list_trends_history()), 1)

    def test_flask_trends_endpoints(self) -> None:
        app = studio_server.create_app()
        client = app.test_client()

        r_hist = client.get("/api/trends/history")
        self.assertEqual(r_hist.status_code, 200)
        data = r_hist.get_json()
        self.assertTrue(data["ok"])
        self.assertIn("seasonal_hooks", data)

        r_bad = client.post("/api/trends/research", json={"seed": ""})
        self.assertEqual(r_bad.status_code, 400)

    def test_cli_trend_subcommand(self) -> None:
        fake_res = {
            "seed": "Space Race",
            "lang": "en",
            "target": "youtube_main",
            "autocomplete_signals": ["space race documentary"],
            "ideas": [
                {
                    "title": "Sputnik Shock",
                    "recommended_target": "youtube_main",
                    "ctr_score": 85,
                    "archive_score": 90,
                    "copyright_risk": "low",
                }
            ],
        }
        with patch("studio.trends.run_trend_research", return_value=fake_res):
            parser = cli.build_parser()
            args = parser.parse_args(["trend", "--seed", "Space Race", "--lang", "en"])
            rc = args.func(args)
            self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
