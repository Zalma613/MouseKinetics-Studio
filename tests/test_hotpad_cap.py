"""The hot plate score cap is the one the analysis ran with, not a hard-wired 20 s."""

from __future__ import annotations

import csv
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "mousekinetics" / "engine"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import pandas as pd  # noqa: E402
import stats_engine as se  # noqa: E402

from mousekinetics.modules.analysis import hotpad_beep, inventory  # noqa: E402
from mousekinetics.modules.stats import run_stats  # noqa: E402


def _write_table(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = list(rows[0])
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, delimiter=";")
        w.writeheader()
        w.writerows(rows)


class TestStatsUsesTheRecordedCap(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_cap_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _load(self, rows: list[dict[str, str]]) -> pd.DataFrame:
        _write_table(self.tmp / "hotpad" / "t0" / "hotpad.csv", rows)
        cfg = se.RoundConfig(name="x", root=self.tmp, times=["t0"], hotpad_sources=[{"time": "t0", "csv": "hotpad/t0/hotpad.csv"}])
        return se.load_hotpad(cfg)[0]

    def test_cap_30_keeps_a_25_second_time(self) -> None:
        df = self._load([{"Egyed_ID": "1", "Allat_Ideje_mp": "25.0", "Allat_Ideje_Forras": "Reakció", "Pontozasi_Plafon_mp": "30"}])
        self.assertEqual((float(df["Ido_s"][0]), int(df["Esemeny"][0])), (25.0, 1))  # not cut to 20, not censored

    def test_time_above_the_recorded_cap_is_censored_at_the_cap(self) -> None:
        df = self._load([{"Egyed_ID": "1", "Allat_Ideje_mp": "25.0", "Allat_Ideje_Forras": "Reakció", "Pontozasi_Plafon_mp": "20"}])
        self.assertEqual((float(df["Ido_s"][0]), int(df["Esemeny"][0])), (20.0, 0))

    def test_results_without_a_cap_keep_the_old_default(self) -> None:
        df = self._load([{"Egyed_ID": "1", "Allat_Ideje_mp": "25.0", "Allat_Ideje_Forras": "Reakció"}])
        self.assertEqual((float(df["Ido_s"][0]), float(df["Plafon_s"][0])), (20.0, se.HOTPAD_CAP_S))

    def test_comparison_with_different_caps_is_an_error(self) -> None:
        hp = pd.DataFrame({"Egyed_ID": list("abcdef"), "Ido": ["t0"] * 6, "Ido_s": [5.0, 6, 7, 8, 9, 10],
                           "Esemeny": [1] * 6, "Plafon_s": [20.0, 20, 20, 30, 30, 30], "G": list("XXXYYY")})
        res = se.hotpad_comparison(hp, {"name": "c", "factor": "G"}, "t0")
        self.assertIn("eltérő pontozási plafon", res["hiba"])
        hp["Plafon_s"] = 30.0
        self.assertNotIn("hiba", se.hotpad_comparison(hp, {"name": "c", "factor": "G"}, "t0"))


class TestAnalysisWritesTheCap(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_cap2_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_beep_analysis_applies_and_records_the_cap(self) -> None:
        video = self.tmp / "v.mp4"
        video.write_bytes(b"x")
        found = {"beeps": [], "duration_s": 60.0, "envelope": [],
                 "suggestion": {"status": "pair", "t_start": 2.0, "t_stop": 27.0, "raw_latency_s": 25.0, "latency_s": 25.0, "censored": False}}
        with mock.patch.object(hotpad_beep, "detect_video_beeps", return_value=found):
            hotpad_beep.write_hotpad_beep_subject(video, "A1", self.tmp / "out", cutoff_s=40.0, score_cap_s=30.0)
            row = _read_row(self.tmp / "out" / "Egyed_A1_hotpad" / "egyed_A1_hotpad_osszesito.csv")
            self.assertEqual((row["Allat_Ideje_mp"], row["Cutoff_Elerve"], row["Pontozasi_Plafon_mp"]), ("25.00", "Nem", "30.00"))
            hotpad_beep.write_hotpad_beep_subject(video, "A1", self.tmp / "out", cutoff_s=40.0, score_cap_s=20.0)
            row = _read_row(self.tmp / "out" / "Egyed_A1_hotpad" / "egyed_A1_hotpad_osszesito.csv")
            self.assertEqual((row["Allat_Ideje_mp"], row["Cutoff_Elerve"]), ("20.00", "Igen"))

    def test_source_record_carries_the_scoring_and_staging_reads_it(self) -> None:
        video = self.tmp / "v.mp4"
        video.write_bytes(b"x")
        out = self.tmp / "eredmenyek" / "hotpad" / "t0"
        (out / "Egyed_A1_hotpad").mkdir(parents=True)
        inventory.write_sources(out, [{"path": str(video), "animal": "A1", "trial": 1}], {"cutoff_sec": 40.0, "score_cap_sec": 30.0})
        self.assertEqual(run_stats._recorded_cap(out, "A1"), 30.0)
        self.assertEqual(run_stats._recorded_cap(out, "B2"), 0.0)


def _read_row(path: Path) -> dict[str, str]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return next(csv.DictReader(fh, delimiter=";"))


if __name__ == "__main__":
    unittest.main()
