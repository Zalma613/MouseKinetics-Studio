import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mousekinetics.modules.review import thresholds, validation_sample


def _points():
    pts = []
    for a in "ABCDEF":
        for v in (6.0, 7.0, 8.0):
            pts.append((a, v, 1))
        for v in (1.0, 2.0, 3.0):
            pts.append((a, v, 0))
    return pts


class GroupedCvTests(unittest.TestCase):
    def test_separable_data_scores_high_on_held_out_animals(self):
        cv = thresholds.grouped_cv(_points())
        self.assertEqual(cv["animals"], 6)
        self.assertEqual((cv["sensitivity"], cv["specificity"]), (1.0, 1.0))

    def test_too_few_animals_gives_no_figure(self):
        self.assertIsNone(thresholds.grouped_cv([p for p in _points() if p[0] in "AB"]))

    def test_every_fold_holds_out_whole_animals(self):
        # an animal whose depths are all "real" but low is only ever judged by a threshold learnt from the others
        pts = _points() + [("G", 0.5, 1), ("G", 0.6, 1)]
        cv = thresholds.grouped_cv(pts)
        self.assertLess(cv["sensitivity"], 1.0)  # G's low real events are missed: they did not help set the cut


class TuningSplitTests(unittest.TestCase):
    def test_sample_recordings_are_left_out_of_tuning(self):
        with tempfile.TemporaryDirectory() as tmp:
            class P:
                folder = Path(tmp)
            folders = [Path(tmp) / "eredmenyek" / "letra" / "S0" / f"Egyed_A{i}_eredmenyek" for i in range(3)]
            with mock.patch.object(thresholds, "_subjects", return_value=folders), \
                    mock.patch.object(validation_sample, "sample_folders", return_value={folders[1].as_posix()}):
                keep, left = thresholds._tuning_subjects(P())
            self.assertEqual(keep, [folders[0], folders[2]])
            self.assertEqual(left, 1)

    def test_collect_never_reads_a_sampled_recording(self):
        folders = [Path("/r/letra/S0/Egyed_A1_eredmenyek"), Path("/r/letra/S0/Egyed_A2_eredmenyek")]
        seen = []

        def load_events(f):
            seen.append(f)
            return {"kind": "hotpad", "events": []}  # leaves immediately
        with mock.patch.object(thresholds, "_tuning_subjects", return_value=(folders[:1], 1)), \
                mock.patch.object(thresholds.review, "load_events", side_effect=load_events):
            thresholds.collect(mock.Mock())
        self.assertEqual(seen, folders[:1])

    def test_animal_of_takes_the_first_part_of_animal_trial(self):
        self.assertEqual(thresholds.animal_of(Path("/x/Egyed_a12_3_eredmenyek")), "A12")

    def test_provenance_names_the_tuning_origin_or_manual(self):
        sug = {"units": {"mm": {"suggested": 4.2, "recordings": 8, "animals": 5, "real": 20, "rejected": 15,
                                "suggested_rates": {"sensitivity": 0.9, "specificity": 0.8}, "cv": {"youden": 0.6},
                                "validation": {"recordings": 3, "rates": {"suggested": {"precision": 0.8, "recall": 0.7}}}}}}
        src = thresholds.provenance(sug, 4.2, 12.0)
        self.assertEqual(src["mm"]["origin"], "tuning")
        self.assertEqual(src["mm"]["validation"]["recall"], 0.7)
        self.assertEqual(src["px"], {"origin": "manual"})
        self.assertEqual(thresholds.provenance(sug, 6.0, None)["mm"]["origin"], "manual")

    def test_validation_check_counts_marks_the_detector_never_proposed(self):
        folder = Path("/r/letra/S0/Egyed_A1_eredmenyek")
        sample = {"items": [{"folder": str(folder), "kind": "letra"}]}
        events = {"events": [{"id": "1", "t": 2.0, "code": "PAW"}, {"id": "2", "t": 5.0, "code": "PAW"}]}
        track = [(2.0, 8.0), (5.0, 1.0)]  # the first dip is deep, the second shallow
        refs = [{"t": 2.05, "code": "PAW"}, {"t": 9.0, "code": "PAW"}]  # the second mark was never proposed
        with mock.patch.object(validation_sample, "load", return_value=sample), \
                mock.patch.object(validation_sample, "reference_marks", return_value=(refs, {})), \
                mock.patch.object(thresholds.pose, "read_pose", return_value={"frames": [1]}), \
                mock.patch.object(thresholds.pose, "calibration", return_value=None), \
                mock.patch.object(thresholds.kinematics, "depth_track", return_value=("px", track)), \
                mock.patch.object(thresholds.review, "load_events", return_value=events):
            out = thresholds.validation_check(mock.Mock(), {"px": {"strict": 5.0, "loose": 0.5}})
        strict = out["px"]["rates"]["strict"]
        self.assertEqual((strict["precision"], strict["recall"]), (1.0, 0.5))  # 1 of 2 marks found at best
        loose = out["px"]["rates"]["loose"]
        self.assertEqual((loose["precision"], loose["recall"]), (0.5, 0.5))


if __name__ == "__main__":
    unittest.main()
