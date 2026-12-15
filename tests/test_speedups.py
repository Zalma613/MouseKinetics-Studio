"""Speed-ups that must not change what the program shows."""

from __future__ import annotations

import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mousekinetics.modules.analysis import inventory, jobs  # noqa: E402
from mousekinetics.modules.record import recorder as rec  # noqa: E402


class TestVideoListing(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_listing_skips_results_staging_and_hidden_files(self) -> None:
        for rel in ("a.mov", "sub/b.MP4", "sub/deep/c.avi", "eredmenyek/x/d.mov", "_bemenet/e.mov",
                    "sub/eredmenyek/f.mov", "._g.mov", "sub/h.txt"):
            f = self.tmp / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"x")
        names = sorted(p.relative_to(self.tmp).as_posix() for p in inventory._videos(self.tmp))
        self.assertEqual(names, ["a.mov", "sub/b.MP4", "sub/deep/c.avi"])

    def test_missing_folder_is_empty(self) -> None:
        self.assertEqual(inventory._videos(self.tmp / "nope"), [])


class TestJobProgressCache(unittest.TestCase):
    def test_result_folder_is_listed_at_most_every_two_seconds(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        try:
            job = jobs.Job(id=1, kind="letra", test="letra", session="s", videos=[{}, {}, {}], out_dir=tmp)
            job.state, job.started = "fut", time.time() - 100
            (tmp / "Egyed_A_eredmenyek").mkdir()
            (tmp / "Egyed_B_eredmenyek").mkdir()
            self.assertEqual(job.progress()["done"], 1)
            (tmp / "Egyed_C_eredmenyek").mkdir()
            self.assertEqual(job.progress()["done"], 1)  # still the cached answer
            job._prog_t -= 3
            self.assertEqual(job.progress()["done"], 2)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestPreviewCache(unittest.TestCase):
    def test_same_camera_frame_is_encoded_once(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        try:
            r = rec.Recorder(rec.RecSettings("EXP3", tmp), lambda s: tmp / "felvetelek" / s)
            r.latest = np.full((480, 640, 3), 90, np.uint8)
            r.latest_t = 1.0
            a = r.preview_jpeg()
            self.assertTrue(a)
            self.assertIs(r.preview_jpeg(), a)  # the same bytes object: nothing was encoded again
            r.latest_t = 2.0
            self.assertIsNot(r.preview_jpeg(), a)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
