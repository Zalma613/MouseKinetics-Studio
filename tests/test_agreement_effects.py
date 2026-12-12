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
