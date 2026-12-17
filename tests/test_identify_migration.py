"""Identifications made by loose name matching in older versions are not trusted: they become suggestions again."""

from __future__ import annotations

import json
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

from mousekinetics.core import audit  # noqa: E402
from mousekinetics.core.project import create_project  # noqa: E402
from mousekinetics.modules.analysis import clipcheck, inventory as inv  # noqa: E402


class TestOldIdentifications(unittest.TestCase):
    def setUp(self) -> None:
        old, clipcheck.LENIENT_UNREADABLE = clipcheck.LENIENT_UNREADABLE, True  # placeholder bytes stand in for videos
        self.addCleanup(setattr, clipcheck, "LENIENT_UNREADABLE", old)
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_mig_"))
        self.p = create_project(self.tmp / "p", "T", code="EXP1", tests=["letra"],
                                sessions=[{"name": "t0", "date": "2026-01-01"}])
        self.src = self.tmp / "src"
        self.src.mkdir()
        self.old, self.qr, self.ok = (self.src / n for n in ("clip_a.mov", "clip_b.mov", "clip_c.mov"))
        for v in (self.old, self.qr, self.ok):
            v.write_bytes(b"x" * 100)
        ident = {
            str(self.old.resolve()): {"animal": "1", "test": "letra", "session": "t0", "trial": 1, "how": "fájlnév (felismerve)"},
            str(self.qr.resolve()): {"animal": "2", "test": "letra", "session": "t0", "trial": 1},  # a QR card has no "how"
            str(self.ok.resolve()): {"animal": "3", "test": "letra", "session": "t0", "trial": 1, "how": "megerősítve",
                                     "how_fields": {"animal": "megerősítve"}},
        }
        (self.p.folder / "elemzes.json").write_text(
            json.dumps({"sources": [str(self.src.resolve())], "identified": ident}), encoding="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _by_name(self) -> dict[str, dict]:
        return {i["name"]: i for i in inv.scan(self.p)}

    def test_loose_match_becomes_a_suggestion(self) -> None:
        by = self._by_name()
        self.assertEqual(by["clip_a.mov"]["status"], "javasolt")
        self.assertNotEqual(by["clip_a.mov"]["status"], "elemezve")
        self.assertEqual(by["clip_b.mov"]["status"], "új")  # a QR card stays trusted
        self.assertEqual(by["clip_c.mov"]["status"], "új")  # a confirmed one stays trusted

    def test_migration_is_logged_once_and_the_user_can_confirm(self) -> None:
        self._by_name()
        self._by_name()
        events = [e for e in audit.read(self.p.folder) if e["action"] == "azonositas_migracio"]
        self.assertEqual([e["details"]["videos"] for e in events], [1])
        saved = json.loads((self.p.folder / "elemzes.json").read_text(encoding="utf-8"))["identified"]
        self.assertTrue(all(v.startswith("javaslat") for v in saved[str(self.old.resolve())]["how_fields"].values()))


class TestFolderTemplate(unittest.TestCase):
    def setUp(self) -> None:
        old, clipcheck.LENIENT_UNREADABLE = clipcheck.LENIENT_UNREADABLE, True
        self.addCleanup(setattr, clipcheck, "LENIENT_UNREADABLE", old)
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_tpl_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.p = create_project(self.tmp / "p", "T", code="EXP1", tests=["letra"],
                                sessions=[{"name": "t0", "date": "2026-01-01"}])
        (self.p.folder / "animals.csv").exists()
        rows = ["Egyed_ID", "D9", "1"]
        (self.p.folder / "allatok.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
        self.src = self.tmp / "letra_felvetelek"
        self.src.mkdir()
        (self.src / "D9_2.mov").write_bytes(b"x" * 100)
        inv.add_source(self.p, str(self.src))

    def test_the_trial_number_is_not_taken_for_an_animal(self) -> None:
        it = next(i for i in inv.scan(self.p) if i["name"] == "D9_2.mov")
        self.assertEqual((it["animal"], it["trial"], it["test"]), ("D9", 2, "letra"))
        self.assertEqual(it["status"], "javasolt")  # still only a suggestion

    def test_template_needs_the_animal_marker(self) -> None:
        with self.assertRaises(ValueError):
            inv.set_template(self.p, str(self.src), "{trial}")
        inv.set_template(self.p, str(self.src), "{animal}_{trial}")
        self.assertEqual(inv.load_state(self.p)["templates"][str(self.src.resolve())], "{animal}_{trial}")


if __name__ == "__main__":
    unittest.main()
