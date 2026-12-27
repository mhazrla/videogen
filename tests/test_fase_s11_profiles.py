"""Unit tests for Fase S11 Part 6: Multi-Channel Profiles & 1-Click Niche Presets."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from server import create_app
from studio.profiles import (
    delete_profile,
    duplicate_profile,
    export_profile_json,
    get_profile,
    import_profile_json,
    list_niche_presets,
    list_profiles,
    save_profile,
)


class TestProfilesAndPresetsS11(unittest.TestCase):
    def test_profile_crud_duplicate_export_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "profiles"
            profs = list_profiles(pdir)
            self.assertGreaterEqual(len(profs), 1)

            saved = save_profile(
                {
                    "id": "eng_channel",
                    "name": "Engineering Channel",
                    "accent_color": "#38BDF8",
                    "motion_diagram_ratio": 0.30,
                    "objects_only": True,
                },
                profiles_dir=pdir,
            )
            self.assertEqual(saved["id"], "eng_channel")
            loaded = get_profile("eng_channel", profiles_dir=pdir)
            self.assertEqual(loaded["name"], "Engineering Channel")

            dup = duplicate_profile("eng_channel", new_name="Engineering Alt", profiles_dir=pdir)
            self.assertEqual(dup["name"], "Engineering Alt")
            self.assertNotEqual(dup["id"], "eng_channel")

            exported = export_profile_json("eng_channel", profiles_dir=pdir)
            data = json.loads(exported)
            data["id"] = "imported_channel"
            data["name"] = "Imported Channel"
            imp = import_profile_json(json.dumps(data), profiles_dir=pdir)
            self.assertEqual(imp["id"], "imported_channel")

            self.assertTrue(delete_profile("imported_channel", profiles_dir=pdir))
            self.assertFalse(delete_profile("imported_channel", profiles_dir=pdir))

    def test_niche_presets_and_flask_endpoints(self) -> None:
        niches = list_niche_presets()
        self.assertEqual(len(niches), 5)
        app = create_app()
        client = app.test_client()
        r_np = client.get("/api/niche-presets")
        self.assertEqual(r_np.status_code, 200)
        self.assertEqual(len(r_np.get_json()["presets"]), 5)

        r_pr = client.get("/api/profiles")
        self.assertEqual(r_pr.status_code, 200)
        self.assertGreaterEqual(len(r_pr.get_json()["profiles"]), 1)


if __name__ == "__main__":
    unittest.main()
