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
