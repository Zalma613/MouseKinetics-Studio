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


class TestJobStatusLock(unittest.TestCase):
    def test_status_does_not_hold_the_lock_while_listing_folders(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        try:
            runner = jobs.JobRunner()
            job = jobs.Job(id=1, kind="letra", test="letra", session="s", videos=[{}], out_dir=tmp)
            job.state, job.started = "fut", time.time() - 10
            runner.jobs.append(job)
            seen: list[bool] = []
            orig = jobs.Job.progress

            def spy(self_job):  # called by to_json
                got = runner.lock.acquire(blocking=False)  # would fail if status() still held the lock
                seen.append(got)
                if got:
                    runner.lock.release()
                return orig(self_job)

            jobs.Job.progress = spy
            try:
                st = runner.status()
            finally:
                jobs.Job.progress = orig
            self.assertEqual(seen, [True])
            self.assertTrue(st["busy"])
            self.assertEqual(len(st["jobs"]), 1)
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
