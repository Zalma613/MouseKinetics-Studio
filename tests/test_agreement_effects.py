import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mousekinetics.modules.review import agreement, review
from mousekinetics.modules.stats import explorer


class KappaTests(unittest.TestCase):
    def test_perfect_and_chance(self):
        self.assertEqual(agreement.cohen_kappa([("ok", "ok"), ("no", "no"), ("ok", "ok")])["kappa"], 1.0)
        self.assertAlmostEqual(agreement.cohen_kappa([("ok", "ok"), ("ok", "no"), ("no", "ok"), ("no", "no")])["kappa"], 0.0)

    def test_undefined_when_one_category_only(self):
        self.assertIsNone(agreement.cohen_kappa([("ok", "ok"), ("ok", "ok")])["kappa"])
        self.assertIsNone(agreement.cohen_kappa([])["kappa"])

    def test_reviewer_sets_keep_each_latest(self):
        dec = {"rounds": [{"reviewer": "Anna", "decisions": {"e1": "ok"}}, {"reviewer": "anna", "decisions": {"e1": "no"}}],
               "reviewer": "Bela", "decisions": {"e1": "ok"}}
        sets = agreement.reviewer_sets(dec)
        self.assertEqual(sets, {"anna": {"e1": "no"}, "Bela": {"e1": "ok"}})

    def test_labels(self):
        self.assertEqual(agreement.kappa_label(0.9), "almost perfect")
        self.assertEqual(agreement.kappa_label(0.5), "moderate")
        self.assertEqual(agreement.kappa_label(-0.1), "poor")


class RoundsTests(unittest.TestCase):
    def test_second_reviewer_keeps_first_round(self):
        events = {"kind": "letra", "runs": [], "events": [{"id": "e1", "t": 1.0, "code": "HIBA"}, {"id": "e2", "t": 2.0, "code": "HIBA"}]}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "Egyed_A1"
            folder.mkdir()
            with mock.patch.object(review, "load_events", return_value=events), \
                    mock.patch.object(review, "subject_folder", return_value=folder), \
                    mock.patch.object(review, "subject_detail", return_value={}), \
                    mock.patch.object(review, "write_session_summary"):
                review.save_decisions(None, "x", {"e1": "ok", "e2": "no"}, [], "Anna")
                review.save_decisions(None, "x", {"e1": "ok", "e2": "ok"}, [], "Bela")
                review.save_decisions(None, "x", {"e1": "ok", "e2": "ok"}, [], "Bela")
            dec = review.load_decisions(folder)
            self.assertEqual(len(dec["rounds"]), 1)
            sets = agreement.reviewer_sets(dec)
            self.assertEqual(sets["Anna"]["e2"], "no")
            self.assertEqual(sets["Bela"]["e2"], "ok")


class EffectTests(unittest.TestCase):
    def test_hedges_g_sign_and_size(self):
        g = explorer.hedges_g([1.0, 2.0, 3.0, 4.0], [3.0, 4.0, 5.0, 6.0])
        self.assertGreater(g["g"], 1.0)
        self.assertLess(g["lo"], g["g"])
        self.assertGreater(g["hi"], g["g"])
        self.assertIsNone(explorer.hedges_g([1.0], [2.0, 3.0]))
        self.assertIsNone(explorer.hedges_g([1.0, 1.0], [1.0, 1.0]))

    def test_dz_and_eta(self):
        self.assertAlmostEqual(explorer.cohen_dz([1.0, 2.0, 3.0])["dz"], 2.0)
        self.assertIsNone(explorer.cohen_dz([1.0, 1.0]))
        self.assertAlmostEqual(explorer.eta_squared([[1.0, 1.0], [3.0, 3.0]]), 1.0)


if __name__ == "__main__":
    unittest.main()
