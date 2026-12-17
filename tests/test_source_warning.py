"""Statistics and export say when they would use results whose source video is unknown or another file."""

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

from mousekinetics.modules.analysis import inventory as inv  # noqa: E402


class TestSourceWarning(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415


        app_mod = make_app_module()

        self.app_mod = app_mod
        self.client = TestClient(app_mod.app)
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_warn_"))
        r = self.client.post("/api/project/create", json={"folder": str(self.tmp / "p"), "name": "T", "code": "EXP1",
                                                           "tests": ["letra"], "sessions": [{"name": "t0", "date": "2026-01-01"}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.client.put("/api/project/animals", json={"csv_text": "Egyed_ID;Bevon\nA1;igen\nA2;igen\n"})
        rec = self.tmp / "p" / "felvetelek" / "t0"
        rec.mkdir(parents=True)
        for a in ("A1", "A2"):
            (rec / f"EXP1_letra_t0_{a}_p1.mp4").write_bytes(b"video " + a.encode())
        self.out = self.tmp / "p" / "eredmenyek" / "letra" / "t0"

    def tearDown(self) -> None:
        self.app_mod._STATE["project"] = None
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_clean_results_give_no_warning(self) -> None:
        (self.out / "Egyed_A1_eredmenyek").mkdir(parents=True)
        v = self.tmp / "p" / "felvetelek" / "t0" / "EXP1_letra_t0_A1_p1.mp4"
        inv.write_sources(self.out, [{"path": str(v), "animal": "A1", "trial": 1}])
        for url in ("/api/stats", "/api/export"):
            si = self.client.get(url).json()["source_issues"]
            self.assertEqual((si["unknown"], si["other"]), (0, 0), url)

    def test_imported_and_foreign_results_are_counted(self) -> None:
        (self.out / "Egyed_A1_eredmenyek").mkdir(parents=True)  # no record: imported
        (self.out / "Egyed_A2_eredmenyek").mkdir(parents=True)
        v = self.tmp / "p" / "felvetelek" / "t0" / "EXP1_letra_t0_A2_p1.mp4"
        inv.write_sources(self.out, [{"path": str(v), "animal": "A2", "trial": 1}])
        v.write_bytes(b"a different recording now")
        for url in ("/api/stats", "/api/export"):
            si = self.client.get(url).json()["source_issues"]
            self.assertEqual((si["unknown"], si["other"]), (1, 1), url)
            self.assertEqual(len(si["examples"]), 2)


if __name__ == "__main__":
    unittest.main()
