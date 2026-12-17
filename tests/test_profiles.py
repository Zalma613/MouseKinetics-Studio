"""Profiles: who is working is chosen once, the audit log and the review use it, the video list can be sorted."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("MKS_BACKUP_OFF", "1")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mousekinetics.core import audit, profiles  # noqa: E402


class TestProfiles(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_prof_"))
        self._old = os.environ.get("MKS_SETTINGS_DIR")
        os.environ["MKS_SETTINGS_DIR"] = str(self.tmp)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("MKS_SETTINGS_DIR", None)
        else:
            os.environ["MKS_SETTINGS_DIR"] = self._old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_add_activate_switch_remove(self) -> None:
        self.assertEqual(profiles.listing(), {"profiles": [], "active": ""})
        profiles.add("  Ann   Demo ")
        profiles.add("Bob")
        self.assertEqual(profiles.listing(), {"profiles": ["Ann Demo", "Bob"], "active": "Bob"})
        profiles.add("ann demo", activate=False)  # same name, other case: no duplicate
        self.assertEqual(profiles.listing()["profiles"], ["Ann Demo", "Bob"])
        profiles.set_active("ANN DEMO")
        self.assertEqual(profiles.active(), "Ann Demo")
        with self.assertRaises(ValueError):
            profiles.set_active("Nobody")
        with self.assertRaises(ValueError):
            profiles.add("   ")
        profiles.remove("Ann Demo")
        self.assertEqual(profiles.listing(), {"profiles": ["Bob"], "active": ""})

    def test_old_user_name_becomes_profile(self) -> None:
        from mousekinetics.core import settings  # noqa: PLC0415

        settings.save({"user_name": "Old Name"})
        self.assertEqual(profiles.listing(), {"profiles": ["Old Name"], "active": "Old Name"})
        self.assertEqual(audit.user_name(), "Old Name")

    def test_audit_uses_active_profile(self) -> None:
        profiles.add("Ann Demo")
        e = audit.log(self.tmp, "naplo", {"date": "d"})
        self.assertEqual(e["who"], "Ann Demo")
        profiles.set_active("")
        self.assertNotEqual(audit.log(self.tmp, "naplo", {"date": "d"})["who"], "Ann Demo")


class TestProfileApi(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        self.client = TestClient(app_mod.app)
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_prof_api_"))
        self._old = os.environ.get("MKS_SETTINGS_DIR")
        os.environ["MKS_SETTINGS_DIR"] = str(self.tmp)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("MKS_SETTINGS_DIR", None)
        else:
            os.environ["MKS_SETTINGS_DIR"] = self._old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_flow(self) -> None:
        r = self.client.get("/api/profiles").json()
        self.assertEqual((r["profiles"], r["active"]), ([], ""))
        self.client.post("/api/profiles", json={"name": "Ann Demo"})
        r = self.client.post("/api/profiles", json={"name": "Bob", "activate": False}).json()
        self.assertEqual((r["profiles"], r["active"]), (["Ann Demo", "Bob"], "Ann Demo"))
        r = self.client.put("/api/profiles/active", json={"name": "Bob"}).json()
        self.assertEqual(r["active"], "Bob")
        self.assertEqual(self.client.put("/api/profiles/active", json={"name": "X"}).status_code, 400)
        r = self.client.post("/api/profiles/delete", json={"name": "Bob"}).json()
        self.assertEqual((r["profiles"], r["active"]), (["Ann Demo"], ""))


if __name__ == "__main__":
    unittest.main()
