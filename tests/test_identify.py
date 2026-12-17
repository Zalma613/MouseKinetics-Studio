"""Identifying a video never silently invents an animal, test or session; a name match is only a suggestion."""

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

from mousekinetics.core.project import create_project  # noqa: E402
from mousekinetics.modules.analysis import identify  # noqa: E402


class TestSuggest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_id_"))
        self.p = create_project(self.tmp / "p", "T", code="EXP1", tests=["letra", "hotpad"],
                                sessions=[{"name": "t0", "date": "2026-01-01"}, {"name": "t1", "date": "2026-02-01"}])

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_unmatched_name_gives_nothing(self) -> None:
        s = identify.suggest(self.p, "abc123.mov", ["A1", "A2"])
        self.assertEqual({k: v for k, v in s.items() if k not in ("ambiguous", "from")}, {})

    def test_only_matching_fields_are_filled(self) -> None:
        s = identify.suggest(self.p, "A2_letra.mov", ["A1", "A2"])
        self.assertEqual((s["animal"], s["test"], "session" in s), ("A2", "letra", False))

    def test_id_followed_by_a_number_is_animal_and_trial(self) -> None:
        s = identify.suggest(self.p, "D9_1.mov", ["D9", "1"])
        self.assertEqual((s["animal"], s["trial"]), ("D9", 1))
        s = identify.suggest(self.p, "12_2.mov", ["2", "12"])
        self.assertEqual((s["animal"], s["trial"]), ("12", 2))
        self.assertEqual(s["ambiguous"], {})

    def test_token_that_fits_two_animals_without_a_pattern_is_ambiguous(self) -> None:
        s = identify.suggest(self.p, "D9_x_1.mov", ["D9", "1"])
        self.assertNotIn("animal", s)
        self.assertEqual(sorted(s["ambiguous"]["animal"]), ["1", "D9"])

    def test_folder_pattern_decides_the_animal_and_the_trial(self) -> None:
        s = identify.suggest(self.p, "5_3.mov", ["3", "5"], template="{animal}_{trial}")
        self.assertEqual((s["animal"], s["trial"], s["from"]["animal"]), ("5", 3, "sablon"))
        s = identify.suggest(self.p, "clip_7.mov", ["7"], template="{animal}_{trial}")  # does not fit the pattern
        self.assertEqual(s["animal"], "7")  # the loose search still finds the ID, as a plain suggestion
        self.assertEqual(s["from"]["animal"], "fájlnév")

    def test_test_comes_from_the_folder_name(self) -> None:
        s = identify.suggest(self.p, "D11.mov", ["D11"], folder="2026 letra batch")
        self.assertEqual((s["animal"], s["test"], s["from"]["test"]), ("D11", "letra", "mappanév"))

    def test_session_comes_from_the_nearest_date(self) -> None:
        import datetime as dt  # noqa: PLC0415

        s = identify.suggest(self.p, "A1.mov", ["A1"], file_date=dt.date(2026, 1, 2))
        self.assertEqual((s["session"], s["from"]["session"]), ("t0", "dátum"))
        self.assertNotIn("session", identify.suggest(self.p, "A1.mov", ["A1"], file_date=dt.date(2026, 6, 1)))
        self.assertNotIn("session", identify.suggest(self.p, "unknown.mov", ["A1"], file_date=dt.date(2026, 1, 2)))

    def test_short_id_does_not_win_over_longer(self) -> None:
        self.assertEqual(identify.suggest(self.p, "B14_x.mov", ["B1", "B14"])["animal"], "B14")


class TestImport(unittest.TestCase):
    def setUp(self) -> None:
        from mousekinetics.modules.analysis import clipcheck as _cc  # noqa: PLC0415

        self._cc_old, _cc.LENIENT_UNREADABLE = _cc.LENIENT_UNREADABLE, True  # placeholder bytes stand in for videos
        self.addCleanup(setattr, _cc, "LENIENT_UNREADABLE", self._cc_old)
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415


        app_mod = make_app_module()

        self.app_mod = app_mod
        self.client = TestClient(app_mod.app)
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_idi_"))
        r = self.client.post("/api/project/create", json={"folder": str(self.tmp / "p"), "name": "T", "code": "EXP1",
                                                           "tests": ["letra", "hotpad"],
                                                           "sessions": [{"name": "t0", "date": "2026-01-01"}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.client.put("/api/project/animals", json={"csv_text": "Egyed_ID;Bevon\nA1;igen\nA2;igen\n"})

    def tearDown(self) -> None:
        self.app_mod._STATE["project"] = None
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _up(self, name: str, **q: str):
        qs = "&".join(f"{k}={v}" for k, v in {"filename": name, **q}.items())
        return self.client.post(f"/api/analysis/import-video?{qs}", content=b"fake-video")

    def _item(self, r, name: str) -> dict:
        return next(i for i in r.json()["items"] if i["name"] == name)

    def test_unrecognised_file_stays_unknown(self) -> None:
        r = self._up("abc123.mov")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["matched_by"], r.json().get("animal", "")), ("ismeretlen", ""))
        it = self._item(r, "abc123.mov")
        self.assertEqual((it["status"], it["animal"]), ("ismeretlen", ""))
        self.assertEqual(self.client.post("/api/analysis/run", json={"paths": [it["path"]]}).status_code, 400)

    def test_name_match_is_a_suggestion_until_confirmed(self) -> None:
        r = self._up("A2_letra_t0_clip.mov")
        self.assertEqual(r.json()["matched_by"], "javasolt")
        it = self._item(r, "A2_letra_t0_clip.mov")
        self.assertEqual((it["status"], it["animal"], it["test"], it["session"]), ("javasolt", "A2", "letra", "t0"))
        run = self.client.post("/api/analysis/run", json={"paths": [it["path"]]})
        self.assertEqual(run.status_code, 400)  # not before it is confirmed
        c = self.client.post("/api/analysis/confirm", json={"paths": [it["path"]]}).json()
        self.assertEqual((c["confirmed"], c["skipped"]), (1, 0))
        it = next(i for i in c["items"] if i["name"] == "A2_letra_t0_clip.mov")
        self.assertEqual((it["status"], it["animal"]), ("új", "A2"))
        self.assertIn("megerősítve", it["how"])

    def test_missing_fields_are_not_filled_with_defaults(self) -> None:
        r = self._up("A1_clip.mov")  # the animal matches, the test and the session do not
        it = self._item(r, "A1_clip.mov")
        self.assertEqual(it["status"], "javasolt")
        self.assertEqual((it["test"], it["session"]), ("", ""))
        c = self.client.post("/api/analysis/confirm", json={"paths": [it["path"]]}).json()
        self.assertEqual((c["confirmed"], c["skipped"]), (0, 1))  # the user must say which test and session
        c = self.client.post("/api/analysis/confirm", json={"paths": [it["path"]], "test": "letra", "session": "t0"}).json()
        self.assertEqual(c["confirmed"], 1)

    def test_explicit_choice_is_labelled_per_field(self) -> None:
        r = self._up("clip.mov", animal="A1", test="hotpad", session="t0")
        it = self._item(r, "clip.mov")
        self.assertEqual((it["status"], it["animal"], it["test"], it["session"]), ("új", "A1", "hotpad", "t0"))
        self.assertEqual(it["how_fields"], {"animal": "megadva", "test": "megadva", "session": "megadva"})


if __name__ == "__main__":
    unittest.main()
