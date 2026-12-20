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


class ValidationGuideTexts(unittest.TestCase):
    """Every step title and state text of the guided validation scoring, and the texts of its page, have an English version."""

    @staticmethod
    def _translator():
        raw = (STATIC / "i18n_en.js").read_text(encoding="utf-8")
        data = json.loads(raw[raw.index("{"):].rstrip().rstrip(";"))

        def translate(text):  # the same order as i18n.js: whole text, patterns, then phrases
            core = text.strip()
            if core in data["exact"]:
                return data["exact"][core]
            out = core
            for pat, rep in data["patterns"]:
                out = re.sub(pat, re.sub(r"\$(\d)", r"\\\1", rep), out)
            for hu, en in data["subs"]:
                if hu in out:
                    out = out.replace(hu, en)
            return data["exact"].get(out.strip(), out)

        return translate

    def test_guide_states_are_translated(self):
        from unittest import mock

        from mousekinetics.modules.review import validation_guide, validation_sample
        from tests.test_validation_guide import FakeProject, _sample, _score

        translate = self._translator()
        hu = re.compile(r"[áéíóöőúüűÁÉÍÓÖŐÚÜŰ]|\b(?:kész|videó|pontoz\w*|felvétel\w*|eltér\w*)\b")
        texts: set[str] = set()

        def collect(g):
            for st in g["steps"]:
                texts.update(t for t in (st["title"], st["text"], st.get("detail", "")) if t)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = FakeProject(root)
            collect(validation_guide.guide(p, "Anna"))  # nothing drawn
            items = _sample(root, ("A1", "A2", "A3"))
            collect(validation_guide.guide(p, ""))
            collect(validation_guide.guide(p, "Anna"))
            _score(root, items[0]["folder"], "Anna", [{"t": 1.0, "code": "FOREPAW"}])
            collect(validation_guide.guide(p, "Anna"))
            for it in items:
                _score(root, it["folder"], "Anna", [{"t": 1.0, "code": "FOREPAW"}] if it is items[0] else [])
            collect(validation_guide.guide(p, "Anna"))  # her part done, second scorer missing
            _score(root, items[0]["folder"], "Bela", [])
            collect(validation_guide.guide(p, "Cili"))  # a third person gets the recordings with one scorer
            for it in items[1:]:
                _score(root, it["folder"], "Bela", [])
            collect(validation_guide.guide(p, "Cili"))  # disagreement to decide
            collect(validation_guide.guide(p, "Anna"))
            with mock.patch.object(validation_sample, "disagreements", return_value=[]):
                collect(validation_guide.guide(p, "Cili"))  # all done
        self.assertGreater(len(texts), 15)
        untranslated = sorted(t for t in texts if translate(t) == t or hu.search(translate(t)))
        self.assertEqual(untranslated, [])

    def test_page_texts_of_the_guide_are_translated(self):
        translate = self._translator()
        hu = re.compile(r"[áéíóöőúüűÁÉÍÓÖŐÚÜŰ]")
        texts = [
            "Minta kisorsolása (10%)", "Profil kiválasztása", "Profil váltása", "Kezdés", "Következő videó: A1 · S0",
            "Kész, következő videó: A1 · S0 · forrólap", "1. lépés: sorsold ki a pontozandó felvételeket.",
            "Ki fog pontozni? Válaszd ki a profilodat, a pontozás a nevedhez kötődik.",
            "Anna, még 2 videó vár rád (1/3 kész).",
            "A te részed kész. Most egy MÁSIK embernek kell ugyanezt megcsinálnia a saját profiljával (eddig: Anna, Bela).",
            "A te részed kész. Most egy MÁSIK embernek kell ugyanezt megcsinálnia a saját profiljával (eddig: senki).",
            "3 felvételen eltér a két pontozó. Az eltéréseket egy harmadik embernek kell eldöntenie (nem annak, aki pontozott).",
            "Döntnöki lépés: 2 felvételen eltér a két pontozó jelölése.", "Eltérések eldöntése: A1 · S0",
            "Kész: a pontozás lezárult, a riport lent látható.", "Előbb állítsd be az AI API-kulcsot a Beállításokban.",
            "AI pontoz: 1/3 (A1 · S0), ez videónként percekig tarthat…", "Megszakítva, semmi sem lett elküldve.",
            "Az AI-pontozáshoz a videó képkockái egy külső szolgáltatóhoz kerülnek (fájlnév és azonosító nélkül). "
            "Erősítsd meg, hogy ezt engedélyezed.\n\nFolytassam?",
            "Kész: az AI 3 videót végignézett.", "Kész: 2 videót végignézett, 1 túl hosszú volt, ezeket a riport kihagyja.",
            "AI végignézi a hátralévő videókat", "AI hiba: x",
            "AI-pontozó (openai/m, 3 felvétel; mintavétel: 4 kép/s, a motor futásaiban 12 kép/s, a létra sávjára vágva) "
            "az emberi referenciához képest: recall 50%, precision 60%, F1 55%",
            "AI-pontozó: 2 felvételt kihagytunk, mert a hosszuk miatt nem nézte végig.",
            "Vak pontozás", ": a program jelöléseit nem látod. 1) Játszd le a videót. 2) Minden hibánál állj meg, és nyomj S-t "
            "(vagy a Hozzáadás gombot): a jelölés az aktuális időpontra kerül. 3) A végén pipáld ki a „Végignéztem” jelölőt, "
            "akkor is, ha nem volt hiba.",
            "A felvétel nincs a validációs mintában.", "A videó nem található", "A videó nem nyitható meg.",
            "Az AI-pontozó a létra lenyúlásaira készült, a forrólapra nem.", "Nincs beállítva AI API-kulcs ehhez a szolgáltatóhoz.",
            "Ismeretlen AI szolgáltató: x",
        ]
        untranslated = [t for t in texts if translate(t) == t or hu.search(translate(t))]
        self.assertEqual(untranslated, [])
