"""Tests for the rung heatmap, MouseAnalyzer results import and the chart builder's statistics series."""

from __future__ import annotations

import csv
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("MKS_BACKUP_OFF", "1")  # no backup timer writing into the real Documents folder

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mousekinetics.core.animals import write_animals  # noqa: E402
from mousekinetics.core.project import ANIMALS_FILE, create_project  # noqa: E402
from mousekinetics.modules.analysis import import_results as imp  # noqa: E402
from mousekinetics.modules.review.review import event_id  # noqa: E402
from mousekinetics.modules.stats import explorer as exp  # noqa: E402
from mousekinetics.modules.stats import rung_profile as rp  # noqa: E402

try:
    from scipy import stats as sc_stats
except ImportError:  # pragma: no cover - CI installs scipy
    sc_stats = None

ANIMAL_COLS = ["Egyed_ID", "Csoport", "Bevon", "Megjegyzes"]


def _read_semicolon_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh, delimiter=";"))


def _write_ladder_faults(folder: Path, stem: str, runs: list[tuple[int, float, float, list[tuple[float, str, object]]]]) -> None:
    """Write a ``*_letra_hibak.csv`` with START / HIBA / CEL rows: ``(run, start, end, [(t, code, rung), ...])``."""
    folder.mkdir(parents=True, exist_ok=True)
    lines = ["Futas;Video_Ido_mp;Esemeny;Tipus_Kod;Letrafok_ID;Video_Fajl"]
    for run, t0, t1, faults in runs:
        lines.append(f"{run};{t0};START;;;{stem}.mp4")
        for t, code, rung in faults:
            lines.append(f"{run};{t};HIBA;{code};{'' if rung is None else rung};{stem}.mp4")
        lines.append(f"{run};{t1};CEL;;;{stem}.mp4")
    (folder / f"{stem}_letra_hibak.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _seed_rung_sessions(root: Path) -> None:
    """Two groups in session ``t0``: Ctrl = A1 (two trials), Treat = B1; X9 is not in the group map; C1 has no data."""
    sess = root / "eredmenyek" / "letra" / "t0"
    a1 = sess / "Egyed_A1_eredmenyek"
    _write_ladder_faults(a1, "A1", [
        (1, 1.0, 5.0, [(2.0, "FOREPAW", 3), (3.0, "HINDPAW", 3), (3.5, "NOSE", None)]),
        (2, 10.0, 14.0, [(11.0, "PAW", 7), (12.0, "SLIP", 5)]),
    ])
    (a1 / "A1_kalibracio.json").write_text(json.dumps({"rungs": [{"id": i} for i in range(1, 11)]}), encoding="utf-8")
    (a1 / "atnezes.json").write_text(json.dumps({
        "decisions": {event_id(2, 12.0, "SLIP"): "no", event_id(1, 2.0, "FOREPAW"): "ok"},
        "types": {event_id(2, 11.0, "PAW"): "HINDPAW"},
        "added": [{"id": "kezi-1", "run": 1, "t": 4.0, "code": "FOREPAW", "rung": 3}],
    }), encoding="utf-8")
    _write_ladder_faults(sess / "Egyed_A1_p2_eredmenyek", "A1_p2", [(1, 1.0, 4.0, [(2.0, "MELLSO", 3)])])
    _write_ladder_faults(sess / "Egyed_B1_eredmenyek", "B1", [(1, 1.0, 4.0, [(2.0, "HATSO", 2), (2.5, "ORR", None)])])
    _write_ladder_faults(sess / "Egyed_X9_eredmenyek", "X9", [(1, 1.0, 4.0, [(2.0, "PAW", 1)])])
    (sess / "Egyed_C1_eredmenyek").mkdir(parents=True)
    (sess / "_bemenet").mkdir()  # not an Egyed_ folder: ignored


GROUP_MAP = {"A1": "Ctrl", "B1": "Treat", "C1": "Ctrl"}


class TestRungProfile(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_rung_"))
        _seed_rung_sessions(self.tmp)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_classify_code(self) -> None:
        cases = {
            "forepaw": "forepaw", "MELLSO": "forepaw", " hindpaw ": "hindpaw", "HATSO": "hindpaw",
            "NOSE": "nose", "orr": "nose", "PAW": "general_paw", "SLIP": "general_paw", "DEEP": "general_paw",
            "MANCS": "general_paw", "": "general_paw", "TAIL": "other", "REARING": "other",
        }
        for code, want in cases.items():
            self.assertEqual(rp._classify_code(code), want, code)
        self.assertEqual(rp._classify_code(None), "general_paw")  # type: ignore[arg-type]

    def test_folder_max_rung(self) -> None:
        d = self.tmp / "mr"
        d.mkdir()
        self.assertEqual(rp._folder_max_rung(d), 0)
        (d / "x_ladder_registration.json").write_text(json.dumps({"total_rungs": 42}), encoding="utf-8")
        self.assertEqual(rp._folder_max_rung(d), 42)
        # calibration wins over registration; the highest rung id counts, not the list length
        (d / "x_kalibracio.json").write_text(json.dumps({"rungs": [{"id": 2}, {"id": 17}, {"id": 5}]}), encoding="utf-8")
        self.assertEqual(rp._folder_max_rung(d), 17)
        # macOS resource forks and broken files are skipped
        e = self.tmp / "mr2"
        e.mkdir()
        (e / "._x_kalibracio.json").write_text(json.dumps({"rungs": 99}), encoding="utf-8")
        (e / "y_kalibracio.json").write_text("{not json", encoding="utf-8")
        (e / "y_ladder_registration.json").write_text(json.dumps({"total_rungs": 0}), encoding="utf-8")
        self.assertEqual(rp._folder_max_rung(e), 0)

    def test_profile_with_review(self) -> None:
        prof = rp.compute_rung_profile_from_paths(self.tmp, [("t0", "Start"), ("t1", "Missing")], GROUP_MAP)
        self.assertTrue(prof["ready"])
        self.assertTrue(prof["has_rungs"])
        self.assertEqual(prof["rungs"], list(range(1, 11)))  # max rung from the calibration file
        self.assertEqual(prof["groups"], ["Ctrl", "Treat"])
        self.assertEqual(prof["sessions"], ["Start"])  # t1 has no folder

        hm = {r["group"]: r for r in prof["heatmap"]}
        self.assertEqual([r["group"] for r in prof["heatmap"]], ["Ctrl", "Treat"])
        ctrl = hm["Ctrl"]
        # A1 and A1_p2 are the same animal; runs add up (2 + 1)
        self.assertEqual((ctrl["animals"], ctrl["runs"]), (1, 3))
        # rung 3: FOREPAW + HINDPAW + added FOREPAW + MELLSO (p2); rung 7: PAW retyped to HINDPAW; SLIP on 5 rejected
        self.assertEqual(ctrl["counts"]["3"], 4)
        self.assertEqual(ctrl["counts"]["7"], 1)
        self.assertEqual(ctrl["counts"]["5"], 0)
        self.assertEqual(ctrl["per_run"]["3"], round(4 / 3, 3))
        self.assertEqual(ctrl["total_faults"], 5)
        self.assertEqual(set(ctrl["counts"]), {str(i) for i in range(1, 11)})
        self.assertEqual(hm["Treat"]["counts"]["2"], 1)
        self.assertEqual(prof["max_count"], 4)
        self.assertEqual(prof["max_per_run"], round(4 / 3, 3))

        pb = {r["group"]: r for r in prof["paw_breakdown"]}
        c = pb["Ctrl"]
        self.assertEqual((c["forepaw"], c["hindpaw"], c["general_paw"], c["nose"], c["total_paw"]), (3, 2, 0, 1, 5))
        self.assertEqual((c["fore_pct"], c["hind_pct"], c["gen_pct"]), (60.0, 40.0, 0.0))
        self.assertEqual(c["fore_per_run"], 1.0)
        self.assertEqual(c["total_paw_per_run"], round(5 / 3, 3))
        t = pb["Treat"]
        self.assertEqual((t["forepaw"], t["hindpaw"], t["nose"], t["total_paw"]), (0, 1, 1, 1))

        self.assertEqual(prof["totals"], {"runs": 4, "total_paw": 6, "forepaw": 3, "hindpaw": 3, "general_paw": 0, "nose": 2})
        self.assertEqual(prof["rung_totals"]["3"], {"count": 4, "forepaw": 3, "hindpaw": 1, "general_paw": 0})
        # hotspots: most faults first, ties by rung number
        self.assertEqual([h["rung"] for h in prof["hotspots"]], [3, 2, 7])
        self.assertEqual(prof["hotspots"][0]["per_run"], 1.0)

    def test_profile_without_review_uses_raw_events(self) -> None:
        prof = rp.compute_rung_profile_from_paths(self.tmp, [("t0", "Start")], GROUP_MAP, use_review=False)
        c = {r["group"]: r for r in prof["paw_breakdown"]}["Ctrl"]
        # no added event, PAW stays general, the rejected SLIP counts again
        self.assertEqual((c["forepaw"], c["hindpaw"], c["general_paw"]), (2, 1, 2))
        ctrl = {r["group"]: r for r in prof["heatmap"]}["Ctrl"]
        self.assertEqual((ctrl["counts"]["3"], ctrl["counts"]["5"], ctrl["counts"]["7"]), (3, 1, 1))

    def test_empty_group_map_keeps_every_animal(self) -> None:
        prof = rp.compute_rung_profile_from_paths(self.tmp, [("t0", "Start")], {})
        self.assertEqual(prof["groups"], ["–"])
        row = prof["heatmap"][0]
        self.assertEqual(row["animals"], 3)  # A1, B1, X9
        self.assertEqual(row["counts"]["1"], 1)

    def test_no_data(self) -> None:
        prof = rp.compute_rung_profile_from_paths(self.tmp, [("nincs", "Nincs")], GROUP_MAP)
        self.assertFalse(prof["ready"])
        self.assertFalse(prof["has_rungs"])
        self.assertEqual((prof["rungs"], prof["heatmap"], prof["hotspots"]), ([], [], []))
        self.assertEqual(prof["totals"]["runs"], 0)

    def test_rung_csv_layout(self) -> None:
        prof = rp.compute_rung_profile_from_paths(self.tmp, [("t0", "Start")], GROUP_MAP)
        rows = list(csv.reader(rp.rung_profile_csv(prof).splitlines()))
        self.assertEqual(len(rows), 3 + 10)  # OriginPro long name / units / comments + one row per rung
        self.assertEqual(rows[0], [
            "Rung_ID", "Ctrl_Start_per_run", "Ctrl_Start_count", "Treat_Start_per_run", "Treat_Start_count",
            "Total_Forepaw", "Total_Hindpaw", "Total_General_Paw", "Total_All",
        ])
        self.assertEqual(rows[1][1:3], ["faults/run", "count"])
        self.assertEqual(rows[2][1], "Ctrl | Start (faults/run)")
        rung3 = rows[3 + 2]
        self.assertEqual(rung3, ["3", str(round(4 / 3, 3)), "4", "0.0", "0", "3", "1", "0", "4"])
        self.assertEqual(rows[3], ["1", "0.0", "0", "0.0", "0", "0", "0", "0", "0"])

    def test_csv_falls_back_to_paw_breakdown_without_rungs(self) -> None:
        d = self.tmp / "norung"
        _write_ladder_faults(d / "eredmenyek" / "letra" / "t0" / "Egyed_A1_eredmenyek", "A1",
                             [(1, 1.0, 4.0, [(2.0, "FOREPAW", None), (3.0, "HINDPAW", None)])])
        prof = rp.compute_rung_profile_from_paths(d, [("t0", "Start")], {"A1": "Ctrl"})
        self.assertTrue(prof["ready"])
        self.assertFalse(prof["has_rungs"])
        out = rp.rung_profile_csv(prof)
        self.assertEqual(out, rp.paw_breakdown_csv(prof))
        rows = list(csv.reader(out.splitlines()))
        self.assertEqual(rows[0][0], "Group")
        self.assertEqual(rows[1][2:4], ["n", "n"])
        self.assertEqual(rows[3][:8], ["Ctrl", "Start", "1", "1", "1", "1", "0", "2"])
        self.assertEqual(rows[3][8:10], ["50.0", "50.0"])


class TestRungProfileApi(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        self.tmp = Path(tempfile.mkdtemp(prefix="mks_rungapi_"))
        self.env = mock.patch.dict("os.environ", {"MKS_SETTINGS_DIR": str(self.tmp / "cfg")})
        self.env.start()
        self.client = TestClient(app_mod.app)
        self.proj = self.tmp / "p"
        r = self.client.post("/api/project/create", json={
            "folder": str(self.proj), "name": "Rung", "code": "RG1", "tests": ["letra"],
            "sessions": [{"name": "t0", "date": "2027-01-10"}],
        })
        self.assertEqual(r.status_code, 200, r.text)
        # B1 is excluded from the experiment and must not appear
        r = self.client.put("/api/project/animals", json={"csv_text": "Egyed_ID;Csoport;Bevon\nA1;Ctrl;igen\nB1;Treat;nem\n"})
        self.assertEqual(r.status_code, 200, r.text)
        _seed_rung_sessions(self.proj)

    def tearDown(self) -> None:
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_endpoints(self) -> None:
        r = self.client.get("/api/stats/rung-profile")
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertEqual(d["groups"], ["Ctrl"])
        self.assertEqual(d["totals"]["forepaw"], 3)
        raw = self.client.get("/api/stats/rung-profile", params={"use_review": "false"}).json()
        self.assertEqual(raw["totals"]["general_paw"], 2)

        c = self.client.get("/api/stats/rung-profile.csv")
        self.assertEqual(c.status_code, 200)
        self.assertIn("letrafok_hoterkep.csv", c.headers["content-disposition"])
        self.assertTrue(c.text.startswith("Rung_ID,Ctrl_t0_per_run,Ctrl_t0_count,Total_Forepaw"))


class TestImportResults(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_imp_"))
        self.p = create_project(self.tmp / "proj", "Import", "IM1", ["letra", "hotpad"], [{"name": "t0"}, {"name": "t1"}])
        write_animals(self.p.folder / ANIMALS_FILE, ANIMAL_COLS, [{"Egyed_ID": "A1", "Csoport": "Ctrl", "Bevon": "igen"}])

        self.src = self.tmp / "ma_out"
        a1 = self.src / "Egyed_a1_eredmenyek"  # lower-case ID from an older MouseAnalyzer run
        a1.mkdir(parents=True)
        (a1 / "a1_meresi_adatok.csv").write_text(
            "Egyed_ID;Futas_Sorszam;Video_Fajl\na1;1;/old/disk/rec_a1.MP4\n", encoding="utf-8")
        (a1 / "._a1_meresi_adatok.csv").write_bytes(b"\x00\x05")
        z9 = self.src / "Egyed_Z9_p2_eredmenyek"
        z9.mkdir()
        (z9 / "z9_meresi_adatok.csv").write_text("Egyed_ID,Futas_Sorszam\nz9,1\nz9,2\n", encoding="utf-8")
        (self.src / "Egyed_H1_hotpad").mkdir()  # minority type: ignored when detecting
        (self.src / "_kalibracio").mkdir()
        (self.src / "_kalibracio" / "cal.json").write_text("{}", encoding="utf-8")

        self.vids = self.tmp / "vids"
        self.vids.mkdir()
        for n in ("rec_a1.MP4", "Z9_p2_audit.mp4", "Z9_p2.mov", "notes.txt"):
            (self.vids / n).write_bytes(b"x")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_strip_and_split(self) -> None:
        self.assertEqual(imp._strip_subject_dir_name("Egyed_A1_hotpad"), ("A1", "hotpad"))
        self.assertEqual(imp._strip_subject_dir_name("Egyed_A1_p2_eredmenyek"), ("A1_p2", "letra"))
        self.assertEqual(imp._strip_subject_dir_name("Egyed_A1"), ("A1", ""))
        self.assertEqual(imp._split_trial("A1_p3"), ("A1", 3))
        self.assertEqual(imp._split_trial("A1_P0"), ("A1", 1))
        self.assertEqual(imp._split_trial("A1"), ("A1", 1))
        self.assertEqual(imp._split_trial("_p2"), ("_p2", 1))

    def test_match_animal_id(self) -> None:
        known = ["B14", " 27 ", "A1"]
        self.assertEqual(imp.match_animal_id("b14", known), ("B14", 1, True))
        self.assertEqual(imp.match_animal_id("B14_p3", known), ("B14", 3, True))
        self.assertEqual(imp.match_animal_id("K3_letra_t0_B14_p2", known), ("B14", 2, True))
        self.assertEqual(imp.match_animal_id("K3_letra_t0_Q7_p2", known), ("Q7", 2, False))
        self.assertEqual(imp.match_animal_id("mouse_27_left", known), ("27", 1, True))
        self.assertEqual(imp.match_animal_id("27extra", known), ("27", 1, True))
        self.assertEqual(imp.match_animal_id("a1-extra_p2", known), ("A1", 2, True))
        aid, trial, ok = imp.match_animal_id("Új egér", [])
        self.assertFalse(ok)
        self.assertEqual(trial, 1)
        self.assertNotIn(" ", aid)

    def test_detect_subject_folders(self) -> None:
        test, dirs = imp.detect_subject_folders(self.src)
        self.assertEqual(test, "letra")
        # Windows paths sort case-insensitively, so only the set of folders is checked
        self.assertCountEqual([d.name for d in dirs], ["Egyed_Z9_p2_eredmenyek", "Egyed_a1_eredmenyek"])
        self.assertEqual(imp.detect_subject_folders(self.src / "Egyed_H1_hotpad"), ("hotpad", [self.src / "Egyed_H1_hotpad"]))
        empty = self.tmp / "empty"
        empty.mkdir()
        with self.assertRaises(ValueError):
            imp.detect_subject_folders(empty)

    def test_preview(self) -> None:
        prev = imp.preview_import(self.p, str(self.src), str(self.vids))
        self.assertEqual(prev["test"], "letra")
        self.assertEqual((prev["count"], prev["unknown_count"], prev["videos_found"]), (2, 1, 2))
        items = {it["raw_stem"]: it for it in prev["items"]}
        a1 = items["a1"]
        self.assertEqual((a1["animal"], a1["trial"], a1["matched"]), ("A1", 1, True))
        self.assertEqual(a1["video_name"], "rec_a1.MP4")  # found through Video_Fajl in the results CSV
        self.assertEqual(a1["files"], 1)  # the ._ resource fork is not counted
        z9 = items["Z9_p2"]
        self.assertEqual((z9["animal"], z9["trial"], z9["matched"]), ("Z9", 2, False))
        self.assertEqual(z9["video_name"], "Z9_p2.mov")  # the _audit.mp4 render is never picked

        self.assertEqual(imp.preview_import(self.p, str(self.src), test_override="HOTPAD")["test"], "hotpad")
        self.assertEqual(imp.preview_import(self.p, str(self.src), test_override="xyz")["test"], "letra")
        with self.assertRaises(ValueError):
            imp.preview_import(self.p, str(self.tmp / "nincs"))

    def test_import_folder(self) -> None:
        res = imp.import_folder(self.p, str(self.src), "t0", video_folder=str(self.vids))
        self.assertEqual(res["test"], "letra")
        self.assertEqual(res["session"], "t0")
        self.assertEqual((res["imported"], res["skipped"], res["videos_linked"]), (2, 0, 2))
        self.assertEqual(res["added_animals"], ["Z9"])

        dest = self.p.folder / "eredmenyek" / "letra" / "t0"
        self.assertEqual(Path(res["dest"]), dest)
        a1 = dest / "Egyed_A1_eredmenyek"
        z9 = dest / "Egyed_Z9_p2_eredmenyek"
        self.assertTrue(a1.is_dir() and z9.is_dir())
        self.assertFalse((a1 / "._a1_meresi_adatok.csv").exists())
        # Egyed_ID in the copied CSVs follows the Studio ID, delimiter kept
        self.assertEqual([r["Egyed_ID"] for r in _read_semicolon_csv(a1 / "a1_meresi_adatok.csv")], ["A1"])
        with (z9 / "z9_meresi_adatok.csv").open(encoding="utf-8-sig", newline="") as fh:
            self.assertEqual([r["Egyed_ID"] for r in csv.DictReader(fh)], ["Z9", "Z9"])
        # the source is left untouched
        self.assertIn("a1;1", (self.src / "Egyed_a1_eredmenyek" / "a1_meresi_adatok.csv").read_text(encoding="utf-8"))

        stage = dest / "_bemenet"
        self.assertTrue((stage / "A1.MP4").exists())
        self.assertTrue((stage / "Z9_p2.mov").exists())
        self.assertTrue((dest / "_kalibracio" / "cal.json").is_file())

        _, rows = self.p.animals()
        by_id = {r["Egyed_ID"]: r for r in rows}
        self.assertEqual(set(by_id), {"A1", "Z9"})
        self.assertEqual(by_id["Z9"]["Bevon"], "igen")
        self.assertEqual(by_id["A1"]["Csoport"], "Ctrl")

        # second import without overwrite skips everything and adds no animal
        again = imp.import_folder(self.p, str(self.src), "t0", overwrite=False)
        self.assertEqual((again["imported"], again["skipped"], again["added_animals"]), (0, 2, []))

        # overwrite replaces stale files in the destination
        (a1 / "regi.txt").write_text("x", encoding="utf-8")
        imp.import_folder(self.p, str(self.src), "t0")
        self.assertFalse((a1 / "regi.txt").exists())

    def test_import_without_adding_unknown(self) -> None:
        res = imp.import_folder(self.p, str(self.src), "t1", add_unknown=False)
        self.assertEqual(res["added_animals"], [])
        self.assertEqual(res["videos_linked"], 0)
        _, rows = self.p.animals()
        self.assertEqual([r["Egyed_ID"] for r in rows], ["A1"])
        self.assertTrue((self.p.folder / "eredmenyek" / "letra" / "t1" / "Egyed_Z9_p2_eredmenyek").is_dir())

    def test_unknown_session(self) -> None:
        with self.assertRaises(ValueError):
            imp.import_folder(self.p, str(self.src), "nincs-ilyen")

    def test_hotpad_import_rebuilds_summary(self) -> None:
        src = self.tmp / "hp_out"
        h1 = src / "Egyed_A1_hotpad"
        h2 = src / "Egyed_N5_hotpad"
        h1.mkdir(parents=True)
        h2.mkdir()
        (h1 / "A1_hotpad_osszesito.csv").write_text(
            "Egyed_ID;Video_Fajl;Allat_Ideje_mp\nwrong;A1.mp4;12.5\n", encoding="utf-8")
        (h2 / "N5_hotpad_osszesito.csv").write_text(
            "Egyed_ID;Video_Fajl;Allat_Ideje_mp;Cutoff_Elerve\nN5;N5.mp4;30.0;Igen\n", encoding="utf-8")
        res = imp.import_folder(self.p, str(src), "t0")
        self.assertEqual(res["test"], "hotpad")
        self.assertEqual(res["imported"], 2)
        dest = self.p.folder / "eredmenyek" / "hotpad" / "t0"
        self.assertTrue((dest / "Egyed_A1_hotpad").is_dir())
        rows = _read_semicolon_csv(dest / "Hotpad_Osszesito.csv")
        self.assertEqual([r["Egyed_ID"] for r in rows], ["A1", "N5"])  # normalised before merging
        self.assertEqual(list(rows[0]), ["Egyed_ID", "Video_Fajl", "Allat_Ideje_mp", "Cutoff_Elerve"])
        self.assertEqual(rows[0]["Cutoff_Elerve"], "")
        self.assertEqual(rows[1]["Allat_Ideje_mp"], "30.0")


class TestChartBuilderStats(unittest.TestCase):
    """The series and p-values the Statistics chart builder draws (box plots, brackets, before/after, change)."""

    def test_box_summary(self) -> None:
        empty = exp._box_summary([])
        self.assertEqual(empty["n"], 0)
        self.assertTrue(all(v is None for k, v in empty.items() if k != "n"))

        b = exp._box_summary([1.0, 2.0, 3.0, 4.0, 100.0])
        self.assertEqual((b["n"], b["median"], b["min"], b["max"]), (5, 3.0, 1.0, 100.0))
        self.assertEqual(b["whisker_lo"], 1.0)
        self.assertEqual(b["whisker_hi"], 4.0)  # the outlier sits beyond Q3 + 1.5 IQR
        self.assertAlmostEqual(b["mean"], 22.0)
        self.assertLessEqual(b["q1"], b["median"])
        self.assertLessEqual(b["median"], b["q3"])

        one = exp._box_summary([5.0])
        self.assertEqual((one["min"], one["max"], one["whisker_lo"], one["whisker_hi"]), (5.0, 5.0, 5.0, 5.0))

    def test_clean_num(self) -> None:
        self.assertEqual(exp._clean_num(3), 3.0)
        self.assertIsNone(exp._clean_num(float("nan")))
        self.assertIsNone(exp._clean_num(float("inf")))
        self.assertIsNone(exp._clean_num("3.0"))
        self.assertIsNone(exp._clean_num(None))

    def test_between_test_needs_two_groups(self) -> None:
        self.assertIsNone(exp._between_test(None, ["A", "B"], {"A": [1.0, 2.0], "B": [3.0, 4.0]}, "auto"))
        if sc_stats is None:
            self.skipTest("scipy not installed")
        self.assertIsNone(exp._between_test(sc_stats, ["A"], {"A": [1.0, 2.0]}, "auto"))
        # a group with a single animal drops out, leaving only one: no p, and the result says why
        one = exp._between_test(sc_stats, ["A", "B"], {"A": [1.0, 2.0], "B": [3.0]}, "auto", 2)
        assert one is not None
        self.assertIsNone(one["p_value"])
        self.assertEqual(one["excluded"], {"B": 1})

    @unittest.skipIf(sc_stats is None, "scipy not installed")
    def test_small_groups_are_left_out_and_reported(self) -> None:
        vals = {"A": [1.0, 1.2], "B": [2.0, 2.2], "C": [1.0, 1.1, 1.3, 1.2, 1.4]}
        r = exp._between_test(sc_stats, ["A", "B", "C"], vals, "nonparametric")  # default minimum is 3
        assert r is not None and r["p_value"] is None
        self.assertEqual(r["excluded"], {"A": 2, "B": 2})
        self.assertIn("kevés adat", r["reason"])
        vals["B"] = [2.0, 2.2, 2.4, 2.1]
        r2 = exp._between_test(sc_stats, ["A", "B", "C"], vals, "nonparametric")
        assert r2 is not None
        self.assertIsNotNone(r2["p_value"])
        self.assertEqual(r2["excluded"], {"A": 2})  # A stays out of the test and the result lists it
        self.assertEqual(exp._between_test(sc_stats, ["A", "B"], {"A": [1.0], "B": [2.0, 3.0, 4.0]}, "auto")["p_value"], None)

    @unittest.skipIf(sc_stats is None, "scipy not installed")
    def test_between_test_two_and_three_groups(self) -> None:
        a = [1.0, 1.2, 0.9, 1.1, 1.05]
        b = [3.0, 3.3, 2.8, 3.1, 2.95]
        c = [1.0, 1.1, 0.95, 1.2, 1.02]
        t = exp._between_test(sc_stats, ["A", "B"], {"A": a, "B": b}, "parametric")
        assert t is not None
        self.assertEqual(t["method"], "Welch t-test")
        self.assertLess(t["p_value"], 0.001)
        self.assertEqual(t["sig"], "***")
        self.assertEqual(len(t["pairwise"]), 1)
        self.assertEqual((t["pairwise"][0]["g1"], t["pairwise"][0]["g2"]), ("A", "B"))
        self.assertEqual(t["p_value"], round(sc_stats.ttest_ind(a, b, equal_var=False).pvalue, 6))

        mw = exp._between_test(sc_stats, ["A", "B"], {"A": a, "B": b}, "nonparametric")
        assert mw is not None
        self.assertEqual(mw["method"], "Mann-Whitney U")

        three = exp._between_test(sc_stats, ["A", "B", "C"], {"A": a, "B": b, "C": c}, "parametric")
        assert three is not None
        self.assertEqual(three["method"], "One-way ANOVA")
        self.assertEqual([(x["g1"], x["g2"]) for x in three["pairwise"]], [("A", "B"), ("A", "C"), ("B", "C")])
        self.assertGreater({(x["g1"], x["g2"]): x["p_value"] for x in three["pairwise"]}[("A", "C")], 0.05)
        kw = exp._between_test(sc_stats, ["A", "B", "C"], {"A": a, "B": b, "C": c}, "nonparametric")
        assert kw is not None
        self.assertEqual(kw["method"], "Kruskal-Wallis")

        same = exp._between_test(sc_stats, ["A", "B"], {"A": [2.0, 2.0], "B": [2.0, 2.0]}, "parametric", 2)
        assert same is not None
        self.assertEqual(same["p_value"], 1.0)

    @unittest.skipIf(sc_stats is None, "scipy not installed")
    def test_paired_test(self) -> None:
        self.assertIsNone(exp._paired_test(sc_stats, [(1.0, 2.0)], "auto"))
        self.assertIsNone(exp._paired_test(None, [(1.0, 2.0), (2.0, 3.0)], "auto"))

        flat = exp._paired_test(sc_stats, [(1.0, 1.0), (2.0, 2.0), (3.0, 3.0)], "auto")
        assert flat is not None
        self.assertEqual((flat["p_value"], flat["sig"], flat["n"]), (1.0, "ns", 3))

        shift = exp._paired_test(sc_stats, [(1.0, 3.0), (2.0, 4.0), (5.0, 7.0)], "parametric")
        assert shift is not None
        self.assertEqual((shift["p_value"], shift["sig"], shift["stat"]), (0.0, "***", 999.0))
        down = exp._paired_test(sc_stats, [(3.0, 1.0), (4.0, 2.0)], "parametric")
        assert down is not None
        self.assertEqual(down["stat"], -999.0)

        pairs = [(1.0, 2.1), (2.0, 3.3), (3.0, 3.9), (4.0, 5.2), (5.0, 6.4), (6.0, 6.8)]
        pt = exp._paired_test(sc_stats, pairs, "parametric")
        assert pt is not None
        self.assertEqual(pt["method"], "Paired t-test")
        x0 = [a for a, _ in pairs]
        x1 = [b for _, b in pairs]
        self.assertEqual(pt["p_value"], round(sc_stats.ttest_rel(x1, x0).pvalue, 6))
        self.assertGreater(pt["stat"], 0)
        wx = exp._paired_test(sc_stats, pairs, "nonparametric")
        assert wx is not None
        self.assertEqual(wx["method"], "Wilcoxon signed-rank")
        # with two pairs the nonparametric mode falls back to the paired t-test
        two = exp._paired_test(sc_stats, [(1.0, 2.0), (2.0, 3.5)], "nonparametric")
        assert two is not None
        self.assertEqual(two["method"], "Paired t-test")


class TestChartBuilderExplore(unittest.TestCase):
    """``explore()`` end to end on a small ladder project with three sessions."""

    CTRL = ["A1", "A2", "A3", "A4"]
    TREAT = ["B1", "B2", "B3", "B4"]

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_chart_"))
        self.p = create_project(self.tmp / "proj", "Chart", "CH1", ["letra"],
                                [{"name": "t0", "date": "2027-01-10"}, {"name": "t1", "date": "2027-01-20"},
                                 {"name": "t2", "date": "2027-01-30"}])
        write_animals(self.p.folder / ANIMALS_FILE, ANIMAL_COLS,
                      [{"Egyed_ID": a, "Csoport": "Ctrl", "Bevon": "igen"} for a in self.CTRL]
                      + [{"Egyed_ID": a, "Csoport": "Treat", "Bevon": "igen"} for a in self.TREAT])
        self.faults: dict[tuple[str, str], float] = {}
        for s_idx, sess in enumerate(["t0", "t1", "t2"]):
            for i, aid in enumerate(self.CTRL + self.TREAT):
                if sess == "t1" and aid == "B4":
                    continue  # one missing measurement
                treat = aid in self.TREAT
                jitter = ((i * 7 + s_idx * 3) % 5) * 0.07  # keeps per-group change non-constant
                f = 4.0 + i * 0.25 + jitter + (0.1 * s_idx if not treat else -1.2 * s_idx)
                self.faults[(aid, sess)] = round(f, 2)
                d = self.p.folder / "eredmenyek" / "letra" / sess / f"Egyed_{aid}_eredmenyek"
                d.mkdir(parents=True)
                (d / f"egyed_{aid}_meresi_adatok.csv").write_text(
                    "Egyed_ID;Futas_Sorszam;Teljes_Athaladasi_Ido_mp;Netto_Mozgasi_Ido_mp;"
                    "Megallasok_OsszIdeje_mp;Mancs_Labhiba_Db;Orr_Lenezes_Db;Atlagsebesseg_cm_mp\n"
                    f"{aid};1;3.5;3.2;0.3;{f:.2f};1.0;{18.0 + i * 0.3:.2f}\n",
                    encoding="utf-8",
                )

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _faults_measure(self, d: dict) -> dict:
        return next(m for m in d["measures"] if m["id"] == "Mancs_Labhiba_Db")

    def test_default_baseline_compare_and_series(self) -> None:
        d = exp.explore(self.p, stat_test="parametric")
        self.assertTrue(d["ready"])
        self.assertEqual((d["baseline"], d["compare"]), ("t0", "t2"))
        self.assertEqual(d["groups"], ["Ctrl", "Treat"])
        self.assertEqual(d["group_col"], "Csoport")
        self.assertEqual([s["name"] for s in d["sessions"]], ["t0", "t1", "t2"])

        m = self._faults_measure(d)
        self.assertEqual(m["category"], "letra")
        rows = {r["id"]: r for r in m["animals"]}
        self.assertEqual(set(rows), set(self.CTRL + self.TREAT))
        b1 = rows["B1"]
        self.assertEqual(b1["group"], "Treat")
        self.assertAlmostEqual(b1["values"]["t0"], self.faults[("B1", "t0")])
        self.assertAlmostEqual(b1["delta"], round(self.faults[("B1", "t2")] - self.faults[("B1", "t0")], 4))
        self.assertAlmostEqual(b1["pct"], round(100.0 * b1["delta"] / self.faults[("B1", "t0")], 2), places=1)
        self.assertIsNone(rows["B4"]["values"]["t1"])  # gap stays a gap in the line chart

        self.assertEqual(m["summary"]["Treat"]["t1"]["n"], 3)
        self.assertEqual(m["summary"]["Ctrl"]["t1"]["n"], 4)
        self.assertLess(m["delta_summary"]["Treat"]["mean"], 0)
        self.assertLess(m["delta_summary"]["Treat"]["pct_mean"], 0)

        if sc_stats is not None:
            self.assertEqual(set(m["between_tests"]), {"t0", "t1", "t2"})
            self.assertLess(m["between_tests"]["t2"]["p_value"], 0.05)
            self.assertIn("q_FDR", m["between_tests"]["t2"])
            self.assertLess(m["change_tests"]["Treat"]["p_value"], 0.01)
            self.assertEqual(m["change_tests"]["Treat"]["n"], 4)
            self.assertIsNotNone(m["delta_between_test"])

        ov = [r for r in d["overview_rows"] if r["measure_id"] == "Mancs_Labhiba_Db"]
        self.assertEqual([r["group"] for r in ov], ["Ctrl", "Treat"])
        self.assertEqual((ov[1]["baseline_n"], ov[1]["compare_n"]), (4, 4))

    def test_change_pct_matches_delta_on_same_animals(self) -> None:
        d = exp.explore(self.p, stat_test="parametric")
        for m in d["measures"]:
            for g, ds in m["delta_summary"].items():
                if ds.get("mean") is None or ds.get("pct_mean") is None:
                    continue
                self.assertEqual(ds["mean"] > 0, ds["pct_mean"] > 0, (m["id"], g))
        m = self._faults_measure(d)
        rows = [r for r in m["animals"] if r["group"] == "Treat" and r["delta"] is not None]
        mb = sum(r["values"]["t0"] for r in rows) / len(rows)
        md = sum(r["delta"] for r in rows) / len(rows)
        self.assertAlmostEqual(m["delta_summary"]["Treat"]["pct_mean"], 100 * md / mb, places=1)
        self.assertEqual(m["delta_summary"]["Treat"]["pct_individual_n"], len(rows))

    def test_explore_leaves_out_small_groups_and_says_so(self) -> None:
        if sc_stats is None:
            self.skipTest("scipy not installed")
        d = exp.explore(self.p, stat_test="parametric", min_group_n=5)  # both groups have only 4 animals
        m = self._faults_measure(d)
        bt = m["between_tests"]["t2"]
        self.assertIsNone(bt["p_value"])
        self.assertEqual(set(bt["excluded"]), {"Ctrl", "Treat"})
        self.assertTrue(all(ct.get("skipped") for ct in m["change_tests"].values()))
        ov = [r for r in d["overview_rows"] if r["measure_id"] == "Mancs_Labhiba_Db"]
        self.assertIn("kevés adat", ov[0]["between_reason"])
        self.assertEqual(d["min_group_n"], 5)
        self.assertFalse(d["baseline_missing"])
        # the default minimum (3) lets the same project through
        ok = exp.explore(self.p, stat_test="parametric")
        self.assertIsNotNone(self._faults_measure(ok)["between_tests"]["t2"]["p_value"])

    def test_mixed_model_time_by_group(self) -> None:
        try:
            import statsmodels  # noqa: F401, PLC0415
        except ImportError:
            self.skipTest("statsmodels not installed")
        from mousekinetics.modules.stats import factorial  # noqa: PLC0415

        res = factorial.fit(self.p, ["Csoport"])
        self.assertTrue(res["ready"])
        m = next(x for x in res["measures"] if x["measure_id"] == "Mancs_Labhiba_Db")
        terms = {t["term"]: t for t in m["terms"]}
        self.assertIn("time × Csoport", terms)
        self.assertLess(terms["time × Csoport"]["p_value"], 0.01)  # the treated group falls, the other does not
        self.assertIn("q_FDR", terms["time × Csoport"])
        self.assertEqual(m["n_animals"], 8)

    def test_mixed_model_needs_a_factor(self) -> None:
        from mousekinetics.modules.stats import factorial  # noqa: PLC0415

        self.assertEqual(factorial.fit(self.p, [])["reason"], "no_factor")

    def test_stars_follow_fdr_q_not_raw_p(self) -> None:
        # one test with p=0.011 among many others: q is far above 0.05
        bucket = [{"p_value": 0.011}] + [{"p_value": 0.2 + i * 0.005} for i in range(30)]
        exp.apply_fdr(bucket)
        first = bucket[0]
        self.assertGreater(first["q_FDR"], 0.05)
        self.assertEqual(first["sig"], "ns")
        self.assertEqual(first["sig_p"], "*")

    def test_null_measures_give_no_fdr_hits(self) -> None:
        import random
        rnd = random.Random(7)
        hits = 0
        for _ in range(20):
            bucket = [{"p_value": rnd.random()} for _ in range(100)]
            exp.apply_fdr(bucket)
            hits += sum(1 for b in bucket if b["q_FDR"] < 0.05)
        self.assertLessEqual(hits, 2)

    def test_group_change_pct_edge_cases(self) -> None:
        # per-animal percentages can disagree in sign with the mean difference
        self.assertEqual(exp.group_change_pct([4.0, -1.0], [1.0, 10.0]), round(100 * 1.5 / 5.5, 2))
        self.assertIsNone(exp.group_change_pct([0.5, 0.0], [0.0, 0.0]))  # zero baseline -> blank
        self.assertIsNone(exp.group_change_pct([], []))

    def test_custom_baseline_and_compare(self) -> None:
        d = exp.explore(self.p, baseline="t1", compare="t2")
        self.assertEqual((d["baseline"], d["compare"]), ("t1", "t2"))
        rows = {r["id"]: r for r in self._faults_measure(d)["animals"]}
        self.assertIsNone(rows["B4"]["delta"])  # no t1 value
        self.assertAlmostEqual(rows["A1"]["delta"], round(self.faults[("A1", "t2")] - self.faults[("A1", "t1")], 4))

        bad = exp.explore(self.p, baseline="nincs", compare="nincs")
        self.assertEqual((bad["baseline"], bad["compare"]), ("t0", "t2"))

    def test_same_session_has_no_change(self) -> None:
        d = exp.explore(self.p, baseline="t1", compare="t1")
        m = self._faults_measure(d)
        self.assertTrue(all(r["delta"] is None for r in m["animals"]))
        self.assertEqual(m["change_tests"], {})
        self.assertIsNone(m["delta_between_test"])

    def test_unknown_group_column_falls_back(self) -> None:
        d = exp.explore(self.p, group_col="Nincs")
        self.assertEqual(d["group_col"], "Csoport")
        self.assertEqual(d["groups"], ["Ctrl", "Treat"])

    def test_explore_csv(self) -> None:
        d = exp.explore(self.p, stat_test="parametric")
        rows = list(csv.reader(exp.explore_csv(d).splitlines(), delimiter=";"))
        hdr = rows[0]
        self.assertEqual(hdr[:4], ["Category", "Measure", "Unit", "Group"])
        self.assertEqual(len(rows) - 1, len(d["overview_rows"]))
        recs = [dict(zip(hdr, r, strict=True)) for r in rows[1:]]
        treat = next(r for r in recs if r["Group"] == "Treat" and r["Category"] == "letra" and r["Measure"] == "Foot faults per run")
        self.assertEqual((treat["Baseline_Session"], treat["Compare_Session"]), ("t0", "t2"))
        self.assertNotEqual(treat["Delta_Mean"], "")
        # None values are written as empty cells, never "None"
        self.assertFalse(any("None" in r for r in rows))

        empty = exp.explore_csv({"overview_rows": []})
        self.assertEqual(len(empty.splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
