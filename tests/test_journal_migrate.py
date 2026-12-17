"""Moving animal-table measure columns into the Journal: preview first, nothing written without a date, nothing overwritten."""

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

from fastapi.testclient import TestClient  # noqa: E402

from tests.appfixture import make_app_module  # noqa: E402


class TestJournalMigrate(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_mig_"))
        self.client = TestClient(make_app_module().app)
        self.client.post("/api/project/create", json={"folder": str(self.tmp / "p"), "name": "P", "code": "MIG",
                                                      "tests": ["letra"], "sessions": [{"name": "t0"}]})
        self.client.put("/api/journal/quantities", json={"quantities": [
            {"name": "Testsúly", "unit": "g"}, {"name": "Szint", "unit": "mmol/l"}]})
        csv = "Egyed_ID;Csoport;Szint_elso;Szint_masodik;Megjegyzes\nA1;K;5,5;6;x\nA2;K;7;;y\n"
        self.assertEqual(self.client.put("/api/project/animals", json={"csv_text": csv}).status_code, 200)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_preview_lists_only_measure_columns(self) -> None:
        cols = self.client.get("/api/journal/migrate-preview").json()["columns"]
        self.assertEqual([(c["column"], c["quantity"], c["filled"]) for c in cols], [("Szint_elso", "szint", 2), ("Szint_masodik", "szint", 1)])

    def test_preview_writes_nothing(self) -> None:
        self.client.get("/api/journal/migrate-preview")
        self.assertEqual(self.client.get("/api/journal").json()["dates"], [])

    def test_migrate_needs_a_valid_date(self) -> None:
        r = self.client.post("/api/journal/migrate", json={"items": [{"column": "Szint_elso", "quantity": "szint", "date": ""}]})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.client.get("/api/journal").json()["dates"], [])

    def test_migrate_copies_and_never_overwrites(self) -> None:
        self.client.put("/api/journal/day", json={"date": "2027-01-05", "values": {"A1": {"szint": "9"}}})
        r = self.client.post("/api/journal/migrate", json={"items": [
            {"column": "Szint_elso", "quantity": "szint", "date": "2027-01-05"},
            {"column": "Szint_masodik", "quantity": "szint", "date": "2027-02-01"}]}).json()
        self.assertEqual((r["written"], r["kept"]), (2, 1))  # A2 on 05.01 and A1 on 01.02; A1's own 9 stays
        day = self.client.get("/api/journal/day", params={"date": "2027-01-05"}).json()["values"]
        self.assertEqual(day["A1"]["szint"], 9.0)
        self.assertEqual(day["A2"]["szint"], 7.0)
        self.assertEqual(self.client.get("/api/journal/day", params={"date": "2027-02-01"}).json()["values"], {"A1": {"szint": 6.0}})
        # the animal table is untouched
        self.assertIn("Szint_elso", (self.tmp / "p" / "allatok.csv").read_text(encoding="utf-8"))

    def test_a_note_column_is_refused(self) -> None:
        r = self.client.post("/api/journal/migrate", json={"items": [{"column": "Megjegyzes", "quantity": "szint", "date": "2027-01-05"}]})
        self.assertEqual(r.status_code, 400)


class TestMigrateUi(unittest.TestCase):
    def test_card_asks_before_writing(self) -> None:
        js = (ROOT / "mousekinetics" / "static" / "js" / "journal.js").read_text(encoding="utf-8")
        html = (ROOT / "mousekinetics" / "static" / "pages" / "naplo.html").read_text(encoding="utf-8")
        self.assertIn('id="jrMigrate"', html)
        self.assertRegex(js, r"await confirmDialog\([^\n]*\n?[^\n]*\)\)\) return;\s*try \{\s*const r = await \(await api\(\"/api/journal/migrate\"")


if __name__ == "__main__":
    unittest.main()

    def test_dates_are_offered_from_the_project_sessions(self) -> None:
        js = (ROOT / "mousekinetics" / "static" / "js" / "journal.js").read_text(encoding="utf-8")
        self.assertIn("jrSessionDates()", js)
        self.assertIn("state.project.sessions", js)
        self.assertIn("dátum nélkül marad", js)  # a column without a date stays out and the page says so


class TestQuickEntryTexts(unittest.TestCase):
    def test_short_example_is_understood_and_texts_are_translated(self) -> None:
        import json
        from mousekinetics.core.animals import write_animals
        from mousekinetics.core.project import ANIMALS_FILE, create_project
        from mousekinetics.modules.journal import journal
        with tempfile.TemporaryDirectory() as tmp:
            p = create_project(Path(tmp) / "p", "P", "EX", ["letra"], [{"name": "t0"}])
            write_animals(p.folder / ANIMALS_FILE, ["Egyed_ID"], [{"Egyed_ID": "13"}])
            r = journal.parse_dictation(p, "13: 24,5 g")
        self.assertEqual((r["animal"], r["values"], r["problems"]), ("13", {"testsuly": 24.5}, []))
        static = ROOT / "mousekinetics" / "static"
        raw = (static / "i18n_en.js").read_text(encoding="utf-8")
        data = json.loads(raw[raw.index("{"):].rstrip().rstrip(";"))
        html = (static / "pages" / "naplo.html").read_text(encoding="utf-8")
        for text in ("Mezők ürítése", "13: 24,5 g", "Alkalom…"):
            self.assertIn(text, data["exact"])
        self.assertIn(["^Testsúly \\((.+)\\)$", "Body weight ($1)"], data["patterns"])  # label with a unit, e.g. in the measure list
        self.assertIn('placeholder="13: 24,5 g"', html)
        self.assertNotIn("Törlés</button>", html.split('id="btnJrQClear"')[1][:40])
