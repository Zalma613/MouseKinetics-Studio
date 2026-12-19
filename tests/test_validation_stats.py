import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mousekinetics.modules.review import validation, validation_sample as vsample, validation_stats as vs


def ev(t, code="PAW"):
    return {"t": t, "code": code}


class MatchingTests(unittest.TestCase):
    def test_optimal_matching_beats_greedy_order(self):
        # greedy would pair (1.0, 1.1) first and leave 1.2 without a partner; the optimal matching pairs both
        a = [ev(1.0), ev(1.2)]
        b = [ev(1.1), ev(0.85)]
        self.assertEqual(vs.match(a, b, 0.2), [(0, 1), (1, 0)])

    def test_categories_per_limb(self):
        events = [ev(1.0, "FOREPAW"), ev(2.0, "HINDPAW"), ev(3.0, "HINDPAW")]
        marks = [ev(1.05, "FOREPAW"), ev(2.0, "HINDPAW"), ev(7.0, "FOREPAW")]
        c = vs.counts(events, marks, 0.3)
        self.assertEqual((c["tp"], c["fp"], c["fn"]), (2, 1, 1))
        cats = {r["category"]: r for r in vs.by_category([c])}
        self.assertEqual((cats["HINDPAW"]["tp"], cats["HINDPAW"]["fp"], cats["HINDPAW"]["fn"]), (1, 1, 0))
        self.assertEqual((cats["FOREPAW"]["tp"], cats["FOREPAW"]["fn"]), (1, 1))
        self.assertAlmostEqual(cats["HINDPAW"]["precision"], 0.5)
        self.assertEqual(cats["HINDPAW"]["recall"], 1.0)

    def test_generic_mark_counts_for_the_detectors_limb(self):
        c = vs.counts([ev(1.0, "HINDPAW")], [ev(1.1, "KÉZI")], 0.3)
        self.assertEqual(c["categories"], {"HINDPAW": {"tp": 1, "fp": 0, "fn": 0}})


class AgreementTests(unittest.TestCase):
    def test_kappa_perfect_and_chance(self):
        same = [("FOREPAW", "FOREPAW"), ("HINDPAW", "HINDPAW"), ("FOREPAW", "FOREPAW"), ("HINDPAW", "HINDPAW")]
        self.assertEqual(vs.cohen_kappa(same)["kappa"], 1.0)
        mixed = [("FOREPAW", "HINDPAW"), ("HINDPAW", "FOREPAW"), ("FOREPAW", "FOREPAW"), ("HINDPAW", "HINDPAW")]
        self.assertEqual(vs.cohen_kappa(mixed)["kappa"], 0.0)
        self.assertIsNone(vs.cohen_kappa([("PAW", "PAW")] * 3)["kappa"])  # type never varies: undefined
        self.assertEqual(vs.cohen_kappa([])["n"], 0)

    def test_icc21_known_values(self):
        self.assertEqual(vs.icc21([1, 2, 3, 4, 5], [1, 2, 3, 4, 5])["icc"], 1.0)
        # a constant offset lowers absolute agreement although the consistency is perfect
        off = vs.icc21([1, 2, 3, 4, 5], [2, 3, 4, 5, 6])["icc"]
        self.assertLess(off, 1.0)
        self.assertGreater(off, 0.7)
        self.assertIsNone(vs.icc21([1, 2], [1, 2])["icc"])

    def test_bland_altman(self):
        r = vs.bland_altman([2.0, 3.0, 4.0, 5.0], [1.5, 2.5, 3.6, 4.4])
        self.assertAlmostEqual(r["bias"], (0.5 + 0.5 + 0.4 + 0.6) / 4, places=3)
        self.assertLess(r["loa_low"], r["bias"])
        self.assertGreater(r["loa_high"], r["bias"])
        self.assertEqual(vs.bland_altman([], [])["bias"], None)

    def test_consensus_marks_and_dice(self):
        a = [ev(1.0, "FOREPAW"), ev(2.0, "PAW"), ev(5.0, "HINDPAW")]
        b = [ev(1.1, "HINDPAW"), ev(2.1, "HINDPAW"), ev(9.0, "PAW")]
        c = vs.consensus(a, b, 0.3)
        self.assertEqual(len(c["marks"]), 2)
        self.assertEqual(c["marks"][0]["code"], "PAW")  # the limbs contradict each other
        self.assertEqual(c["marks"][1]["code"], "HINDPAW")  # a generic mark takes the other's limb
        self.assertEqual((c["only_a"], c["only_b"]), (1, 1))
        self.assertAlmostEqual(vs.dice(2, 1, 1), 0.6667, places=3)


class ReferenceBoundsTests(unittest.TestCase):
    """Two scorers who disagree: the detector's figures against intersection, union, each scorer and the adjudicated marks."""

    def _scored(self, tmp):
        helper = TwoScorerTests()
        p, folder = helper._setup(tmp)
        full = {"folder": str(folder), "events": [], "added": [], "runs": [], "summary": {}}
        with mock.patch.object(vsample, "subject_detail", return_value=dict(full)):
            vsample.save_score(p, str(folder), [ev(1.0), ev(3.0), ev(5.0)], True, "Anna")
            vsample.save_score(p, str(folder), [ev(1.0), ev(3.0), ev(7.0)], True, "Bela")
        return p, folder

    def _rows(self, p):
        events = {"events": [{"id": str(i), "t": t, "code": "PAW"} for i, t in enumerate((1.0, 3.0, 5.0, 9.0))]}
        with mock.patch.object(vsample, "load_events", return_value=events):
            return vsample.scored_rows(p)[0]

    def test_intersection_and_union_bound_sensitivity_and_precision(self):
        with tempfile.TemporaryDirectory() as tmp:
            p, _ = self._scored(tmp)
            ref = validation._references(self._rows(p))
            self.assertEqual((ref["intersection"]["sensitivity"], ref["intersection"]["precision"]), (1.0, 0.5))
            self.assertEqual((ref["union"]["sensitivity"], ref["union"]["precision"]), (0.75, 0.75))
            self.assertEqual(ref["bounds"], {"sensitivity": [0.75, 1.0], "precision": [0.5, 0.75]})
            self.assertIsNone(ref["adjudicated"])
            self.assertEqual(ref["needs_adjudication"], 1)

    def test_each_scorer_is_evaluated_separately(self):
        with tempfile.TemporaryDirectory() as tmp:
            p, _ = self._scored(tmp)
            by = {r["scorer"]: r for r in validation._by_scorer(self._rows(p))}
            self.assertEqual((by["Anna"]["sensitivity"], by["Anna"]["precision"]), (1.0, 0.75))
            self.assertEqual((by["Bela"]["sensitivity"], round(by["Bela"]["precision"], 2)), (0.6667, 0.5))

    def test_adjudicator_decides_blind_and_gives_the_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            p, folder = self._scored(tmp)
            dis = vsample.disagreements(folder)
            self.assertEqual([m["t"] for m in dis], [5.0, 7.0])
            self.assertTrue(all("side" not in m and "scorer" not in m for m in dis))  # the adjudicator never learns whose mark it is
            with self.assertRaises(ValueError):
                vsample.save_adjudication(p, str(folder), {}, True, "Anna")  # a scorer cannot adjudicate their own recording
            vsample.save_adjudication(p, str(folder), {dis[0]["key"]: True, dis[1]["key"]: False}, True, "Cili")
            ref, info = vsample.reference_marks(folder)
            self.assertEqual([m["t"] for m in ref], [1.0, 3.0, 5.0])
            self.assertTrue(info["adjudicated"])
            rep = validation._references(self._rows(p))
            self.assertEqual((rep["adjudicated"]["sensitivity"], rep["adjudicated"]["precision"]), (1.0, 0.75))
            self.assertEqual(rep["needs_adjudication"], 0)
            # a scorer saving again must not wipe the adjudication
            with mock.patch.object(vsample, "subject_detail", return_value={"folder": str(folder), "events": [], "added": [], "runs": [], "summary": {}}):
                vsample.save_score(p, str(folder), [ev(1.0), ev(3.0), ev(5.0)], True, "Anna")
            self.assertTrue(vsample.load_adjudication(folder)["complete"])

    def test_incomplete_adjudication_does_not_change_the_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            p, folder = self._scored(tmp)
            dis = vsample.disagreements(folder)
            vsample.save_adjudication(p, str(folder), {dis[0]["key"]: True}, True, "Cili")  # one of two decided: not complete
            self.assertFalse(vsample.load_adjudication(folder)["complete"])
            self.assertEqual([m["t"] for m in vsample.reference_marks(folder)[0]], [1.0, 3.0])


class TwoScorerTests(unittest.TestCase):
    def _setup(self, tmp):
        class P:
            folder = Path(tmp)

            def animals(self):
                return [], [{"Egyed_ID": "A1", "Csoport": "Ctrl", "Bevon": "igen"}]
        folder = Path(tmp) / "r" / "S0" / "Egyed_A1"
        folder.mkdir(parents=True)
        sample = {"seed": 1, "share": 0.1, "items": [{"folder": str(folder), "animal": "A1", "session": "S0", "group": "Ctrl"}]}
        (Path(tmp) / "statisztika").mkdir()
        (Path(tmp) / "statisztika" / "validacio_minta.json").write_text(json.dumps(sample), encoding="utf-8")
        return P(), folder

    def test_scorers_see_only_their_own_marks_and_need_a_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            p, folder = self._setup(tmp)
            full = {"folder": str(folder), "events": [], "added": [], "runs": [], "summary": {}, "hotpad_summary": {"x": 1}}
            with mock.patch.object(vsample, "subject_detail", return_value=dict(full)):
                vsample.save_score(p, str(folder), [{"t": 1.0, "code": "FOREPAW"}], True, "Anna")
                vsample.save_score(p, str(folder), [{"t": 1.1, "code": "FOREPAW"}, {"t": 4.0, "code": "SLIP"}], True, "Bela")
                self.assertEqual(len(vsample.detail(p, str(folder), "Anna")["added"]), 1)
                self.assertEqual(len(vsample.detail(p, str(folder), "Bela")["added"]), 2)
                self.assertEqual(vsample.detail(p, str(folder), "Cili")["added"], [])
                self.assertIsNone(vsample.detail(p, str(folder), "Anna")["hotpad_summary"])
                with self.assertRaises(ValueError):
                    vsample.save_score(p, str(folder), [], True, "  ")
            ref, info = vsample.reference_marks(folder)
            self.assertEqual(len(ref), 1)  # only the fault both marked
            self.assertFalse(info["single"])

    def test_old_single_scorer_file_still_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / vsample.SCORE_FILE).write_text(json.dumps({"marks": [{"t": 1, "code": "PAW"}], "complete": True, "reviewer": "T"}))
            self.assertEqual(list(vsample.completed(folder)), ["T"])
            self.assertEqual(vsample.load_score(folder)["marks"][0]["t"], 1)

    def test_report_has_agreement_categories_and_hotpad(self):
        with tempfile.TemporaryDirectory() as tmp:
            p, folder = self._setup(tmp)
            hp = Path(tmp) / "r" / "S0" / "Egyed_B1_hotpad"
            hp.mkdir()
            smp = json.loads((Path(tmp) / "statisztika" / "validacio_minta.json").read_text())
            smp["items"].append({"folder": str(hp), "animal": "B1", "session": "S0", "group": "Ctrl", "kind": "hotpad"})
            (Path(tmp) / "statisztika" / "validacio_minta.json").write_text(json.dumps(smp))
            full = {"folder": str(folder), "events": [], "added": [], "runs": [], "summary": {}}
            with mock.patch.object(vsample, "subject_detail", return_value=dict(full)):
                vsample.save_score(p, str(folder), [{"t": 1.0, "code": "FOREPAW"}], True, "Anna")
                vsample.save_score(p, str(folder), [{"t": 1.1, "code": "FOREPAW"}], True, "Bela")
                vsample.save_score(p, str(hp), [], True, "Anna", latency_s=6.0)
                vsample.save_score(p, str(hp), [], True, "Bela", latency_s=6.4)
            events = {"events": [{"id": "e", "t": 1.05, "code": "FOREPAW"}, {"id": "f", "t": 8.0, "code": "SLIP"}]}

            def fake_events(f):
                return events if Path(f) == folder else {"events": [], "hotpad_summary": {"animal_time_s": 5.2}}

            subs = [{"folder": str(folder), "animal": "A1", "test": "letra", "session": "S0", "kind": "letra", "found": 2,
                     "open": 2, "added": 0}]
            with mock.patch.object(validation, "subjects", return_value=subs), \
                    mock.patch.object(validation, "load_events", side_effect=fake_events), \
                    mock.patch.object(vsample, "load_events", side_effect=fake_events), \
                    mock.patch.object(validation, "load_decisions", return_value={"decisions": {}, "added": []}):
                rep = validation.compute(p)
            s = rep["sample"]
            self.assertEqual(s["overall"]["all"]["tp"], 1)
            self.assertEqual(s["overall"]["all"]["fp"], 1)
            self.assertEqual(s["reference"]["two_scorers"], 1)
            self.assertEqual(s["scorers"]["matched"], 1)
            self.assertEqual(s["scorers"]["f1"], 1.0)
            self.assertEqual({c["category"] for c in s["by_category"]}, {"FOREPAW", "SLIP"})
            ba = s["hotpad"]["bland_altman"]
            self.assertEqual(ba["n"], 1)
            self.assertAlmostEqual(ba["bias"], 5.2 - 6.2, places=2)
            self.assertTrue(s["engine"] is not None)


if __name__ == "__main__":
    unittest.main()


class ThresholdsInUseTests(unittest.TestCase):
    def test_report_lists_the_limits_and_that_they_are_untuned(self):
        from mousekinetics.modules.review import validation

        t = validation.thresholds_in_use()
        for k in ("MIN_ADVANCE_MM", "DEEP_SLIP_MM", "BODY_DROP_MM", "SAME_LIMB_MERGE_S", "SAME_DIP_DX_REF_PX"):
            self.assertIn(k, t)
        self.assertFalse(t["tuned_on_validation_sample"])
