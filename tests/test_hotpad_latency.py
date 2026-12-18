"""Hot plate latency is the animal's first nociceptive reaction; the review suggests it and flags missing ones."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "mousekinetics" / "engine"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import hotpad_engine as hpe  # noqa: E402

from mousekinetics.modules.analysis import hotpad_beep, jobs  # noqa: E402
from mousekinetics.modules.review import review  # noqa: E402

SUM = """\ufeffEgyed_ID;Video_Fajl;Kezdes_t0_mp;Veg_t_end_mp;Elso_Nociceptiv_Rel_mp;Allat_Ideje_mp;Allat_Ideje_Forras;Latencia_Mod;Kivetel_Latencia_mp
B1;B1.mp4;1.00;15.00;10.90;10.90;Első nociceptív reakció (Lábnyalogatás);first_nociceptive;14.00
"""
SUM_NONE = """\ufeffEgyed_ID;Video_Fajl;Kezdes_t0_mp;Veg_t_end_mp;Allat_Ideje_mp;Allat_Ideje_Forras;Latencia_Mod;Kivetel_Latencia_mp
B2;B2.mp4;1.00;15.00;14.00;Kivétel (reakció nem detektálva);first_nociceptive;14.00
"""
EV = """\ufeffEgyed_ID;Video_Fajl;Esemeny_Sorszam;Tipus;Tipus_Kod;Kezdet_Video_mp;Veg_Video_mp;Megbizhatosag
B1;B1.mp4;1;Ágaskodás;REARING;3.00;3.80;0.8
B1;B1.mp4;2;Lábnyalogatás;PAW_LICKING;11.90;12.50;0.9
B1;B1.mp4;3;Ugrás;JUMP_FLINCH;13.00;13.30;0.9
"""


class TestHotpadLatency(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_lat_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _folder(self, name: str, summ: str, ev: str) -> Path:
        f = self.tmp / f"Egyed_{name}_hotpad"
        f.mkdir()
        (f / f"egyed_{name}_hotpad_osszesito.csv").write_text(summ, encoding="utf-8")
        (f / f"egyed_{name}_hotpad_esemenyek.csv").write_text(ev, encoding="utf-8")
        return f

    def test_engine_default_is_first_nociceptive(self) -> None:
        self.assertEqual(hpe.DEFAULT_LATENCY_MODE, "first_nociceptive")
        self.assertEqual(jobs.HOTPAD_LATENCY_MODE, hpe.LATENCY_MODE_FIRST_NOCI)

    def test_bundled_batch_script_gets_the_latency_mode(self) -> None:
        script = ROOT / "mousekinetics" / "engine" / "scripts" / "analyze_hotpad_batch.py"
        self.assertTrue(jobs._accepts_latency_mode(script))
        old = self.tmp / "old.py"
        old.write_text("import argparse\n", encoding="utf-8")
        self.assertFalse(jobs._accepts_latency_mode(old))

    def test_review_suggests_the_first_nociceptive_event_not_rearing(self) -> None:
        d = review.load_events(self._folder("B1", SUM, EV))
        rec = [e["code"] for e in d["events"] if e.get("recommended")]
        self.assertEqual(rec, ["PAW_LICKING"])
        hs = d["hotpad_summary"]
        self.assertEqual(hs["latency_mode"], "first_nociceptive")
        self.assertAlmostEqual(hs["removal_s"], 14.0)
        self.assertAlmostEqual(hs["first_nociceptive_s"], 10.9)
        self.assertFalse(hs["needs_decision"])

    def test_review_flags_a_trial_without_a_detected_reaction(self) -> None:
        ev = EV.replace("PAW_LICKING", "REARING").replace("JUMP_FLINCH", "REARING")
        d = review.load_events(self._folder("B2", SUM_NONE, ev))
        self.assertTrue(d["hotpad_summary"]["needs_decision"])
        self.assertFalse(any(e.get("recommended") for e in d["events"]))

    def test_summary_table_has_the_latency_mode_column(self) -> None:
        self.assertIn("Latencia_Mod", hotpad_beep.SUMMARY_HEADERS)
        self.assertEqual(hotpad_beep.SUMMARY_HEADERS.index("Latencia_Mod"),
                         hotpad_beep.SUMMARY_HEADERS.index("Allat_Ideje_Forras") + 1)


if __name__ == "__main__":
    unittest.main()
