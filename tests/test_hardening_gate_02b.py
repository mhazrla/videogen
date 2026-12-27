"""Unit tests for Stage 02b Fail-Fast Pre-Render Gate & Storyboard HTML."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image


def _load_02b():
    p = Path(__file__).resolve().parent.parent / "scripts" / "02b_validate_plan.py"
    spec = importlib.util.spec_from_file_location("stage_02b", p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["stage_02b"] = mod
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def _make_clean_episode(
    tmp_path: Path,
    n_beats: int = 20,
    ratio: float = 0.55,
    stratified: bool = True,
) -> Path:
    ep_dir = tmp_path / "episodes" / "ep_test_02b"
    media_dir = ep_dir / "work" / "media"
    media_dir.mkdir(parents=True, exist_ok=True)

    (ep_dir / "brief.json").write_text(
        json.dumps(
            {
                "episode_id": "ep_test_02b",
                "title": "Escalator Step Geometry",
                "topic": "Escalator steps and EN 115-1 safety",
                "target_duration_minutes": 4.0,
                "era_context": "Modern transit engineering",
                "search_era_keywords": ["escalator steps"],
                "enable_motion_diagrams": True,
                "motion_diagram_ratio": ratio,
                "strict_unique_scenes": True,
                "sources_enabled": ["wikimedia", "openverse"],
            }
        ),
        encoding="utf-8",
    )

    beats = []
    approved = []
    # Pick ~55% diagram indices evenly across all 4 quartiles (skip beat 1)
    diag_indices = {2, 4, 6, 8, 10, 12, 14, 15, 16, 18, 20} if stratified else set(range(2, 13))
    tpl_cycle = ["annotated_media", "layered_svg", "split_compare", "metric_counter", "physics_curve", "process_flow"]
    t_cursor = 0.0
    for i in range(1, n_beats + 1):
        fname = f"wikimedia_esc_{i:02d}.jpg"
        Image.new("RGB", (1000, 700), (60, 70, 90)).save(media_dir / fname)
        (media_dir / f"wikimedia_esc_{i:02d}.meta.json").write_text(
            json.dumps(
                {
                    "filename": fname,
                    "media_type": "image",
                    "title": f"Subway escalator truss detail {i}",
                    "source_name": "Wikimedia",
                    "license": "CC BY-SA 4.0",
                    "url": "https://example.org",
                }
            ),
            encoding="utf-8",
        )
        approved.append(fname)

        is_diag = i in diag_indices
        tpl = tpl_cycle[i % len(tpl_cycle)] if is_diag else ""
        spec = None
        if is_diag:
            if tpl == "physics_curve":
                data = {"title": f"CURVE {i}", "xLabel": "X", "yLabel": "Y", "series": [{"label": "S", "points": [{"x": 0, "y": 0.5}, {"x": 10, "y": 1.0}]}]}
            elif tpl == "annotated_media":
                data = {"title": f"HUD {i}", "mediaSrc": fname, "callouts": [{"x": 0.5, "y": 0.5, "label": "30 DEG"}]}
            else:
                data = {"title": f"DIAG {i}"}
            spec = {"template": tpl, "data": data}

        beats.append(
            {
                "beat_index": i,
                "start_sec": t_cursor,
                "end_sec": t_cursor + 4.0,
                "duration_sec": 4.0,
                "narration_text": f"Escalator step assembly {i} runs at 30 degrees incline.",
                "asset_filename": fname,
                "media_type": "motion_diagram" if is_diag else "image",
                "asset_type": "motion_diagram" if is_diag else "image",
                "diagram_spec": spec,
                "similarity_score": 0.28,
            }
        )
        t_cursor += 4.0

    (ep_dir / "work" / "approved_assets.json").write_text(
        json.dumps({"episode_id": "ep_test_02b", "total": len(approved), "assets": approved}),
        encoding="utf-8",
    )
    (ep_dir / "visual_plan.json").write_text(
        json.dumps({"episode_id": "ep_test_02b", "total_duration_sec": t_cursor, "beats": beats}),
        encoding="utf-8",
    )
    return ep_dir


class TestHardeningGate02b(unittest.TestCase):
    def test_clean_plan_passes_and_writes_storyboard_html(self) -> None:
        mod02b = _load_02b()
        with tempfile.TemporaryDirectory() as tmp:
            ep_dir = _make_clean_episode(Path(tmp))
            rep = mod02b.validate_episode_plan(ep_dir)
            self.assertTrue(rep["passed"], rep["errors"])
            self.assertEqual(rep["metrics"]["max_asset_reuse"], 1)
            self.assertTrue((ep_dir / "work" / "storyboard.html").exists())
            html_txt = (ep_dir / "work" / "storyboard.html").read_text(encoding="utf-8")
            self.assertIn("GATE 02b: PASS", html_txt)

    def test_cross_episode_asset_fails(self) -> None:
        mod02b = _load_02b()
        with tempfile.TemporaryDirectory() as tmp:
            ep_dir = _make_clean_episode(Path(tmp))
            vp = json.loads((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))
            vp["beats"][0]["asset_filename"] = "wikimedia_from_ep02_missing.jpg"
            (ep_dir / "visual_plan.json").write_text(json.dumps(vp), encoding="utf-8")
            rep = mod02b.validate_episode_plan(ep_dir)
            self.assertFalse(rep["passed"])
            self.assertTrue(any("[Isolation]" in e for e in rep["errors"]))

    def test_reuse_gt_1_fails(self) -> None:
        mod02b = _load_02b()
        with tempfile.TemporaryDirectory() as tmp:
            ep_dir = _make_clean_episode(Path(tmp))
            vp = json.loads((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))
            vp["beats"][2]["asset_filename"] = vp["beats"][0]["asset_filename"]
            (ep_dir / "visual_plan.json").write_text(json.dumps(vp), encoding="utf-8")
            rep = mod02b.validate_episode_plan(ep_dir)
            self.assertFalse(rep["passed"])
            self.assertTrue(any("[Zero-Repeat]" in e for e in rep["errors"]))

    def test_q2_q4_zero_remotion_fails(self) -> None:
        mod02b = _load_02b()
        with tempfile.TemporaryDirectory() as tmp:
            # All diagrams clumped in beats 2..12 -> Q3/Q4 = 0%
            ep_dir = _make_clean_episode(Path(tmp), stratified=False)
            rep = mod02b.validate_episode_plan(ep_dir)
            self.assertFalse(rep["passed"])
            self.assertTrue(any("Quartile Q4" in e for e in rep["errors"]))

    def test_zero_decimal_and_wrong_meters_unit_fail(self) -> None:
        mod02b = _load_02b()
        with tempfile.TemporaryDirectory() as tmp:
            ep_dir = _make_clean_episode(Path(tmp))
            vp = json.loads((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))
            vp["beats"][0]["stat_callout"] = {"value": "30 METERS", "label": "VERTICAL SCALE"}
            vp["beats"][1]["narration_text"] = "Standard speed is 0.5 m/s."
            vp["beats"][1]["diagram_spec"] = {
                "template": "physics_curve",
                "data": {"title": "SPEED", "xLabel": "T", "yLabel": "V", "series": [{"label": "0.0 m/s", "points": [{"x": 0, "y": 0}, {"x": 1, "y": 1}]}]},
            }
            (ep_dir / "visual_plan.json").write_text(json.dumps(vp), encoding="utf-8")
            rep = mod02b.validate_episode_plan(ep_dir)
            self.assertFalse(rep["passed"])
            self.assertTrue(any("[UnitIntegrity]" in e for e in rep["errors"]))
            self.assertTrue(any("[NumberIntegrity]" in e for e in rep["errors"]))

    def test_anderten_lock_off_topic_fails(self) -> None:
        mod02b = _load_02b()
        with tempfile.TemporaryDirectory() as tmp:
            ep_dir = _make_clean_episode(Path(tmp))
            bad_fn = "wikivid_Anderten_lock_locking_time_lapse_ani.mp4"
            (ep_dir / "work" / "media" / bad_fn).write_bytes(b"FAKE")
            vp = json.loads((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))
            vp["beats"][0]["asset_filename"] = bad_fn
            (ep_dir / "visual_plan.json").write_text(json.dumps(vp), encoding="utf-8")
            rep = mod02b.validate_episode_plan(ep_dir)
            self.assertFalse(rep["passed"])
            self.assertTrue(any("[OffTopic]" in e for e in rep["errors"]))

    def test_numeric_id_metadata_off_topic_fails(self) -> None:
        mod02b = _load_02b()
        cases = [
            {"title": "Pixabay | iron bridge, cast-iron bridge", "tags": []},
            {"title": "Canal view", "tags": ["lock", "cargo barge"]},
            {"title": "Dream scene", "tags": [], "description": "fairy floating island"},
        ]
        for idx, meta_extra in enumerate(cases):
            with tempfile.TemporaryDirectory() as tmp:
                ep_dir = _make_clean_episode(Path(tmp))
                fn = f"px_9981{idx}.jpg"
                Image.new("RGB", (1000, 700), (80, 80, 80)).save(ep_dir / "work" / "media" / fn)
                (ep_dir / "work" / "media" / f"px_9981{idx}.meta.json").write_text(
                    json.dumps(
                        {
                            "filename": fn,
                            "media_type": "image",
                            "source_name": "Pixabay",
                            "license": "Pixabay License",
                            "url": "https://example.org",
                            **meta_extra,
                        }
                    ),
                    encoding="utf-8",
                )
                vp = json.loads((ep_dir / "visual_plan.json").read_text(encoding="utf-8"))
                vp["beats"][0]["asset_filename"] = fn
                (ep_dir / "visual_plan.json").write_text(json.dumps(vp), encoding="utf-8")
                rep = mod02b.validate_episode_plan(ep_dir)
                self.assertFalse(rep["passed"], f"Expected FAIL for {meta_extra}")
                self.assertTrue(any("[OffTopic]" in e for e in rep["errors"]), rep["errors"])

    def test_interlock_and_drive_lock_allowed(self) -> None:
        mod02b = _load_02b()
        with tempfile.TemporaryDirectory() as tmp:
            ep_dir = _make_clean_episode(Path(tmp))
            fn = "wikimedia_esc_01.jpg"
            (ep_dir / "work" / "media" / "wikimedia_esc_01.meta.json").write_text(
                json.dumps(
                    {
                        "filename": fn,
                        "media_type": "image",
                        "title": "Escalator comb plate interlock and drive lock mechanism",
                        "source_name": "Wikimedia",
                        "license": "CC BY-SA 4.0",
                        "url": "https://example.org",
                        "keywords": ["interlock", "drive lock"],
                    }
                ),
                encoding="utf-8",
            )
            rep = mod02b.validate_episode_plan(ep_dir)
            self.assertTrue(rep["passed"], rep["errors"])


if __name__ == "__main__":
    unittest.main()
