import unittest
from pathlib import Path
from unittest import mock

from mousekinetics.modules.review import validation
from mousekinetics.modules.stats import quality_check


def _key(folder):
    return Path(str(folder)).as_posix()  # same key on Windows and POSIX


class FakeProject:
    def animals(self):
        return [], [{"Egyed_ID": "A1", "Csoport": "Ctrl", "Bevon": "igen"},
                    {"Egyed_ID": "A2", "Csoport": "Treat", "Bevon": "igen"}]


def _subject(animal, session, found, open_=0, added=0):
    return {"folder": f"/x/{session}/Egyed_{animal}", "animal": animal, "test": "letra", "session": session,
            "kind": "letra", "found": found, "open": open_, "added": added}


class ValidationReportTests(unittest.TestCase):
    def _run(self, subs, events, decisions):
        with mock.patch.object(validation, "subjects", return_value=subs), \
                mock.patch.object(validation, "load_events",
                                  side_effect=lambda f: {"events": [{"id": i} for i in events[_key(f)]]}), \
                mock.patch.object(validation, "load_decisions", side_effect=lambda f: decisions[_key(f)]):
            return validation.compute(FakeProject())

    def test_sensitivity_precision_per_session_and_group(self):
        subs = [_subject("A1", "S0", 4), _subject("A2", "S0", 4), _subject("A1", "S1", 4)]
        events = {_key(s["folder"]): ["e1", "e2", "e3", "e4"] for s in subs}
        ok = {"e1": "ok", "e2": "ok", "e3": "ok", "e4": "no"}
        dec = {
            _key(subs[0]["folder"]): {"decisions": ok, "added": [], "blind": True},
            _key(subs[1]["folder"]): {"decisions": ok, "added": [{"t": 1}], "blind": False},
            # S1: the detector missed most events (many added by hand)
            _key(subs[2]["folder"]): {"decisions": ok, "added": [{"t": 1}, {"t": 2}, {"t": 3}, {"t": 4}, {"t": 5}], "blind": True},
        }
        rep = self._run(subs, events, dec)
        s0 = next(r for r in rep["by_session"] if r["session"] == "S0")
        self.assertEqual((s0["all"]["tp"], s0["all"]["fp"], s0["all"]["fn"]), (6, 2, 1))
        self.assertAlmostEqual(s0["all"]["sensitivity"], 6 / 7, places=3)
        self.assertAlmostEqual(s0["all"]["precision"], 6 / 8, places=3)
        self.assertEqual(s0["blind"]["recordings"], 1)
        s1 = next(r for r in rep["by_session"] if r["session"] == "S1")
        self.assertAlmostEqual(s1["all"]["sensitivity"], 3 / 8, places=3)
        self.assertGreater(s1["all"]["count_ratio"], 1.0)  # the detector under-counts here
        self.assertEqual({g["group"] for g in rep["by_group"]}, {"Ctrl", "Treat"})
        self.assertIn("S1;Ctrl;all;1;3;1;5;", validation.to_csv(rep))
        self.assertNotIn("kappa", s0["all"])
        self.assertEqual(len(s0["all"]["sensitivity_ci"]), 2)
        self.assertLess(s0["all"]["sensitivity_ci"][0], s0["all"]["sensitivity"])
        self.assertGreater(s0["all"]["sensitivity_ci"][1], s0["all"]["sensitivity"])

    def test_good_detector_is_not_called_poor(self):
        m = validation._metrics([{"tp": 98, "fp": 1, "fn": 1}])
        self.assertAlmostEqual(m["sensitivity"], 0.9899, places=3)
        self.assertNotIn("kappa", m)
        self.assertGreater(m["sensitivity_ci"][0], 0.94)

    def test_wilson_and_macro(self):
        lo, hi = validation.wilson(5, 10)
        self.assertAlmostEqual(lo, 0.2366, places=3)
        self.assertAlmostEqual(hi, 0.7634, places=3)
        self.assertIsNone(validation.wilson(0, 0))
        # a recording with many events does not dominate the macro mean
        m = validation._metrics([{"tp": 90, "fp": 0, "fn": 10}, {"tp": 1, "fp": 0, "fn": 1}])
        self.assertAlmostEqual(m["sensitivity_macro"], (0.9 + 0.5) / 2, places=3)
        self.assertGreater(m["sensitivity"], m["sensitivity_macro"])

    def test_unfinished_recordings_are_left_out(self):
        subs = [_subject("A1", "S0", 2, open_=1)]
        rep = self._run(subs, {_key(subs[0]["folder"]): ["e1", "e2"]},
                        {_key(subs[0]["folder"]): {"decisions": {"e1": "ok"}, "added": []}})
        self.assertEqual(rep["scored_recordings"], 0)

    def test_quality_check_warns_until_validated(self):
        with mock.patch.object(quality_check.validation, "compute",
                               return_value={"by_session": [{"session": "S0"}], "scored_recordings": 0}):
            c = quality_check._check_validation(FakeProject())
        self.assertEqual(c["severity"], "warn")

    def test_quality_check_flags_session_gap(self):
        def sess(name, sens):
            m = {"recordings": 3, "sensitivity": sens, "sensitivity_ci": [sens - 0.1, sens + 0.05]}
            return {"session": name, "scored_share": 0.5, "enough": True, "all": m, "blind": {"recordings": 0, "sensitivity": None}}
        rep = {"by_session": [sess("S0", 0.95), sess("S1", 0.7)], "scored_recordings": 6}
        with mock.patch.object(quality_check.validation, "compute", return_value=rep):
            c = quality_check._check_validation(FakeProject())
        self.assertEqual(c["severity"], "warn")
        self.assertTrue(any("S1" in i for i in c["items"]))


if __name__ == "__main__":
    unittest.main()
