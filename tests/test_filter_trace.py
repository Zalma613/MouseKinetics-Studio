"""Candidates the engine's quality filter excluded: visible in the review, never counted unless restored."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from mousekinetics.modules.review import kinematics, review
from mousekinetics.modules.stats import run_stats

CSV = (
    "Futas;Esemeny;Video_Ido_mp;Tipus_Kod;Letrafok_ID;Pozicio_mm;Video_Fajl;Tipus;Megbizhatosag;Szures_Muvelet;Szures_Ok\n"
    "1;START;1.0;;;;v.mp4;;;;\n"
    "1;HIBA;2.0;FOREPAW;3;100;v.mp4;Mellső láb;0.9;;\n"
    "1;KIZART;3.0;HINDPAW;4;120;v.mp4;Hátsó láb;0.4;kizarva;túl sekély\n"
    "1;CEL;8.0;;;;v.mp4;;;;\n"
)


def _folder(tmp: str, decisions: dict[str, str]) -> Path:
    f = Path(tmp) / "Egyed_A1_eredmenyek"
    f.mkdir()
    (f / "x_letra_hibak.csv").write_text(CSV, encoding="utf-8")
    (f / review.REVIEW_FILE).write_text(json.dumps({"decisions": decisions}), encoding="utf-8")
    return f


class FilterTraceTests(unittest.TestCase):
    def test_excluded_candidates_are_listed_separately(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ev = review.load_events(_folder(tmp, {}))
        self.assertEqual([e["code"] for e in ev["events"]], ["FOREPAW"])
        self.assertEqual([e["code"] for e in ev["filtered"]], ["HINDPAW"])
        self.assertEqual(ev["filtered"][0]["reason"], "túl sekély")

    def test_not_counted_unless_restored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            f = _folder(tmp, {})
            adj, _, _ = run_stats.review_adjust(f)
            self.assertEqual(adj, {})
            self.assertEqual(kinematics.kept_faults(f, review.load_events(f)), [(2.0, "FOREPAW")])
        with tempfile.TemporaryDirectory() as tmp:
            fid = review.load_events(_folder(tmp, {}))["filtered"][0]["id"]
        with tempfile.TemporaryDirectory() as tmp:
            f = _folder(tmp, {fid: "ok"})
            adj, _, _ = run_stats.review_adjust(f)
            self.assertEqual(adj[1]["Hatso_Labhiba_Db"], 1)
            self.assertEqual(adj[1]["Melynyulasok_Szama"], 1)
            self.assertIn((3.0, "HINDPAW"), kinematics.kept_faults(f, review.load_events(f)))


if __name__ == "__main__":
    unittest.main()
