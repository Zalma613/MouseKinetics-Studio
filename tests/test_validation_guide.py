import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

from mousekinetics.modules.review import validation, validation_ai, validation_guide, validation_sample


def _video(path: Path, seconds=3, fps=30):
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (64, 48))
    for i in range(seconds * fps):
        w.write(np.full((48, 64, 3), i % 255, dtype=np.uint8))
    w.release()


class FakeProject:
    def __init__(self, folder):
        self.folder = Path(folder)

    def animals(self):
        return [], [{"Egyed_ID": "A1", "Csoport": "C", "Bevon": "igen"}]


def _sample(root: Path, names=("A1", "A2")):
    items = []
    for a in names:
        f = root / "r" / "S0" / f"Egyed_{a}_eredmenyek"
        f.mkdir(parents=True)
        items.append({"folder": str(f), "animal": a, "session": "S0", "group": "C", "kind": "letra"})
    (root / "statisztika").mkdir()
    (root / "statisztika" / "validacio_minta.json").write_text(json.dumps({"seed": 1, "share": 0.1, "items": items}))
    return items


def _score(root, folder, who, marks, complete=True):
    p = FakeProject(root)
    with mock.patch.object(validation_sample, "subject_detail", return_value={"folder": folder, "events": [], "runs": [], "summary": {}}):
        validation_sample.save_score(p, folder, marks, complete, who)


class GuideTests(unittest.TestCase):
    def test_steps_follow_the_state_of_the_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = FakeProject(root)
            self.assertEqual(validation_guide.guide(p, "Anna")["current"], "draw")
            items = _sample(root)
            self.assertEqual(validation_guide.guide(p, "")["current"], "me")
            g = validation_guide.guide(p, "Anna")
            self.assertEqual(g["current"], "score")
            self.assertEqual(len(g["mine_todo"]), 2)
            _score(root, items[0]["folder"], "Anna", [{"t": 1.0, "code": "FOREPAW"}])
            g = validation_guide.guide(p, "Anna")
            self.assertEqual((g["mine_done"], len(g["mine_todo"])), (1, 1))
            self.assertEqual(g["mine_todo"][0]["folder"], items[1]["folder"])
            _score(root, items[1]["folder"], "Anna", [])
            g = validation_guide.guide(p, "Anna")
            self.assertEqual(g["current"], "second")  # her part is done: someone else must score
            self.assertEqual(g["humans"], ["Anna"])
            self.assertEqual(validation_guide.guide(p, "Bela")["current"], "score")  # the other person has work to do

    def test_disagreement_goes_to_a_third_person_not_the_scorers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = FakeProject(root)
            items = _sample(root, ("A1",))
            _score(root, items[0]["folder"], "Anna", [{"t": 1.0, "code": "FOREPAW"}])
            _score(root, items[0]["folder"], "Bela", [])
            self.assertEqual(validation_guide.guide(p, "Cili")["current"], "adjudicate")
            self.assertEqual(len(validation_guide.guide(p, "Cili")["adjudicate"]), 1)
            self.assertEqual(validation_guide.guide(p, "Anna")["adjudicate"], [])  # Anna may not decide her own dispute

    def test_third_person_gets_the_recordings_with_fewer_than_two_scorers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = FakeProject(root)
            items = _sample(root, ("A1", "A2", "A3", "A4"))
            for it in items:
                _score(root, it["folder"], "Anna", [])
            for it in items[:2]:
                _score(root, it["folder"], "Bela", [])
            g = validation_guide.guide(p, "Cili")
            self.assertEqual([t["folder"] for t in g["mine_todo"]], [items[2]["folder"], items[3]["folder"]])
            self.assertEqual((g["mine_done"], g["assigned"]), (0, 2))
            self.assertEqual(g["current"], "score")
            _score(root, items[2]["folder"], "Cili", [])
            _score(root, items[3]["folder"], "Cili", [])
            g = validation_guide.guide(p, "Cili")
            self.assertEqual((g["mine_done"], len(g["mine_todo"]), g["assigned"]), (2, 0, 2))
            self.assertNotIn("Ehhez nem kell", g["steps"][2]["text"])


class AiScorerTests(unittest.TestCase):
    def _run(self, tmp, replies):
        root = Path(tmp)
        items = _sample(root, ("A1",))
        folder = Path(items[0]["folder"])
        video = root / "v.mp4"
        _video(video)
        calls = []

        def sender(url, headers, payload, timeout):
            calls.append(payload)
            text = replies[min(len(calls) - 1, len(replies) - 1)]
            return {"choices": [{"message": {"content": json.dumps(text)}}]}

        rec = validation_ai.score_recording(FakeProject(root), folder, video, confirm_upload=False, provider="openai_compat",
                                            model="m", base_url="http://localhost:1/v1", _http_override=sender)
        return root, folder, rec, calls

    def test_ai_marks_are_stored_apart_and_mapped_to_video_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            reply = {"faults": [{"frame": 3, "limb": "HINDPAW", "confidence": 0.9}, {"frame": 4, "limb": "HINDPAW", "confidence": 0.9},
                                {"frame": 2, "limb": "FOREPAW", "confidence": 0.2}]}
            root, folder, rec, calls = self._run(tmp, [reply, {"faults": []}])
            self.assertGreater(len(calls), 1)  # a 3 s video is several sheets
            self.assertEqual(len(rec["marks"]), 1)  # frames 3 and 4 are one slip; the unsure one is dropped
            self.assertEqual(rec["marks"][0]["code"], "HINDPAW")
            self.assertAlmostEqual(rec["marks"][0]["t"], 2 / 4.0, places=2)  # frame 3 of the first sheet, 4 frames a second
            self.assertTrue((folder / validation_ai.AI_SCORE_FILE).is_file())
            self.assertEqual(validation_sample.load_scores(folder), {})  # not one of the human scorers
            # the prompt never carries names
            self.assertNotIn("A1", json.dumps(calls[0]["messages"][0]["content"][0]["text"]))

    def test_a_video_over_the_sheet_limit_is_flagged_and_left_out_of_the_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(validation_ai, "MAX_SHEETS", 1):
                root, folder, rec, calls = self._run(tmp, [{"faults": [{"frame": 2, "limb": "FOREPAW", "confidence": 0.9}]}])
            self.assertEqual(len(calls), 1)
            self.assertTrue(rec["truncated"])
            self.assertLess(rec["watched_s"], rec["video_s"])
            _score(root, str(folder), "Anna", [{"t": 0.25, "code": "FOREPAW"}])
            sample = json.loads((root / "statisztika" / "validacio_minta.json").read_text())
            ai = validation._ai_scorer(sample)
            self.assertEqual((ai["recordings"], ai["truncated"]), (0, 1))

    def test_a_short_video_is_watched_to_the_end_and_the_sampling_is_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            _root, _folder, rec, _calls = self._run(tmp, [{"faults": []}])
            self.assertFalse(rec["truncated"])
            self.assertGreaterEqual(rec["watched_s"], rec["video_s"] - 0.5)
            self.assertIn("kép/s", rec["sampling"])

    def test_unknown_limb_and_specific_limb_on_a_shared_frame_are_one_fault(self):
        merged = validation_ai.merge_marks([{"t": 1.0, "run": 0, "code": "PAW"}, {"t": 1.1, "run": 0, "code": "FOREPAW"},
                                            {"t": 5.0, "run": 0, "code": "HINDPAW"}])
        self.assertEqual([(m["t"], m["code"]) for m in merged], [(1.0, "FOREPAW"), (5.0, "HINDPAW")])
        both = validation_ai.merge_marks([{"t": 1.0, "run": 0, "code": "FOREPAW"}, {"t": 1.1, "run": 0, "code": "HINDPAW"}])
        self.assertEqual(len(both), 2)  # two different known limbs are two faults

    def test_runs_are_sampled_denser_and_read_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with mock.patch.object(validation_ai.review, "load_events", return_value={"runs": [{"start": 4.0, "end": 6.0}]}):
                segs = validation_ai._segments(folder, 10.0)
            self.assertEqual(segs, [(0.0, 3.5, validation_ai.FPS), (3.5, 6.5, validation_ai.RUN_FPS), (6.5, 10.0, validation_ai.FPS)])
            video = folder / "v.mp4"
            _video(video, seconds=2)
            cap = cv2.VideoCapture(str(video))
            frames = validation_ai._read_frames(cap, [0.1, 0.2, 0.5], 30.0, False)
            cap.release()
            grey = [int(f[0, 0, 0]) for f in frames]
            self.assertTrue(grey[0] < grey[1] < grey[2])  # in order (frame i has grey level i, up to the codec)

    def test_remote_provider_needs_consent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            items = _sample(root, ("A1",))
            video = root / "v.mp4"
            _video(video)
            with self.assertRaises(validation_ai.ConsentRequired):
                validation_ai.score_recording(FakeProject(root), Path(items[0]["folder"]), video, provider="openai", model="m",
                                              _http_override=lambda *a: {})

    def test_report_compares_ai_with_the_human_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            reply = {"faults": [{"frame": 3, "limb": "FOREPAW", "confidence": 0.9}]}
            root, folder, _rec, _ = self._run(tmp, [reply, {"faults": []}])
            _score(root, str(folder), "Anna", [{"t": 0.5, "code": "FOREPAW"}, {"t": 2.0, "code": "FOREPAW"}])
            sample = json.loads((root / "statisztika" / "validacio_minta.json").read_text())
            ai = validation._ai_scorer(sample)
            self.assertEqual((ai["tp"], ai["fp"], ai["fn"]), (1, 0, 1))
            self.assertEqual(ai["recall"], 0.5)


if __name__ == "__main__":
    unittest.main()
