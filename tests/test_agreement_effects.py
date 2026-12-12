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


class JobProgressTests(unittest.TestCase):
    def test_eta_from_finished_videos(self):
        import time
        from mousekinetics.modules.analysis.jobs import Job

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            job = Job(id=1, kind="letra", test="letra", session="A", videos=[{}, {}, {}, {}], out_dir=out)
            job.state, job.started = "fut", time.time() - 100
            self.assertEqual(job.progress()["done"], 0)
            self.assertIsNone(job.progress()["eta_s"])
            for n in ("Egyed_A1", "Egyed_A2"):
                (out / n).mkdir()
            pr = job.progress()
            self.assertEqual(pr["done"], 1)  # the second folder is still being written
            self.assertAlmostEqual(pr["eta_s"], 300, delta=3)
            job.state = "kész"
            self.assertEqual(job.progress()["done"], 4)


class IntegrityAndBundleTests(unittest.TestCase):
    def _project(self, tmp):
        from mousekinetics.core.project import create_project

        return create_project(Path(tmp) / "proj", "Demo", "DM", ["letra"], [{"name": "A", "date": "2026-01-01"}])

    def test_integrity_finds_problems_and_is_quiet_when_fine(self):
        from mousekinetics.core import integrity

        with tempfile.TemporaryDirectory() as tmp:
            p = self._project(tmp)
            self.assertEqual(integrity.check(p), [])
            res = p.folder / "eredmenyek" / "letra" / "A" / "Egyed_A1_eredmenyek"
            res.mkdir(parents=True)
            (res / "atnezes.json").write_text("{broken", encoding="utf-8")
            (p.folder / "elemzes.json").write_text('{"sources": ["/definitely/not/here"]}', encoding="utf-8")
            kinds = {i["kind"] for i in integrity.check(p)}
            self.assertEqual(kinds, {"empty_result", "review_json", "source"})

    def test_bundle_contains_export_files_and_methods(self):
        import json
        import zipfile

        from mousekinetics.modules.export import export as ex

        with tempfile.TemporaryDirectory() as tmp:
            p = self._project(tmp)
            with self.assertRaises(ValueError):
                ex.bundle(p)
            out = p.folder / ex.OUT_DIR
            out.mkdir(parents=True)
            (out / "tabla.csv").write_text("a;b\n1;2\n", encoding="utf-8")
            (out / "export.json").write_text(json.dumps({"files": ["tabla.csv"]}), encoding="utf-8")
            z = ex.bundle(p)
            try:
                with zipfile.ZipFile(z) as zf:
                    names = set(zf.namelist())
            finally:
                z.unlink()
            self.assertIn("tabla.csv", names)
            self.assertIn("modszertan_en.txt", names)


class RerunDiffTests(unittest.TestCase):
    def _write(self, folder, times):
        folder.mkdir(parents=True, exist_ok=True)
        rows = "Futas;Esemeny;Video_Ido_mp;Tipus_Kod;Letrafok_ID;Pozicio_mm;Video_Fajl;Tipus\n1;START;0.5;;;;v.mp4;\n"
        rows += "".join(f"1;HIBA;{t};LAB;3;100;v.mp4;Lábhiba\n" for t in times)
        (folder / "v_letra_hibak.csv").write_text(rows + "1;CEL;9.0;;;;v.mp4;\n", encoding="utf-8")

    def test_added_and_removed_events(self):
        from mousekinetics.modules.analysis import rerun_diff

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            self._write(out / "Egyed_A1_eredmenyek", [2.0, 3.0, 4.0])
            before = rerun_diff.snapshot(out)
            self._write(out / "Egyed_A1_eredmenyek", [2.1, 4.0, 6.0])  # 2.0 stays (within tolerance), 3.0 gone, 6.0 new
            diff = rerun_diff.compare(before, rerun_diff.snapshot(out))
            self.assertEqual(diff, [{"animal": "A1", "before": 3, "after": 3, "removed": 1, "added": 1}])
            self.assertIn("+1 új", rerun_diff.summary_lines(diff)[0])
            self.assertEqual(rerun_diff.compare(before, before), [])


class EventConfidenceTests(unittest.TestCase):
    def test_paw_confidence_around_events(self):
        from unittest import mock

        from mousekinetics.modules.review import event_confidence as ec

        def frame(t, c3, c6):  # 9 points: x, y, conf each; only the paws (3 and 6) matter
            f = [t] + [1.0, 1.0, 0.9] * 9
            for k, c in ((3, c3), (6, c6)):
                f[1 + 3 * k: 4 + 3 * k] = [None, None, None] if c is None else [1.0, 1.0, c]
            return f

        frames = [frame(0.0, 0.9, 0.9), frame(0.1, 0.9, 0.9), frame(1.0, None, 0.5), frame(1.05, -1.0, 0.5), frame(3.0, 0.9, 0.9)]
        events = [{"id": "a", "t": 0.05}, {"id": "b", "t": 1.02}, {"id": "c", "t": 2.0}]
        with mock.patch.object(ec.pose, "read_pose", return_value={"frames": frames}):
            out = ec.for_events(Path("."), events)
        self.assertAlmostEqual(out["a"], 0.9)
        self.assertAlmostEqual(out["b"], (0.0 + 0.5 + 1.0 + 0.5) / 4)
        self.assertNotIn("c", out)
        with mock.patch.object(ec.pose, "read_pose", return_value=None):
            self.assertEqual(ec.for_events(Path("."), events), {})


class ResumeTests(unittest.TestCase):
    def test_marker_and_remaining_videos(self):
        import os
        import time

        from mousekinetics.modules.analysis import resume

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vids = []
            for n in ("A1", "A2", "A3"):
                v = root / f"{n}.mp4"
                v.write_bytes(b"x")
                vids.append({"path": str(v), "animal": n, "trial": 1})
            out = root / "eredmenyek" / "letra" / "A"
            out.mkdir(parents=True)
            resume.write_marker(out, "letra", "letra", "A", {"runs": 3}, vids)
            for i, n in enumerate(("A1", "A2")):  # A1 finished, A2 is the newest folder (maybe cut off)
                d = out / f"Egyed_{n}_eredmenyek"
                d.mkdir()
                (d / "x_letra_hibak.csv").write_text("a\n", encoding="utf-8")
                os.utime(d, (time.time() + i, time.time() + i))
            runs = resume.interrupted(root, set())
            self.assertEqual(len(runs), 1)
            self.assertEqual([v["animal"] for v in runs[0]["videos"]], ["A2", "A3"])
            self.assertEqual(runs[0]["done"], 1)
            self.assertEqual(resume.interrupted(root, {out}), [])  # a job is working on it
            resume.clear_marker(out)
            self.assertEqual(resume.interrupted(root, set()), [])


class EngineConfidenceColumnTests(unittest.TestCase):
    def test_review_reads_the_confidence_column_when_present(self):
        from mousekinetics.modules.review import review

        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "Egyed_A1_eredmenyek"
            f.mkdir()
            (f / "x_letra_hibak.csv").write_text(
                "Futas;Esemeny;Video_Ido_mp;Tipus_Kod;Letrafok_ID;Pozicio_mm;Video_Fajl;Tipus;Megbizhatosag\n"
                "1;START;1.0;;;;v.mp4;;\n1;HIBA;2.0;LAB;3;100;v.mp4;Lábhiba;0.731\n1;HIBA;3.0;LAB;4;120;v.mp4;Lábhiba;\n"
                "1;CEL;8.0;;;;v.mp4;;\n", encoding="utf-8")
            ev = review.load_events(f)["events"]
        self.assertEqual(ev[0]["conf"], 0.731)
        self.assertEqual(ev[0]["conf_source"], "engine")
        self.assertIsNone(ev[1]["conf"])
