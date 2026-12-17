"""Clips that are only a moment long, and files that are no animal recording, never go into the analysis."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

os.environ.setdefault("MKS_BACKUP_OFF", "1")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mousekinetics.modules.analysis import clipcheck  # noqa: E402


def _video(path: Path, seconds: float, fps: int = 10) -> None:
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (64, 48))
    for i in range(int(seconds * fps)):
        w.write(np.full((48, 64, 3), (i * 7) % 255, np.uint8))
    w.release()


class TestClipCheck(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_clip_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_short_clip_is_a_problem_and_a_long_one_is_not(self) -> None:
        _video(self.tmp / "short.avi", 1.0)
        _video(self.tmp / "long.avi", 5.0)
        self.assertIn("csak", clipcheck.problem(self.tmp / "short.avi"))
        self.assertEqual(clipcheck.problem(self.tmp / "long.avi"), "")

    def test_unreadable_small_file_is_a_broken_recording(self) -> None:
        (self.tmp / "x.avi").write_bytes(b"not a video")
        self.assertIn("nem olvasható", clipcheck.problem(self.tmp / "x.avi"))

    def test_truncated_mp4_is_a_broken_recording(self) -> None:
        # the start of a real mp4 container, cut off before any frame
        head = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 80_000
        (self.tmp / "cut.mp4").write_bytes(head)
        self.assertNotEqual(clipcheck.problem(self.tmp / "cut.mp4"), "")


class TestListAndRun(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415


        app_mod = make_app_module()

        self.app_mod = app_mod
        self.client = TestClient(app_mod.app)
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_clip2_"))
        r = self.client.post("/api/project/create", json={"folder": str(self.tmp / "p"), "name": "T", "code": "EXP1",
                                                           "tests": ["letra"], "sessions": [{"name": "t0", "date": "2026-01-01"}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.client.put("/api/project/animals", json={"csv_text": "Egyed_ID;Bevon\nA1;igen\n"})
        rec = self.tmp / "p" / "felvetelek" / "t0"
        rec.mkdir(parents=True)
        _video(rec / "EXP1_letra_t0_A1_p1.avi", 1.0)  # a stub
        _video(rec / "EXP1_letra_t0_A1_p2.avi", 5.0)
        _video(rec / "calib_clip.avi", 5.0)

    def tearDown(self) -> None:
        self.app_mod._STATE["project"] = None
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _items(self) -> dict[str, dict]:
        return {i["name"]: i for i in self.client.get("/api/analysis/videos").json()["items"]}

    def test_short_clip_cannot_be_analysed(self) -> None:
        it = self._items()
        self.assertEqual(it["EXP1_letra_t0_A1_p1.avi"]["status"], "rövid")
        self.assertIn("s hosszú", it["EXP1_letra_t0_A1_p1.avi"]["warning"])
        self.assertEqual(it["EXP1_letra_t0_A1_p2.avi"]["status"], "új")
        r = self.client.post("/api/analysis/run", json={"paths": [it["EXP1_letra_t0_A1_p1.avi"]["path"]]})
        self.assertEqual(r.status_code, 400)

    def test_calibration_clip_in_the_recordings_folder_is_moved_away(self) -> None:
        path = self._items()["calib_clip.avi"]["path"]
        r = self.client.post("/api/analysis/not-animal", json={"paths": [path]}).json()
        self.assertEqual((r["changed"], r["moved"]), (1, 1))
        self.assertNotIn("calib_clip.avi", {i["name"] for i in r["items"]})
        self.assertFalse(Path(path).exists())
        self.assertTrue((self.tmp / "p" / "kalibracio" / "felvetelek" / "calib_clip.avi").is_file())

    def test_marking_an_outside_file_as_not_an_animal_recording(self) -> None:
        outside = self.tmp / "extern"
        outside.mkdir()
        _video(outside / "test_shot.avi", 5.0)
        self.client.post("/api/analysis/sources", json={"folder": str(outside)})
        path = self._items()["test_shot.avi"]["path"]
        r = self.client.post("/api/analysis/not-animal", json={"paths": [path]}).json()
        self.assertEqual((r["changed"], r["moved"]), (1, 0))
        it = {i["name"]: i for i in r["items"]}["test_shot.avi"]
        self.assertEqual(it["status"], "nem állat")
        self.assertTrue(Path(path).exists())  # an outside file stays where it is
        self.assertEqual(self.client.post("/api/analysis/run", json={"paths": [path]}).status_code, 400)
        r = self.client.post("/api/analysis/not-animal", json={"paths": [path], "on": False}).json()
        self.assertNotEqual({i["name"]: i for i in r["items"]}["test_shot.avi"]["status"], "nem állat")


if __name__ == "__main__":
    unittest.main()
