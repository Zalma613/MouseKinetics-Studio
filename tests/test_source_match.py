"""A result belongs to the video it was made from, not to whichever video sits in the same animal/session slot."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mousekinetics.core import audit  # noqa: E402
from mousekinetics.core.animals import BASE_COLUMNS, write_animals  # noqa: E402
from mousekinetics.core.project import ANIMALS_FILE, create_project  # noqa: E402
from mousekinetics.modules.analysis import inventory as inv  # noqa: E402


class TestSourceMatch(unittest.TestCase):
    def setUp(self) -> None:
        from mousekinetics.modules.analysis import clipcheck as _cc  # noqa: PLC0415

        self._cc_old, _cc.LENIENT_UNREADABLE = _cc.LENIENT_UNREADABLE, True  # placeholder bytes stand in for videos
        self.addCleanup(setattr, _cc, "LENIENT_UNREADABLE", self._cc_old)
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_src_"))
        self.p = create_project(self.tmp / "p", "T", code="EXP1", tests=["letra"],
                                sessions=[{"name": "t0", "date": "2026-01-01"}])
        write_animals(self.p.folder / ANIMALS_FILE, list(BASE_COLUMNS) + ["Bevon"],
                      [{"Egyed_ID": "A1", "Bevon": "igen"}])
        rec = self.p.folder / "felvetelek" / "t0"
        rec.mkdir(parents=True)
        self.v1 = rec / "EXP1_letra_t0_A1_p1.mp4"
        self.v2 = rec / "EXP1_letra_t0_A1_p2.mp4"
        self.v1.write_bytes(b"first video" * 100)
        self.v2.write_bytes(b"other video" * 120)
        self.out = inv.out_dir(self.p, "letra", "t0")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _status(self) -> dict[str, dict]:
        return {i["name"]: i for i in inv.scan(self.p)}

    def _results(self, stem: str = "A1") -> Path:
        d = self.out / f"Egyed_{stem}_eredmenyek"
        d.mkdir(parents=True)
        return d

    def test_only_the_analysed_video_counts(self) -> None:
        d = self._results("A1")
        inv.write_sources(self.out, [{"path": str(self.v1), "animal": "A1", "trial": 1}])
        self.assertTrue((d / inv.SOURCE_FILE).is_file())
        st = self._status()
        self.assertEqual(st[self.v1.name]["status"], "elemezve")
        self.assertEqual(st[self.v2.name]["status"], "új")  # trial 2 has no results of its own

    def test_other_video_in_same_slot_is_flagged(self) -> None:
        self._results("A1")
        inv.write_sources(self.out, [{"path": str(self.v1), "animal": "A1", "trial": 1}])
        self.v1.write_bytes(b"replaced by a different recording")  # same name, different content
        item = self._status()[self.v1.name]
        self.assertEqual(item["status"], "eltérő forrás")
        self.assertTrue(item["warning"])

    def test_same_size_different_content_is_flagged(self) -> None:
        self._results("A1")
        inv.write_sources(self.out, [{"path": str(self.v1), "animal": "A1", "trial": 1}])
        data = bytearray(self.v1.read_bytes())
        data[3] ^= 0xFF
        self.v1.write_bytes(bytes(data))
        self.assertEqual(self._status()[self.v1.name]["status"], "eltérő forrás")

    def test_results_without_a_source_record_are_unknown(self) -> None:
        self._results("A1")  # e.g. imported results
        item = self._status()[self.v1.name]
        self.assertEqual(item["status"], "forrás ismeretlen")
        self.assertIn("importált", item["warning"])

    def test_older_job_record_is_used_when_there_is_no_source_file(self) -> None:
        self._results("A1")
        rec = {"state": "kész", "files": [{"file": self.v1.name, "animal": "A1", "trial": 1,
                                           "fingerprint": audit.fingerprint(self.v1)}]}
        (self.out / "_jegyzokonyv_20260101.json").write_text(json.dumps(rec), encoding="utf-8")
        self.assertEqual(self._status()[self.v1.name]["status"], "elemezve")
        self.v1.write_bytes(b"x")
        self.assertEqual(self._status()[self.v1.name]["status"], "eltérő forrás")


if __name__ == "__main__":
    unittest.main()


class TestFailedVideoKeepsItsOldRecord(TestSourceMatch):
    def test_untouched_result_folder_keeps_its_record(self) -> None:
        import os  # noqa: PLC0415
        import time  # noqa: PLC0415

        d = self._results("A1")
        (d / "tabla.csv").write_text("x", encoding="utf-8")
        inv.write_sources(self.out, [{"path": str(self.v1), "animal": "A1", "trial": 1}])
        old = (d / inv.SOURCE_FILE).read_text(encoding="utf-8")
        past = time.time() - 3600
        for x in (d, d / "tabla.csv", d / inv.SOURCE_FILE):
            os.utime(x, (past, past))
        # a new, different video takes the slot; the engine skipped it (rc 0), so nothing in the folder changed
        self.v1.write_bytes(b"a newer recording of the same slot")
        inv.write_sources(self.out, [{"path": str(self.v1), "animal": "A1", "trial": 1}], since=time.time() - 60)
        self.assertEqual((d / inv.SOURCE_FILE).read_text(encoding="utf-8"), old)
        self.assertEqual(self._status()[self.v1.name]["status"], "eltérő forrás")
        # when the run did write into the folder, the record follows the new video
        (d / "tabla.csv").write_text("y", encoding="utf-8")
        inv.write_sources(self.out, [{"path": str(self.v1), "animal": "A1", "trial": 1}], since=time.time() - 60)
        self.assertEqual(self._status()[self.v1.name]["status"], "elemezve")
