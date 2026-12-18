"""English UI texts and English dictation in the Journal."""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

from mousekinetics.core.project import create_project
from mousekinetics.modules.journal import journal

STATIC = Path(__file__).resolve().parents[1] / "mousekinetics" / "static"


class EnglishTexts(unittest.TestCase):
    def test_regex_entries_live_in_patterns(self):
        raw = (STATIC / "i18n_en.js").read_text(encoding="utf-8")
        data = json.loads(raw[raw.index("{"):].rstrip().rstrip(";"))
        rx = re.compile(r"\\d|\(\.\+\)|\(\[\^")
        self.assertEqual([k for k, _ in data["subs"] if rx.search(k)], [])
        self.assertEqual([k for k in data["exact"] if rx.search(k)], [])
        for pat, _ in data["patterns"]:
            re.compile(pat)

    def test_dictation_in_english(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = create_project(Path(tmp) / "p", "P", "EX", ["letra"], [{"name": "t0"}])
            r = journal.parse_dictation(p, "animal 13, 20 weight")
        self.assertEqual(r["values"].get("testsuly"), 20.0, r)


if __name__ == "__main__":
    unittest.main()


class ValidationCheckTexts(unittest.TestCase):
    """Every text of the Statistics quality check on ladder-detector validation has an English version."""

    def test_validation_check_texts_are_translated(self):
        raw = (STATIC / "i18n_en.js").read_text(encoding="utf-8")
        data = json.loads(raw[raw.index("{"):].rstrip().rstrip(";"))

        def translated(text):
            return text in data["exact"] or any(re.search(pat, text) for pat, _ in data["patterns"])

        samples = [
            "Létra-detektor validálása", "Nincs létra-eredmény.",
            "Nincs kézzel pontozott felvétel: az automatikus hibaszám még nincs validálva. "
            "Pontozz alkalmanként a felvételek legalább 10%-át (az Átnézés vak módjában).",
            "T0: csak 4% van kézzel pontozva (cél: 10%)", "T1: a detektor az események 62%-át találta meg",
            "A pontosság alkalmanként nagyon eltér, az alkalmak hibaszámai nem hasonlíthatók össze",
            "2 figyelmeztetés a validációs riportban.", "12 kézzel pontozott felvétel, alkalmanként elegendő egyezés.",
        ]
        self.assertEqual([s for s in samples if not translated(s)], [])
