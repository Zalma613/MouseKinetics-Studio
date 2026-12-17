import json
import unittest
from pathlib import Path
from unittest import mock

from mousekinetics.modules.review import validation
from mousekinetics.modules.stats import quality_check


def _key(folder):
    return Path(str(folder)).as_posix()  # same key on Windows and POSIX


class FakeProject:
    folder = Path("/nonexistent-validation-project")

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

    def test_sample_is_reported_apart_and_not_mixed_with_other_review(self):
        subs = [_subject("A1", "S0", 2), _subject("A2", "S0", 2)]
        events = {_key(s["folder"]): ["e1", "e2"] for s in subs}
        dec = {_key(s["folder"]): {"decisions": {"e1": "ok", "e2": "ok"}, "added": [], "blind": False} for s in subs}
        sample = {"seed": 7, "share": 0.1, "items": [{"folder": subs[0]["folder"], "animal": "A1", "session": "S0", "group": "Ctrl"}]}
        rows = [{"animal": "A1", "session": "S0", "group": "Ctrl", "blind": True, "tp": 1, "fp": 0, "fn": 1}]
        with mock.patch.object(validation.validation_sample, "load", return_value=sample), \
                mock.patch.object(validation.validation_sample, "scored_rows", return_value=(rows, {"S0": 1})):
            rep = self._run(subs, events, dec)
        # the sampled recording is left out of the ordinary review figures, which keep only A2
        self.assertEqual(rep["overall"]["all"]["recordings"], 1)
        self.assertEqual(rep["sample"]["scored_recordings"], 1)
        self.assertEqual(rep["sample"]["overall"]["all"]["fn"], 1)
        self.assertEqual(rep["sample"]["seed"], 7)
        self.assertAlmostEqual(rep["sample"]["by_session"][0]["scored_share"], 0.5)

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


class SampleTests(unittest.TestCase):
    def _project(self, tmp):
        class P(FakeProject):
            folder = Path(tmp)

            def animals(self):
                rows = [{"Egyed_ID": f"A{i}", "Csoport": "Ctrl" if i % 2 else "Treat", "Bevon": "igen"} for i in range(1, 21)]
                return [], rows
        return P()

    def _subjects(self):
        return [{"folder": f"/r/{ss}/Egyed_A{i}", "animal": f"A{i}", "test": "letra", "session": ss, "kind": "letra",
                 "found": 0, "open": 0, "added": 0} for ss in ("S0", "S1") for i in range(1, 21)]

    def test_draw_is_reproducible_and_covers_every_session_and_group(self):
        import tempfile
        from unittest import mock

        from mousekinetics.modules.review import validation_sample as vs
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(vs, "subjects", return_value=self._subjects()):
            p = self._project(tmp)
            a = vs.draw(p, share=0.10, seed=42)
            b = vs.draw(p, share=0.10, seed=42)
            c = vs.draw(p, share=0.10, seed=43)
            self.assertEqual(a["items"], b["items"])  # fixed seed, same draw
            self.assertNotEqual(a["items"], c["items"])
            cells = {(i["session"], i["group"]) for i in a["items"]}
            self.assertEqual(len(cells), 4)  # 2 sessions x 2 groups
            self.assertEqual(len(a["items"]), 4 * 1)  # 10 per cell, 10 % = 1 each
            log = (Path(tmp) / "jegyzokonyv.jsonl").read_text(encoding="utf-8")
            self.assertIn("validacio_minta", log)

    def test_matching_window_and_limb(self):
        from mousekinetics.modules.review import validation_sample as vs
        ev = [{"t": 1.0, "code": "FOREPAW"}, {"t": 2.0, "code": "HINDPAW"}, {"t": 5.0, "code": "PAW"}]
        marks = [{"t": 1.2, "code": "FOREPAW"}, {"t": 2.1, "code": "FOREPAW"}, {"t": 9.0, "code": "PAW"}]
        m = vs.match(ev, marks)
        # the first pair matches; the second is the wrong limb; the last events are too far apart
        self.assertEqual(m, {"tp": 1, "fp": 2, "fn": 2})
        self.assertEqual(vs.match([], []), {"tp": 0, "fp": 0, "fn": 0})
        self.assertEqual(vs.match([{"t": 1.0, "code": "PAW"}], [{"t": 1.25, "code": "KÉZI"}]), {"tp": 1, "fp": 0, "fn": 0})
        self.assertEqual(vs.match([{"t": 1.0, "code": "PAW"}], [{"t": 1.5, "code": "PAW"}]), {"tp": 0, "fp": 1, "fn": 1})

    def test_blind_scoring_hides_the_detector_and_counts_empty_recordings(self):
        import tempfile
        from unittest import mock

        from mousekinetics.modules.review import validation_sample as vs
        with tempfile.TemporaryDirectory() as tmp:
            p = self._project(tmp)
            folder = Path(tmp) / "r" / "S0" / "Egyed_A1"
            folder.mkdir(parents=True)
            sample = {"seed": 1, "share": 0.1, "items": [{"folder": str(folder), "animal": "A1", "session": "S0", "group": "Ctrl"}]}
            (Path(tmp) / "statisztika").mkdir()
            (Path(tmp) / "statisztika" / "validacio_minta.json").write_text(json.dumps(sample), encoding="utf-8")
            full = {"folder": str(folder), "events": [{"id": "e1", "t": 1.0, "code": "PAW"}], "decisions": {"e1": "ok"},
                    "types": {}, "ai_verdicts": {"e1": {}}, "added": [], "runs": [], "summary": {}}
            with mock.patch.object(vs, "subject_detail", return_value=dict(full)):
                d = vs.detail(p, str(folder))
            self.assertEqual((d["events"], d["decisions"], d["ai_verdicts"]), ([], {}, {}))
            # "watched, no fault": complete with no marks, while the detector flagged one event -> a false positive
            with mock.patch.object(vs, "subject_detail", return_value=dict(full)):
                vs.save_score(p, str(folder), [], True, "T")
            with mock.patch.object(vs, "load_events", return_value={"events": full["events"]}):
                rows, drawn = vs.scored_rows(p)
            self.assertEqual(len(rows), 1)
            self.assertEqual((rows[0]["tp"], rows[0]["fp"], rows[0]["fn"]), (0, 1, 0))
            self.assertEqual(drawn, {"S0": 1})
            with self.assertRaises(ValueError):
                vs.save_score(p, str(folder) + "x", [], True, "T")


if __name__ == "__main__":
    unittest.main()
