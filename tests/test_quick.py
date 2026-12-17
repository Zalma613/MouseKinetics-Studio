"""Quick analysis of a single video: no project is asked for; several animals only lead to an offer."""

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

from mousekinetics.core import project as proj_mod  # noqa: E402


class TestQuick(unittest.TestCase):
    def setUp(self) -> None:
        from mousekinetics.modules.analysis import clipcheck as _cc  # noqa: PLC0415

        self._cc_old, _cc.LENIENT_UNREADABLE = _cc.LENIENT_UNREADABLE, True  # placeholder bytes stand in for videos
        self.addCleanup(setattr, _cc, "LENIENT_UNREADABLE", self._cc_old)
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        self.app_mod = app_mod
        self.client = TestClient(app_mod.app)
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_quick_"))
        self._old = os.environ.get("MKS_QUICK_DIR")
        os.environ["MKS_QUICK_DIR"] = str(self.tmp / "quick")
        app_mod._STATE["project"] = None

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("MKS_QUICK_DIR", None)
        else:
            os.environ["MKS_QUICK_DIR"] = self._old
        self.app_mod._STATE["project"] = None
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _upload(self, name: str, **q: str):
        qs = "&".join(f"{k}={v}" for k, v in {"filename": name, **q}.items())
        return self.client.post(f"/api/analysis/import-video?{qs}", content=b"fake-video")

    def test_one_video_without_project(self) -> None:
        self.assertEqual(self.client.post("/api/analysis/import-video?filename=a.mp4", content=b"x").status_code, 409)
        r = self.client.post("/api/quick/start")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["quick"])
        self.assertEqual(self.client.post("/api/quick/start").json()["folder"], r.json()["folder"])  # reused

        up = self._upload("clip one.mp4")
        self.assertEqual(up.status_code, 200, up.text)
        item = up.json()["items"][0]
        self.assertNotEqual(item["status"], "ismeretlen")  # known at once, nothing to identify
        self.assertEqual(item["test"], "letra")
        self.assertEqual(len(self.client.get("/api/project").json()["animals"]), 1)

        # a second video is a second animal: the page then offers a project, nothing is forced
        up2 = self._upload("clip_two.mp4", test="hotpad")
        self.assertEqual(up2.status_code, 200, up2.text)
        self.assertEqual(len({i["animal"] for i in up2.json()["items"]}), 2)

    def test_not_offered_as_project(self) -> None:
        self.client.post("/api/quick/start")
        folder = Path(self.client.get("/api/project").json()["folder"])
        self.assertTrue(proj_mod.is_quick_folder(folder))
        self.assertIsNone(proj_mod.detect_project_folder(folder))
        found = proj_mod.discover_projects(roots=[folder.parent], max_depth=3, time_budget_s=2.0)
        self.assertEqual([f for f in found if str(folder) in f["folder"]], [])

    def test_keep_as_project(self) -> None:
        self.client.post("/api/quick/start")
        self._upload("MousE7.mp4")
        r = self.client.post("/api/quick/promote", json={"name": "Saved video"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["quick"])
        self.assertEqual(r.json()["name"], "Saved video")
        folder = Path(r.json()["folder"])
        self.assertFalse(proj_mod.is_quick_folder(folder))
        self.assertIsNotNone(proj_mod.detect_project_folder(folder))
        self.assertEqual(self.client.post("/api/quick/promote", json={"name": "x"}).status_code, 409)
        items = self.client.get("/api/analysis/videos").json()["items"]
        self.assertEqual([i["warning"] for i in items], [""])  # no "other project" warning after the new code

    def test_regular_project_blocks_quick(self) -> None:
        self.client.post("/api/project/create", json={"folder": str(self.tmp / "p"), "name": "P", "code": "P1",
                                                                    "tests": ["letra"], "sessions": [{"name": "A", "date": "2027-01-01"}]})
        self.assertEqual(self.client.post("/api/quick/start").status_code, 409)


if __name__ == "__main__":
    unittest.main()
