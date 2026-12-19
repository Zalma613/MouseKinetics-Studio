"""Tests for MouseKinetics Studio v0.1 (project, naming, ID cards, ArUco sheet, API)."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

os.environ.setdefault("MKS_BACKUP_OFF", "1")  # no backup timer writing into the real Documents folder

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mousekinetics import __version__  # noqa: E402
from mousekinetics.core.animals import parse_animals, template_rows  # noqa: E402
from mousekinetics.core.naming import RecordingName, clean_part, parse_filename  # noqa: E402
from mousekinetics.core.project import create_project, open_project  # noqa: E402
from mousekinetics.modules.prep import aruco_sheet, qr_cards  # noqa: E402


def _render_pdf_page(pdf: bytes, dpi: int = 150) -> np.ndarray | None:
    """First page as a grey image (needs pdftoppm or PyMuPDF; None when neither is available)."""
    try:
        import fitz  # noqa: PLC0415

        doc = fitz.open(stream=pdf, filetype="pdf")
        pix = doc[0].get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
        return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width).copy()
    except ImportError:
        pass
    exe = shutil.which("pdftoppm")
    if not exe:
        return None
    import subprocess  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "p.pdf"
        src.write_bytes(pdf)
        subprocess.run([exe, "-r", str(dpi), "-gray", "-png", "-f", "1", "-l", "1", str(src), str(Path(tmp) / "o")], check=True)
        out = sorted(Path(tmp).glob("o*.png"))
        return cv2.imread(str(out[0]), cv2.IMREAD_GRAYSCALE) if out else None


class TestNaming(unittest.TestCase):
    def test_roundtrip(self) -> None:
        n = RecordingName("K3", "létra", "5. hét", "B14", 2, "mov")
        self.assertEqual(n.filename(), "K3_letra_5-het_B14_p2.mov")
        back = parse_filename("/x/y/" + n.filename())
        self.assertEqual((back.round, back.test, back.time, back.animal, back.trial), ("K3", "letra", "5-het", "B14", 2))
        self.assertIsNone(parse_filename("valami video.MOV"))
        self.assertEqual(clean_part("  a/b  c "), "a-b-c")
        with self.assertRaises(ValueError):
            RecordingName("K3", "", "t0", "A1").filename()


class TestAnimalsAndProject(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_parse_and_duplicates(self) -> None:
        cols, rows = parse_animals("Egyed_ID;Csoport;Bevon\nA1;A;igen\nA2;A;nem\n")
        self.assertEqual(cols, ["Egyed_ID", "Csoport", "Bevon"])
        self.assertEqual(len(rows), 2)
        with self.assertRaises(ValueError):
            parse_animals("Egyed_ID;Csoport\nA1;A\na1;B\n")
        with self.assertRaises(ValueError):
            parse_animals("ID;Csoport\n1;A\n")
        self.assertEqual(len(template_rows(3, 4)), 12)

    def test_create_and_open(self) -> None:
        sessions = [{"name": "Kiindulás", "date": "2027-01-12"}, {"name": "2. hét", "date": "2027-01-26"}]
        p = create_project(self.tmp / "proj", "Teszt projekt", "EXP9", ["létra"], sessions)
        self.assertTrue((p.folder / "allatok.csv").is_file())
        q = open_project(self.tmp / "proj")
        self.assertEqual((q.name, q.code, q.tests), ("Teszt projekt", "EXP9", ["letra"]))
        self.assertEqual([s.key for s in q.sessions], ["Kiindulas", "2-het"])
        self.assertEqual(q.session("2. hét").date, "2027-01-26")
        cols, rows = q.animals()
        self.assertEqual(rows, [])  # a new project starts with an empty animal table
        self.assertIn("Egyed_ID", cols)
        with self.assertRaises(FileExistsError):
            create_project(self.tmp / "proj", "Megint")
        with self.assertRaises(FileNotFoundError):
            open_project(self.tmp)

    def test_settings_validation(self) -> None:
        with self.assertRaises(ValueError):
            create_project(self.tmp / "a", "X", "EXP1", ["letra"], [{"name": "t0", "date": "2027-13-40"}])
        with self.assertRaises(ValueError):
            create_project(self.tmp / "b", "X", "EXP1", ["letra"], [{"name": "Első"}, {"name": "elso"}])
        with self.assertRaises(ValueError):
            create_project(self.tmp / "c", "X", "", ["letra"], [{"name": "t0"}])
        with self.assertRaises(ValueError):
            create_project(self.tmp / "d", "X", "EXP1", [], [{"name": "t0"}])
        self.assertFalse((self.tmp / "a").exists())  # nothing written for an invalid project

    def test_legacy_project_file(self) -> None:
        (self.tmp / "old").mkdir()
        (self.tmp / "old" / "mousekinetics_project.json").write_text(
            '{"name": "Régi", "round_code": "K1", "tests": ["letra"], "timepoints": ["t0", "t1"]}', encoding="utf-8")
        q = open_project(self.tmp / "old")
        self.assertEqual((q.code, [s.name for s in q.sessions]), ("K1", ["t0", "t1"]))


class TestPrep(unittest.TestCase):
    def test_payload_roundtrip(self) -> None:
        c = qr_cards.Card("B14", "Csop-B", "letra", "t1", "K3", "2027-01-12")
        self.assertEqual(qr_cards.parse_card_payload(qr_cards.card_payload(c)), c)
        self.assertIsNone(qr_cards.parse_card_payload("valami más"))

    def test_id_card_qr_is_readable_from_the_printed_page(self) -> None:
        cards = [qr_cards.Card(f"A{i}", "Csop-A", "letra", "t0", "K1", "2027-01-05") for i in range(1, 4)]
        pdf = qr_cards.id_cards_pdf(cards)
        self.assertTrue(pdf.startswith(b"%PDF"))
        page = _render_pdf_page(pdf)
        if page is None:
            self.skipTest("nincs PDF-renderelő (pdftoppm / PyMuPDF)")
        h, w = page.shape
        crop = page[: int(h * 72 / 297), : w // 3]  # first compact card: top-left 60x42 mm slot
        text, _, _ = cv2.QRCodeDetector().detectAndDecode(cv2.cvtColor(crop, cv2.COLOR_GRAY2BGR))
        self.assertEqual(qr_cards.parse_card_payload(text), cards[0])
        pdf_large = qr_cards.id_cards_pdf(cards, size="large")
        self.assertTrue(pdf_large.startswith(b"%PDF"))

    def test_card_preview_qr_matches_payload(self) -> None:
        c = qr_cards.Card("B7", "Csop-B", "hotpad", "t1", "K2", "2027-02-01")
        svg = qr_cards.card_svg(c)
        n = len(qr_cards.qr_matrix(qr_cards.card_payload(c)))
        dark = sum(sum(row) for row in qr_cards.qr_matrix(qr_cards.card_payload(c)))
        self.assertEqual(svg.count("<rect ") - 1, dark)  # one white background + one rect per dark module
        self.assertGreater(n, 20)

    def test_empty_cards_rejected(self) -> None:
        with self.assertRaises(ValueError):
            qr_cards.id_cards_pdf([])

    def test_aruco_markers_are_detected_with_their_ids(self) -> None:
        det = cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50), cv2.aruco.DetectorParameters())
        for mid in (0, 5, 13):
            img = aruco_sheet.marker_image("DICT_4X4_50", mid)
            _, ids, _ = det.detectMarkers(img)
            self.assertIsNotNone(ids)
            self.assertEqual(int(ids.ravel()[0]), mid)

    def test_aruco_sheet_exact_size(self) -> None:
        pdf = aruco_sheet.aruco_sheet_pdf([0, 1, 2], size_mm=30.0)
        page = _render_pdf_page(pdf, dpi=254)  # 10 px / mm
        if page is None:
            self.skipTest("nincs PDF-renderelő (pdftoppm / PyMuPDF)")
        det = cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50), cv2.aruco.DetectorParameters())
        corners, ids, _ = det.detectMarkers(page)
        self.assertEqual(sorted(int(i) for i in ids.ravel()), [0, 1, 2])
        side_px = np.mean([np.linalg.norm(c[0][0] - c[0][1]) for c in corners])
        self.assertAlmostEqual(side_px / 10.0, 30.0, delta=0.6)

    def test_aruco_bad_input(self) -> None:
        pdf_small = aruco_sheet.aruco_sheet_pdf(
            [0, 1, 2, 3, 4, 5],
            size_mm=10.0,
            title="Very long custom ArUco calibration sheet title that must fit cleanly inside A4 width",
        )
        self.assertTrue(pdf_small.startswith(b"%PDF"))
        with self.assertRaises(ValueError):
            aruco_sheet.aruco_sheet_pdf([60], "DICT_4X4_50")
        with self.assertRaises(ValueError):
            aruco_sheet.aruco_sheet_pdf([0], size_mm=5)


class TestCalibration(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import json  # noqa: PLC0415

        from mousekinetics.modules.calib import calibrate as C  # noqa: PLC0415
        sys.path.insert(0, str(ROOT / "tests"))
        import synthetic  # noqa: PLC0415

        cls.C, cls.syn = C, synthetic
        cls.tmp = Path(tempfile.mkdtemp(prefix="mks_cal_"))
        model = json.loads((ROOT / "mousekinetics" / "assets" / "ladder_model_default.json").read_text(encoding="utf-8"))
        cls.setup_ = C.LadderSetup.default(C.validate_model(model))
        cls.card = qr_cards.Card("B14", "Kezelt", "letra", "Kiindulas", "EXP3", "2027-01-12")
        cls.video = str(cls.tmp / "rec.avi")
        cls.moved = str(cls.tmp / "moved.avi")
        synthetic.make_video(cls.video, cls.setup_, card=cls.card)
        synthetic.make_video(cls.moved, cls.setup_, shift_after_s=1.5)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_fit_recovers_the_ladder(self) -> None:
        C = self.C
        frame, _ = C.read_frame(Path(self.video), 1.5)
        fit = C.fit_frame(frame, self.setup_)
        self.assertTrue(fit.ok, fit.message)
        self.assertEqual(fit.used_ids, [0, 1, 2, 3, 4, 5])
        self.assertLess(fit.rms_mm, 0.5)
        rungs = np.array([[r["x_mm"], 0.0] for r in self.setup_.model["rungs"]])
        err = np.linalg.norm(C.project(fit.H_mm_to_img, rungs) - C.project(self.syn.true_homography(), rungs), axis=1)
        self.assertLess(err.max(), 2.0)  # px

    def test_camera_motion_segments(self) -> None:
        from mousekinetics.modules.analysis import ladder_calibrated as lc  # noqa: PLC0415
        from mousekinetics.modules.review import kinematics  # noqa: PLC0415

        C = self.C
        self.assertEqual(C.fit_segments(Path(self.video), self.setup_), [])  # a still camera needs one homography
        segs = C.fit_segments(Path(self.moved), self.setup_)
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[0]["t0"], 0.0)
        self.assertAlmostEqual(segs[1]["t0"], 1.5, delta=0.15)  # found by halving between the probes
        # the same image point is a different ladder point before and after the move: 15 px ~ 7 mm along the ladder
        cal = {"H_img_to_mm": segs[0]["H_img_to_mm"], "segments": segs}
        px = C.project(np.asarray(segs[0]["H_mm_to_img"]), np.array([[265.0, 0.0]]))[0]
        a = kinematics.project_point(float(px[0]), float(px[1]), 0, cal, t=0.5)
        b = kinematics.project_point(float(px[0]), float(px[1]), 0, cal, t=2.5)
        self.assertAlmostEqual(a[0], 265.0, delta=1.0)
        self.assertGreater(abs(b[0] - a[0]), 4.0)
        # after the move, the moved point maps back to the same ladder point
        px2 = C.project(np.asarray(segs[1]["H_mm_to_img"]), np.array([[265.0, 0.0]]))[0]
        b2 = kinematics.project_point(float(px2[0]), float(px2[1]), 0, cal, t=2.5)
        self.assertAlmostEqual(b2[0], 265.0, delta=1.0)
        self.assertIs(lc.H_at(cal, 2.0), segs[1]["H_img_to_mm"])
        self.assertIs(lc.H_at(cal, None), cal["H_img_to_mm"])
        self.assertIs(C.homography_at(cal, 0.2), segs[0]["H_img_to_mm"])
        # the analysis gets the pieces with the video's calibration
        from mousekinetics.core.project import create_project  # noqa: PLC0415
        from mousekinetics.modules.analysis import calib_link  # noqa: PLC0415

        p = create_project(self.tmp / "pseg", "Kal", "EXP3", ["letra"], [{"name": "Kiindulás"}])
        logs: list[str] = []
        cals = calib_link.resolve(p, self.setup_, "Kiindulas", {"m.avi": Path(self.moved), "r.avi": Path(self.video)},
                                  p.folder / "kalibracio", log=logs.append)
        self.assertEqual(len(cals["m.avi"]["segments"]), 2)
        self.assertNotIn("segments", cals["r.avi"])
        self.assertTrue(any("a kamera elmozdult" in m for m in logs))

    def test_multi_frame_fit_and_held_out_check(self) -> None:
        import dataclasses  # noqa: PLC0415

        C = self.C
        frames, idx = C.read_frames(Path(self.video), 1.5)
        self.assertEqual(len(frames), 15)
        fit = C.fit_frames(frames, self.setup_)
        self.assertTrue(fit.ok, fit.message)
        self.assertEqual(fit.frames_used, 15)
        self.assertGreaterEqual(fit.check_markers, 1)  # the middle markers are predicted from the end ones
        self.assertLess(fit.check_rms_mm, 1.0)
        self.assertEqual(fit.summary()["check_markers"], fit.check_markers)
        # a marker measured 8 mm off is caught by the held-out check too
        mid = sorted(self.setup_.markers, key=lambda m: m.x_mm)[2]
        bad = C.LadderSetup(markers=[dataclasses.replace(m, x_mm=m.x_mm + 8.0) if m.id == mid.id else m for m in self.setup_.markers],
                            model=self.setup_.model)
        bfit = C.fit_frames(frames, bad)
        self.assertGreater(bfit.check_max_mm, 6.0)
        from mousekinetics.modules.review import review as rev  # noqa: PLC0415

        self.assertAlmostEqual(rev._video_fps(Path(self.video)), C.video_info(Path(self.video))["fps"], places=2)
        self.assertIsNone(rev._video_fps(None))

    def test_too_few_markers(self) -> None:
        C = self.C
        frame, _ = C.read_frame(Path(self.video), 1.5)
        only_one = C.LadderSetup(markers=[m for m in self.setup_.markers if m.id == 0], model=self.setup_.model)
        fit = C.fit_frame(frame, only_one)
        self.assertFalse(fit.ok)
        self.assertEqual(fit.unknown_ids, [1, 2, 3, 4, 5])

    def test_id_card_and_drift(self) -> None:
        C = self.C
        scan = C.scan_id_card(Path(self.video), seconds=2.0)
        self.assertTrue(scan["found"])
        self.assertEqual(scan["card"]["animal"], "B14")
        frame, _ = C.read_frame(Path(self.video), 0.5)
        fit = C.fit_frame(frame, self.setup_)
        self.assertFalse(C.check_drift(Path(self.video), self.setup_, fit, samples=5)["moved"])
        frame, _ = C.read_frame(Path(self.moved), 0.5)
        fit = C.fit_frame(frame, self.setup_)
        self.assertTrue(C.check_drift(Path(self.moved), self.setup_, fit, samples=5)["moved"])

    def test_api_flow(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        client = TestClient(app_mod.app)
        app_mod._STATE["project"] = None
        r = client.post("/api/project/create", json={"folder": str(self.tmp / "p"), "name": "Kal", "code": "EXP3",
                                                     "tests": ["letra"], "sessions": [{"name": "Kiindulás"}]})
        self.assertEqual(r.status_code, 200, r.text)
        cfg = client.get("/api/calib").json()
        self.assertEqual(cfg["model"]["rung_count"], 30)
        self.assertEqual(len(cfg["setup"]["markers"]), 6)
        v = client.post("/api/calib/video", json={"path": self.video}).json()
        self.assertTrue(v["id_card"]["found"])
        d = client.post("/api/calib/detect", json={"path": self.video, "t_s": 1.5}).json()
        self.assertTrue(d["fit"]["ok"])
        img = client.get("/api/calib/frame.jpg", params={"path": self.video, "t_s": 1.5})
        self.assertEqual(img.headers["content-type"], "image/jpeg")
        s = client.post("/api/calib/save", json={"path": self.video, "t_s": 1.5}).json()
        self.assertEqual(s["file"], "rec.json")
        self.assertFalse(s["drift"]["moved"])
        self.assertEqual(len(client.get("/api/calib").json()["saved"]), 1)
        bad = client.put("/api/calib/setup", json={"markers": [{"id": 0, "x_mm": 0, "y_mm": 0}]})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(client.post("/api/calib/video", json={"path": str(self.tmp / "nincs.mov")}).status_code, 400)
        model_path = self.tmp / "m.json"
        model_path.write_text('{"metadata": {"name": "M", "length_mm": 300}, "rungs": [{"x_mm": 10}, {"x_mm": 30}]}', encoding="utf-8")
        self.assertEqual(client.post("/api/calib/model", json={"path": str(model_path)}).json()["model"]["rung_count"], 2)
        with mock.patch("mousekinetics.core.dialogs.choose", return_value="/x/y"):
            self.assertEqual(client.post("/api/dialog", json={"kind": "folder"}).json()["path"], "/x/y")


    def test_analysis_uses_the_markers(self) -> None:
        """Each ladder video gets its own homography; faults and path come out in mm and by rung."""
        import csv  # noqa: PLC0415
        import json  # noqa: PLC0415

        from mousekinetics.core.project import create_project  # noqa: PLC0415
        from mousekinetics.modules.analysis import calib_link  # noqa: PLC0415
        from mousekinetics.modules.analysis import ladder_calibrated as lc  # noqa: PLC0415

        C = self.C
        p = create_project(self.tmp / "pc", "Kal", "EXP3", ["letra"], [{"name": "Kiindulás"}])
        cals = calib_link.resolve(p, self.setup_, "Kiindulas", {"B14_p1.avi": Path(self.video)}, p.folder / "kalibracio")
        c = cals["B14_p1.avi"]
        self.assertEqual(c["source"], "a videó saját markerei")
        self.assertEqual(len(cals["_rungs"]), 30)
        # the gates of the model land where the true homography puts them
        start, end = calib_link.gates_mm(self.setup_.model)
        true = C.project(self.syn.true_homography(),
                         np.array([[start, 0.0], [end, 0.0]]))
        lg, rg = lc.gates_px(c)
        self.assertLess(abs(lg - min(true[:, 0])), 2.0)
        self.assertLess(abs(rg - max(true[:, 0])), 2.0)
        # a video without markers falls back to a saved calibration of the same frame size
        blank = str(self.tmp / "blank.avi")
        w = cv2.VideoWriter(blank, cv2.VideoWriter_fourcc(*"MJPG"), 25, (int(C.video_info(Path(self.video))["width"]),
                                                                          int(C.video_info(Path(self.video))["height"])))
        for _ in range(30):
            w.write(np.full((int(C.video_info(Path(self.video))["height"]), int(C.video_info(Path(self.video))["width"]), 3), 200, np.uint8))
        w.release()
        self.assertEqual(calib_link.resolve(p, self.setup_, "Kiindulas", {"x.avi": Path(blank)}, p.folder / "kalibracio"), {})
        frame, idx = C.read_frame(Path(self.video), 1.5)
        C.save_calibration(p.folder / "kalibracio", C.video_info(Path(self.video)), 1.5, idx, C.fit_frame(frame, self.setup_),
                           self.setup_, {"moved": False}, self.card)
        fb = calib_link.resolve(p, self.setup_, "Kiindulas", {"x.avi": Path(blank)}, p.folder / "kalibracio")
        self.assertTrue(fb["x.avi"]["source"].startswith("mentett kalibráció"))
        # positions: a fault drawn at rung 10 is reported at rung 10, within a mm
        rung10 = next(r for r in self.setup_.model["rungs"] if r["id"] == 10)
        px = C.project(np.array(c["H_mm_to_img"]), np.array([[rung10["x_mm"] + 0.5, 8.0]]))[0]
        out = self.tmp / "res"
        out.mkdir(exist_ok=True)
        res = {"output_dir": str(out), "safe_id": "B14", "animal_id": "B14", "video_name": "B14_p1.avi",
               "runs": [{"run_num": 1, "start_time": 1.0, "end_time": 4.0, "trajectory": [(px[0], px[1] - 30, 2.0)],
                         "dips": [{"x": px[0], "y": px[1], "sec": 2.5, "dlc_code": "PAW", "dlc_part": "Mancs", "dip_depth": 9}]}]}
        sys.path.insert(0, str(ROOT / "mousekinetics" / "engine"))
        from moving_camera_engine import write_moving_fault_timestamps_csv  # noqa: PLC0415

        lc.write_positions(res, c, cals["_rungs"], write_moving_fault_timestamps_csv)
        with open(out / "egyed_B14_letra_hibak.csv", encoding="utf-8-sig") as fh:
            rows = list(csv.DictReader(fh, delimiter=";"))
        fault = next(r for r in rows if r["Esemeny"] == "HIBA")
        self.assertEqual(fault["Letrafok_ID"], "10")
        self.assertLess(abs(float(fault["Pozicio_mm"]) - (rung10["x_mm"] + 0.5)), 1.0)
        self.assertTrue((out / "egyed_B14_palya.csv").is_file())
        self.assertIn("H_img_to_mm", json.loads((out / "egyed_B14_kalibracio.json").read_text(encoding="utf-8")))
        from mousekinetics.modules.review import review  # noqa: PLC0415

        ev = review.load_events(out)["events"]
        self.assertEqual((ev[0]["rung"], ev[0]["code"]), (10, "PAW"))


class TestLauncher(unittest.TestCase):
    def test_free_port_and_wait(self) -> None:
        import socket  # noqa: PLC0415

        from mousekinetics import launcher  # noqa: PLC0415

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen(16)
            busy = s.getsockname()[1]
            self.assertTrue(launcher.wait_for_server(busy, timeout_s=1.0))
            self.assertNotEqual(launcher.free_port(busy), busy)

    def test_launcher_strings_and_font_picker(self) -> None:
        from mousekinetics import launcher  # noqa: PLC0415

        self.assertEqual(set(launcher._STRINGS["en"]), set(launcher._STRINGS["hu"]))
        self.assertIn("browser", launcher._STRINGS["en"]["running"].lower())
        self.assertEqual(
            launcher._choose_font_family(["Arial", "Segoe UI", "Consolas"], launcher._SANS_CANDIDATES, "TkDefaultFont"),
            "Segoe UI",
        )
        self.assertEqual(
            launcher._choose_font_family([".AppleSystemUIFont", "Menlo"], launcher._MONO_CANDIDATES, "TkFixedFont"),
            "Menlo",
        )
        self.assertEqual(
            launcher._choose_font_family(["Unrelated"], launcher._SANS_CANDIDATES, "TkDefaultFont"),
            "TkDefaultFont",
        )

    def test_lan_helpers_and_qr(self) -> None:
        from mousekinetics import launcher  # noqa: PLC0415

        self.assertEqual(launcher._ServerController(8010, lan=False).host, "127.0.0.1")
        self.assertEqual(launcher._ServerController(8010, lan=True).host, "0.0.0.0")
        mat = launcher.qr_matrix_for_url("http://192.168.1.5:8010/")
        self.assertGreater(len(mat), 15)
        self.assertEqual(len(mat), len(mat[0]))
        ip = launcher.detect_lan_ip()
        self.assertIsInstance(ip, str)
        self.assertFalse(ip.startswith("127."))

    def test_network_qr_svg_endpoint(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        with mock.patch("mousekinetics.launcher.detect_lan_ip", return_value="192.168.1.42"):
            res = TestClient(app_mod.app).get("/api/network/qr.svg")
        self.assertEqual(res.status_code, 200)
        self.assertIn("image/svg+xml", res.headers.get("content-type", ""))
        self.assertEqual(res.headers.get("cache-control"), "no-store")
        self.assertIn("viewBox=", res.text)
        self.assertIn("<path", res.text)


class TestApi(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        self.app_mod = app_mod
        self.client = TestClient(app_mod.app)
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_api_"))
        app_mod._STATE["project"] = None

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_flow(self) -> None:
        h = self.client.get("/api/health").json()
        self.assertEqual(h["version"], __version__)
        self.assertIn("letra", h["aruco_presets"])
        self.assertEqual(self.client.post("/api/prep/idcards.pdf", json={"test": "letra", "session": "t0"}).status_code, 409)
        r = self.client.post("/api/project/create", json={
            "folder": str(self.tmp / "k"), "name": "Próba", "code": "EXP2", "tests": ["létra"],
            "sessions": [{"name": "Kiindulás", "date": "2027-01-12"}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["tests"], ["letra"])
        self.assertEqual(r.json()["sessions"][0]["key"], "Kiindulas")
        self.assertEqual(r.json()["animals"], [])
        bad = self.client.post("/api/project/create", json={"folder": str(self.tmp / "z"), "name": "", "code": "X",
                                                            "tests": ["letra"], "sessions": [{"name": "t0"}]})
        self.assertEqual(bad.status_code, 400)
        r = self.client.put("/api/project/animals", json={"csv_text": "Egyed_ID\tCsoport\tBevon\nX1\tX\tigen\nX2\tX\tnem\n"})
        self.assertEqual(r.json()["included"], 1)  # tab-separated paste from a spreadsheet works
        r = self.client.post("/api/prep/idcards.pdf", json={"test": "letra", "session": "Kiindulás"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertIn("Kiindulas", r.headers["content-disposition"])
        self.assertEqual(self.client.post("/api/prep/idcards.pdf", json={"test": "letra", "session": "nincs"}).status_code, 400)
        r = self.client.post("/api/prep/idcards.pdf", json={"test": "letra", "session": "Kiindulas", "animals": ["X2"]})
        self.assertEqual(r.status_code, 400)  # excluded animal -> no card
        r = self.client.put("/api/project/settings", json={"name": "Próba 2", "code": "EXP2", "tests": ["letra", "hotpad"],
                                                           "sessions": [{"name": "Kiindulás", "date": "2027-01-12"},
                                                                        {"name": "Záró", "date": "2027-02-20"}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(r.json()["sessions"]), 2)
        r = self.client.post("/api/prep/aruco.pdf", json={"preset": "hotpad"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.post("/api/prep/aruco.pdf", json={}).status_code, 400)
        r = self.client.post("/api/prep/filename", json={"test": "letra", "session": "Zaro", "animal": "X1"})
        self.assertEqual(r.json()["filename"], "EXP2_letra_Zaro_X1_p1.MOV")
        self.assertEqual(self.client.get("/api/templates/animals.csv").status_code, 200)
        self.assertEqual(self.client.get("/").status_code, 200)
        home_html = self.client.get("/").text
        self.assertIn("pwaInstallBanner", home_html)
        self.assertIn("dlgPwaGuide", home_html)
        # every UI file URL carries the version, and the browser revalidates, so an update never mixes old and new files
        self.assertIn(f'href="/static/styles.css?v={__version__}"', home_html)
        self.assertIn(f'src="/static/js/main.js?v={__version__}"', home_html)
        self.assertEqual(self.client.get("/").headers["cache-control"], "no-cache")
        self.assertEqual(self.client.get("/static/styles.css").headers["cache-control"], "no-cache")
        svg = self.client.get("/api/prep/card-preview.svg", params={"animal": "X1", "group": "X", "test": "letra", "session": "Zaro"})
        self.assertEqual(svg.headers["content-type"], "image/svg+xml")
        self.assertIn(">X1<", svg.text)
        self.assertIn("2027-02-20", svg.text)
        self.assertEqual(self.client.get("/api/prep/aruco-preview.svg", params={"marker_id": 3}).status_code, 200)
        self.assertEqual(self.client.get("/api/prep/aruco-preview.svg", params={"marker_id": 99}).status_code, 400)
        self.assertEqual(self.client.get("/static/fonts/fonts.css").status_code, 200)
        self.assertEqual(self.client.get("/brand/mousekinetics_logo_dark.svg").status_code, 200)
        self.assertEqual(self.client.get("/favicon.ico").status_code, 200)
        net = self.client.get("/api/network/info")
        self.assertEqual(net.status_code, 200)
        self.assertIn("local_url", net.json())
        qr = self.client.get("/api/network/qr.svg")
        self.assertEqual(qr.status_code, 200)
        self.assertIn("<svg", qr.text)
        mf = self.client.get("/manifest.webmanifest")
        self.assertEqual(mf.status_code, 200)
        self.assertEqual(mf.json()["display"], "standalone")
        sw = self.client.get("/sw.js")
        self.assertEqual(sw.status_code, 200)
        self.assertIn("fetch", sw.text)


if __name__ == "__main__":
    unittest.main()


class TestRecording(unittest.TestCase):
    """QR-triggered recording: the state machine step by step, then the threads with a synthetic camera."""

    def setUp(self) -> None:
        from mousekinetics.modules.record import recorder  # noqa: PLC0415

        self.rec = recorder
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_rec_"))
        card = lambda a, code="EXP3": qr_cards.card_payload(qr_cards.Card(a, "K", "letra", "t0", code, "2027-01-12"))  # noqa: E731
        self.pA, self.pB, self.pX = card("A1"), card("A2"), card("Z9", "MAS")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _recorder(self):
        r = self.rec.Recorder(self.rec.RecSettings("EXP3", self.tmp, min_seconds=2.0, card_absent_s=1.0),
                              lambda s: self.tmp / "felvetelek" / s)
        r.latest = np.zeros((120, 160, 3), np.uint8)
        r.watching = True
        return r

    def test_state_machine(self) -> None:
        r = self._recorder()
        r.on_card(self.pA, 0.0)
        self.assertIsNone(r.active)  # one sighting is not enough
        r.on_card(self.pA, 0.1)
        self.assertEqual(r.active.rec.file, str(Path("felvetelek/t0/EXP3_letra_t0_A1_p1.mp4")))
        r.on_card(self.pA, 0.5)  # card still in view: keeps recording
        r.on_card(None, 1.0)
        r.on_card(None, 2.5)  # card gone long enough
        r.on_card(self.pA, 3.0)
        self.assertIsNone(r.active)
        self.assertEqual(r.history[0].stop_reason, "a kártya újra megjelent")
        r.on_card(self.pA, 3.1)
        r.on_card(self.pA, 3.2)
        self.assertIsNone(r.active)  # the stopping card does not restart until it leaves the view
        r.on_card(None, 4.5)
        r.on_card(self.pB, 4.6)
        r.on_card(self.pB, 4.7)
        self.assertEqual(r.active.rec.animal, "A2")
        r.on_card(self.pA, 5.0)
        r.on_card(self.pA, 5.1)  # another animal's card: next recording at once
        self.assertEqual(r.active.rec.file, str(Path("felvetelek/t0/EXP3_letra_t0_A1_p2.mp4")))
        self.assertEqual(r.history[0].stop_reason, "új kártya: következő állat")
        r.on_card(self.pX, 6.0)
        r.on_card(self.pX, 6.1)
        self.assertEqual(r.active.rec.animal, "A1")  # other project's card ignored
        self.assertIn("másik projekt", r.warning)
        r.stop_recording()
        log = (self.tmp / self.rec.LOG_FILE).read_text(encoding="utf-8-sig").splitlines()
        self.assertEqual(len(log), 4)
        self.assertTrue(log[0].startswith("Fajl;Egyed_ID"))

    def test_unknown_and_dead_animals(self) -> None:
        table = {"A1": {"exists": True, "active": False, "text": "Elhullott (2027-01-10)"}}
        r = self._recorder()
        r.settings.animal_info = lambda aid: table.get(aid, {"exists": False, "active": True, "text": ""})
        r.on_card(self.pA, 0.0)
        r.on_card(self.pA, 0.1)
        self.assertIsNone(r.active)  # a dead animal's card starts nothing
        self.assertIn("Elhullott", r.warning)
        r.on_card(None, 1.5)
        r.on_card(self.pB, 1.6)
        r.on_card(self.pB, 1.7)
        self.assertEqual(r.active.rec.animal, "A2")  # unknown animal: recorded anyway, flagged
        self.assertEqual(r.status()["unknown_animal"], "A2")
        r.stop_recording()

    def test_manual_and_auto_off(self) -> None:
        r = self._recorder()
        r.set_watch(False)
        r.on_card(self.pA, 0.0)
        r.on_card(self.pA, 0.1)
        self.assertIsNone(r.active)
        with self.assertRaises(RuntimeError):
            r.manual_start("A1", "letra", "t0")  # camera not started
        r.source = object()
        r.manual_start("A9", "letra", "t0")
        self.assertEqual(r.active.rec.trigger, "kézi")
        r.stop_recording()
        self.assertEqual(r.history[0].stop_reason, "kézi leállítás")

    def test_threads_write_a_playable_video(self) -> None:
        src = self.rec.SyntheticSource(windows=[(0.3, 1.0, self.pA), (3.0, 3.6, self.pA)], rate=25.0)
        r = self.rec.Recorder(self.rec.RecSettings("EXP3", self.tmp, min_seconds=1.5, card_absent_s=1.0),
                              lambda s: self.tmp / "felvetelek" / s)
        r.start(src)
        self.assertEqual(r.state, "preview")  # no card search until the assistant starts it
        r.set_watch(True)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and not r.history:
            time.sleep(0.1)
        r.stop_camera()
        self.assertEqual(len(r.history), 1, r.status())
        h = r.history[0]
        self.assertEqual(h.stop_reason, "a kártya újra megjelent")
        cap = cv2.VideoCapture(str(self.tmp / h.file))
        n = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        cap.release()
        self.assertGreater(n, 10)
        self.assertAlmostEqual(h.seconds, 2.6, delta=0.9)  # from the card at ~0.4 s to its return at ~3.0 s, in real time

    def test_api(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        client = TestClient(app_mod.app)
        app_mod._STATE["project"] = None
        self.assertFalse(client.get("/api/home/summary").json()["open"])
        self.assertEqual(client.post("/api/record/camera", json={}).status_code, 409)  # no project
        self.assertEqual(app_mod.CameraReq().fps, 60.0)
        client.post("/api/project/create", json={"folder": str(self.tmp / "p"), "name": "P", "code": "EXP3",
                                                 "tests": ["letra"], "sessions": [{"name": "t0"}]})
        hm0 = client.get("/api/home/summary").json()
        self.assertTrue(hm0["open"])
        self.assertEqual(hm0["steps"]["kalibracio"], "optional")
        self.assertEqual(hm0["steps"]["felvetel"], "")
        self.assertEqual(client.get("/api/record/status").json()["state"], "off")
        sel_r = client.put("/api/record/selection", json={"animal": "B7", "test": "letra", "session": "t0"})
        self.assertEqual(sel_r.status_code, 200)
        self.assertEqual(sel_r.json()["selection"], {"animal": "B7", "test": "letra", "session": "t0"})
        self.assertEqual(client.get("/api/record/status").json()["selection"]["animal"], "B7")
        self.assertEqual(client.post("/api/record/stop").status_code, 409)
        src = self.rec.SyntheticSource(rate=25.0)
        with mock.patch.object(app_mod._RECORD, "_make_source", return_value=src) as mk_src:
            st = client.post("/api/record/camera", json={"index": 0}).json()
            self.assertEqual(mk_src.call_args.args[3], 60.0)
        try:
            self.assertEqual(st["state"], "preview")
            deadline = time.monotonic() + 3
            while client.get("/api/record/preview.jpg").status_code != 200 and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(client.post("/api/record/start", json={"animal": "A1", "test": "letra", "session": "nincs"}).status_code, 400)
            st = client.post("/api/record/start", json={"animal": "A1", "test": "letra", "session": "t0"}).json()
            self.assertEqual(st["state"], "recording")
            time.sleep(0.4)
            st = client.post("/api/record/stop").json()
            self.assertEqual(st["history"][0]["file"], str(Path("felvetelek/t0/EXP3_letra_t0_A1_p1.mp4")))
            hm1 = client.get("/api/home/summary").json()
            self.assertEqual((hm1["steps"]["felvetel"], hm1["steps"]["elokeszites"]), ("done", "done"))
            st = client.post("/api/record/watch", json={"on": True}).json()
            self.assertEqual((st["state"], st["watching"]), ("armed", True))
            st = client.post("/api/record/settings", json={
                "stop_on_same_card": False, "max_seconds": 60, "live_analysis": True, "live_mode": "hotpad", "auto_analyze": True,
            }).json()
            self.assertFalse(st["settings"]["stop_on_same_card"])
            self.assertTrue(st["settings"]["live_analysis"])
            self.assertTrue(st["settings"]["auto_analyze"])
            self.assertEqual(st["live_analysis"]["mode"], "hotpad")
        finally:
            self.assertEqual(client.delete("/api/record/camera").json()["state"], "off")
            app_mod._release_camera()
        self.assertTrue((self.tmp / "p" / "felvetelek.csv").exists())

    def test_live_analyzer_and_auto_analysis(self) -> None:
        from mousekinetics.modules.record import live_analyzer  # noqa: PLC0415

        # Graceful missing-engine fallback
        no_eng = live_analyzer.LiveAnalyzer(project_root=self.tmp, engine_folder=None, mode="ladder")
        no_eng.process_frame(np.zeros((120, 160, 3), np.uint8), now=1.0)
        st_no = no_eng.status()
        self.assertFalse(st_no["ready"])
        self.assertTrue(st_no["error"])

        # Deterministic synthetic pose predictions: normal stance -> acute forepaw dip
        step = {"dip": False}

        def fake_pred(small: np.ndarray) -> tuple[tuple[float, float, float, float], np.ndarray]:
            k = np.full((9, 3), np.nan, dtype=np.float64)
            paw_y = 195.0 if step["dip"] else 125.0
            k[0] = [260.0, 110.0, 0.9]   # orr
            k[1] = [245.0, 102.0, 0.9]   # ful
            k[2] = [230.0, 108.0, 0.9]   # vall
            k[3] = [225.0, paw_y, 0.9]   # mellso_mancs
            k[4] = [200.0, 100.0, 0.9]   # hat_kozep
            k[5] = [170.0, 110.0, 0.9]   # csipo
            k[6] = [165.0, 125.0, 0.9]   # hatso_mancs
            k[7] = [150.0, 112.0, 0.9]   # farokto
            k[8] = [120.0, 118.0, 0.85]  # farok_kozep
            return (110.0, 90.0, 160.0, 60.0), k

        la = live_analyzer.LiveAnalyzer(mode="ladder", _predict_override=fake_pred)
        la.set_enabled(True)
        img = np.full((360, 640, 3), 120, np.uint8)
        for i in range(3):
            la.process_frame(img, now=1.0 + i * 0.1)
        step["dip"] = True
        la.process_frame(img, now=1.5)
        st_ok = la.status()
        self.assertTrue((st_ok["ready"], st_ok["mouse_detected"]))
        self.assertGreater(st_ok["spine_deg"], 100.0)
        self.assertEqual(st_ok["dips_est"], 1)
        self.assertGreater(st_ok["ai_fps"], 0.0)
        preview = img.copy()
        la.draw_overlay(preview, 640, 360)
        self.assertFalse(np.array_equal(preview, img))

        # Auto-analysis callback runs cleanly on recording stop
        saved_calls: list[tuple[str, str]] = []
        done_evt = np.zeros(1)

        def on_saved(rec_obj, path):
            saved_calls.append((rec_obj.animal, Path(path).name))
            done_evt[0] = 1
            return f"#1 {rec_obj.animal} (letra)"

        src = self.rec.SyntheticSource(rate=60.0)
        r = self.rec.Recorder(
            self.rec.RecSettings("EXP3", self.tmp, live_analysis=True, auto_analyze=True, on_recording_saved=on_saved),
            lambda s: self.tmp / "felvetelek" / s,
        )
        r.live_analyzer = la
        r.start(src)
        try:
            deadline = time.monotonic() + 3
            while r.preview_jpeg() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            r.manual_start("A1", "letra", "t0")
            time.sleep(0.2)
            r.stop_recording()
            deadline = time.monotonic() + 3
            while not done_evt[0] and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(saved_calls)
            self.assertEqual(saved_calls[0][0], "A1")
        finally:
            r.stop_camera()

    def test_live_analyzer_ensure_model_device_and_custom_weights(self) -> None:
        import types  # noqa: PLC0415

        from mousekinetics.modules.record import live_analyzer  # noqa: PLC0415
        from mousekinetics.modules.review import pose as pose_mod  # noqa: PLC0415

        eng = self.tmp / "fake_engine"
        (eng / "assets").mkdir(parents=True)
        default_w = eng / "assets" / "mouse_pose_ai.pt"
        default_w.write_bytes(b"default")

        proj = self.tmp / "proj_live"
        proj.mkdir()
        (proj / "mousekinetics_project.json").write_text("{}", encoding="utf-8")
        custom_w = proj / "tanitas" / "ladder" / "best.pt"
        custom_w.parent.mkdir(parents=True)
        custom_w.write_bytes(b"custom")

        loaded: list[Path] = []

        class _FakeYOLO:
            def __init__(self, path: str) -> None:
                loaded.append(Path(path))

        fake_ultra = types.ModuleType("ultralytics")
        fake_ultra.YOLO = _FakeYOLO

        # own settings folder: the test must not read the model path set on the machine it runs on
        with mock.patch.dict("sys.modules", {"ultralytics": fake_ultra}), \
                mock.patch.dict("os.environ", {"MKS_SETTINGS_DIR": str(self.tmp / "settings_live")}):
            la_custom = live_analyzer.LiveAnalyzer(project_root=proj, engine_folder=eng, mode="ladder")
            self.assertTrue(la_custom._ensure_model())
            self.assertEqual(la_custom.status()["error"], "")
            self.assertIn(la_custom._device, ("cpu", "cuda", "mps"))
            self.assertEqual(loaded[-1], custom_w)

            # Removing custom weights falls back to bundled engine weights
            custom_w.unlink()
            self.assertEqual(pose_mod.resolve_model(eng, "static", proj), (default_w, False))
            la_def = live_analyzer.LiveAnalyzer(project_root=proj, engine_folder=eng, mode="ladder")
            self.assertTrue(la_def._ensure_model())
            self.assertEqual(loaded[-1], default_w)

    def test_camera_probe_and_single_thread_source(self) -> None:
        import threading  # noqa: PLC0415
        import types  # noqa: PLC0415
        from typing import Any, Optional  # noqa: PLC0415

        from mousekinetics.modules.record import recorder as rec  # noqa: PLC0415

        # 1) _probe_camera_index must NOT call cap.set (no mid-stream FOURCC/FPS mutations)
        set_calls: list[tuple[int, float]] = []

        class _FakeProbeCap:
            def isOpened(self) -> bool:
                return True

            def read(self) -> tuple[bool, np.ndarray]:
                return True, np.full((240, 320, 3), 120, np.uint8)

            def set(self, prop: int, val: float) -> bool:
                set_calls.append((prop, val))
                return True

            def get(self, prop: int) -> float:
                if prop == cv2.CAP_PROP_FPS:
                    return 30.0
                return 0.0

            def release(self) -> None:
                pass

        with mock.patch.object(rec, "_open_capture", return_value=(_FakeProbeCap(), 0)):
            info = rec._probe_camera_index(0)
        self.assertIsNotNone(info)
        self.assertEqual(set_calls, [])
        self.assertEqual((info["width"], info["height"], info["fps"]), (320, 240, 30.0))

        # 2) Subprocess isolation keeps cameras printed before a later driver segfaults (-1073741819)
        fake_proc = types.SimpleNamespace(
            returncode=-1073741819,
            stdout='[WARN:0] ignore\n{"index": 0, "label": "Kamera 1", "width": 640, "height": 480, "fps": 30.0, "max_fps": 30.0, "thumb": ""}\n',
        )
        with mock.patch("sys.platform", "win32"), mock.patch.object(rec.subprocess, "run", return_value=fake_proc):
            cams = rec.list_cameras(4)
        self.assertEqual(len(cams), 1)
        self.assertEqual(cams[0]["index"], 0)

        # 3) CameraSource enforces open/read/release on the same thread + 30 fps fallback on stalled 60 fps MJPG
        events: list[tuple[str, int, int]] = []  # (action, attempt, thread_id)
        attempt = {"n": 0}

        class _FakeSrcCap:
            def __init__(self, idx: int) -> None:
                self.idx = idx
                self.mjpg = False
                events.append(("open", self.idx, threading.get_ident()))

            def isOpened(self) -> bool:
                return True

            def set(self, prop: int, val: float) -> bool:
                if prop == cv2.CAP_PROP_FOURCC:
                    self.mjpg = True
                return True

            def read(self) -> tuple[bool, Optional[np.ndarray]]:
                events.append(("read", self.idx, threading.get_ident()))
                if self.mjpg:
                    return False, None  # stall in 60fps MJPG mode to trigger 30fps fallback
                return True, np.full((120, 160, 3), 80, np.uint8)

            def get(self, prop: int) -> float:
                if prop == cv2.CAP_PROP_FRAME_WIDTH:
                    return 160.0
                if prop == cv2.CAP_PROP_FRAME_HEIGHT:
                    return 120.0
                if prop == cv2.CAP_PROP_FPS:
                    return 30.0
                return 0.0

            def release(self) -> None:
                events.append(("release", self.idx, threading.get_ident()))

        backends_used: list[int] = []

        def fake_vc(*args: Any) -> _FakeSrcCap:
            attempt["n"] += 1
            if len(args) > 1:
                backends_used.append(int(args[1]))
            return _FakeSrcCap(attempt["n"])

        with mock.patch("sys.platform", "win32"), mock.patch.object(rec.cv2, "VideoCapture", side_effect=fake_vc):
            src = rec.CameraSource(0, 1280, 720, 60.0)
            ok, frm = src.read()
            self.assertTrue(ok)
            self.assertIsNotNone(frm)
            src.release()

        self.assertEqual(backends_used[0], getattr(cv2, "CAP_DSHOW", backends_used[0]))
        self.assertGreaterEqual(attempt["n"], 2)  # fallback reopened cleanly
        tids = {tid for _, _, tid in events}
        self.assertEqual(len(tids), 1)  # all open, read, release happened on ONE thread!
        self.assertNotIn(threading.get_ident(), tids)  # isolated capture thread, never caller thread


FAKE_BATCH = """import argparse, os, sys, time
ap = argparse.ArgumentParser()
ap.add_argument("--videos"); ap.add_argument("--out"); ap.add_argument("--only", nargs="*")
ap.add_argument("--runs"); ap.add_argument("--gate-cm"); ap.add_argument("--cutoff"); ap.add_argument("--score-cap")
ap.add_argument("--workers"); ap.add_argument("--no-audit-video", action="store_true")
ap.add_argument("--moving-camera", action="store_true")
a = ap.parse_args()
suffix = "{suffix}"
for name in a.only:
    assert os.path.exists(os.path.join(a.videos, name)), name
    print("feldolgozas:", name, "mozgo" if a.moving_camera else "", flush=True)
    os.makedirs(os.path.join(a.out, "Egyed_" + os.path.splitext(name)[0] + suffix), exist_ok=True)
    if os.environ.get("FAKE_SLOW"):
        time.sleep(30)
open(os.path.join(a.out, "{table}"), "w").write("x\\n")
sys.exit(int(os.environ.get("FAKE_RC", "0")))
"""


class TestAnalysis(unittest.TestCase):
    def setUp(self) -> None:
        from mousekinetics.modules.analysis import clipcheck as _cc  # noqa: PLC0415

        self._cc_old, _cc.LENIENT_UNREADABLE = _cc.LENIENT_UNREADABLE, True  # placeholder bytes stand in for videos
        self.addCleanup(setattr, _cc, "LENIENT_UNREADABLE", self._cc_old)
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        self.tmp = Path(tempfile.mkdtemp(prefix="mks_ana_"))
        self.env = mock.patch.dict("os.environ", {"MKS_SETTINGS_DIR": str(self.tmp / "settings")})
        self.env.start()
        self.engine = self.tmp / "MA"
        (self.engine / "scripts").mkdir(parents=True)
        for f in ("MouseTracker.py", "hotpad_engine.py"):
            (self.engine / f).write_text("", encoding="utf-8")
        (self.engine / "CHANGELOG.md").write_text("# Changelog\n\n## v9.9.9\n- x\n", encoding="utf-8")
        (self.engine / "scripts" / "batch_analyze.py").write_text(
            FAKE_BATCH.replace("{suffix}", "_eredmenyek").replace("{table}", "Minden_Egyed_Meresi_Adatai.csv"), encoding="utf-8")
        (self.engine / "scripts" / "analyze_hotpad_batch.py").write_text(
            FAKE_BATCH.replace("{suffix}", "_hotpad").replace("{table}", "Hotpad_Osszesito.csv"), encoding="utf-8")
        self.app_mod = app_mod
        app_mod._STATE["project"] = None
        self.client = TestClient(app_mod.app)
        r = self.client.post("/api/project/create", json={"folder": str(self.tmp / "p"), "name": "P", "code": "EXP3",
                                                          "tests": ["letra", "hotpad"], "sessions": [{"name": "t0"}, {"name": "t1"}]})
        self.assertEqual(r.status_code, 200, r.text)
        rec = self.tmp / "p" / "felvetelek" / "t0"
        rec.mkdir(parents=True)
        for n in ("EXP3_letra_t0_A1_p1.mp4", "EXP3_letra_t0_A2_p1.mp4", "EXP3_hotpad_t0_A1_p1.mp4", "EXP3_letra_t0_A1_p2.mp4"):
            (rec / n).write_bytes(b"video")
        self.other = self.tmp / "kulso"
        self.other.mkdir()
        # a recording with a meaningless name but an ID card at its start
        card = qr_cards.card_payload(qr_cards.Card("B7", "K", "letra", "t1", "EXP3", "2027-01-12"))
        w = cv2.VideoWriter(str(self.other / "CAM_0001.avi"), cv2.VideoWriter_fourcc(*"MJPG"), 10, (480, 360))
        m = np.array(qr_cards.qr_matrix(card))
        q = cv2.copyMakeBorder(np.kron(np.where(m, 0, 255).astype(np.uint8), np.ones((5, 5), np.uint8)), 20, 20, 20, 20,
                               cv2.BORDER_CONSTANT, value=255)
        for _ in range(40):
            f = np.full((360, 480, 3), 120, np.uint8)
            f[10:10 + q.shape[0], 10:10 + q.shape[1]] = q[:, :, None]
            w.write(f)
        w.release()
        (self.other / "CAM_0002.avi").write_bytes(b"no card here")

    def tearDown(self) -> None:
        self.app_mod._JOBS.cancel()
        self.app_mod._JOBS.wait(10)
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _wait_jobs(self) -> dict:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            st = self.client.get("/api/analysis/jobs").json()
            if not st["busy"]:
                return st
            time.sleep(0.1)
        self.fail("a futás nem fejeződött be")

    def test_calibrated_and_plain_passes(self) -> None:
        """Calibrated ladder videos go through the studio's own script, the rest through the engine as usual."""
        self.client.put("/api/analysis/engine", json={"folder": str(self.engine)})
        fake = self.tmp / "fake_calibrated.py"
        fake.write_text(FAKE_BATCH.replace("{suffix}", "_eredmenyek").replace("{table}", "kalibralt.txt")
                        .replace('ap.add_argument("--videos")', 'ap.add_argument("--videos"); ap.add_argument("--engine"); '
                                 'ap.add_argument("--calib")'), encoding="utf-8")
        calls = []

        def cal(job, folder, names):
            calls.append(list(names))
            return {names[0]: {"source": "a videó saját markerei", "rms_mm": 0.3, "px_per_mm": 2.0}, "_rungs": []}

        by = {i["name"]: i for i in self.client.post("/api/analysis/sources", json={"folder": str(self.other)}).json()["items"]}
        paths = [by[n]["path"] for n in ("EXP3_letra_t0_A1_p1.mp4", "EXP3_letra_t0_A2_p1.mp4")]
        with mock.patch.object(self.app_mod._JOBS, "calibrate", cal), \
                mock.patch("mousekinetics.modules.analysis.jobs.CALIBRATED_SCRIPT", fake):
            self.client.post("/api/analysis/run", json={"paths": paths})
            st = self._wait_jobs()
        job = st["jobs"][-1]
        self.assertEqual(job["state"], "kész", job)
        self.assertIn("1 kalibrálva", job["message"])
        out = self.tmp / "p" / "eredmenyek" / "letra" / "t0"
        self.assertTrue((out / "kalibralt.txt").is_file() and (out / "Minden_Egyed_Meresi_Adatai.csv").is_file())
        self.assertTrue((out / "Egyed_A1_eredmenyek").is_dir() and (out / "Egyed_A2_eredmenyek").is_dir())
        rec = json.loads(next(out.glob("_jegyzokonyv_*.json")).read_text(encoding="utf-8"))
        self.assertEqual(list(rec["calibration"].values())[0]["source"], "a videó saját markerei")
        with self.app_mod._JOBS.lock:
            self.app_mod._JOBS.jobs.clear()  # the runner is shared between the tests

    def test_engine_videos_identify_run(self) -> None:
        with mock.patch("mousekinetics.modules.analysis.engine.BUNDLED_DIR", self.tmp / "nincs"):
            self.assertFalse(self.client.get("/api/analysis/engine").json()["found"])
        self.assertTrue(self.client.get("/api/analysis/engine").json()["engine"]["bundled"])
        self.assertEqual(self.client.put("/api/analysis/engine", json={"folder": str(self.tmp)}).status_code, 400)
        r = self.client.put("/api/analysis/engine", json={"folder": str(self.engine)}).json()
        self.assertEqual((r["found"], r["engine"]["version"]), (True, "v9.9.9"))  # remembered in the settings

        v = self.client.post("/api/analysis/sources", json={"folder": str(self.other)}).json()
        by = {i["name"]: i for i in v["items"]}
        self.assertEqual(len(by), 6)
        self.assertEqual((by["EXP3_letra_t0_A1_p2.mp4"]["animal"], by["EXP3_letra_t0_A1_p2.mp4"]["trial"]), ("A1", 2))
        self.assertEqual(by["CAM_0001.avi"]["status"], "ismeretlen")
        r = self.client.post("/api/analysis/run", json={"paths": [by["CAM_0001.avi"]["path"]]})
        self.assertEqual(r.status_code, 400)  # unknown animal cannot be analysed
        r = self.client.post("/api/analysis/identify", json={"paths": [by["CAM_0001.avi"]["path"], by["CAM_0002.avi"]["path"]]}).json()
        self.assertEqual((r["found"], r["checked"]), (1, 2))
        by = {i["name"]: i for i in r["items"]}
        self.assertEqual((by["CAM_0001.avi"]["animal"], by["CAM_0001.avi"]["session"], by["CAM_0001.avi"]["how"]), ("B7", "t1", "QR-kártya"))

        paths = [by[n]["path"] for n in ("EXP3_letra_t0_A1_p1.mp4", "EXP3_letra_t0_A1_p2.mp4", "EXP3_hotpad_t0_A1_p1.mp4", "CAM_0001.avi")]
        st = self.client.post("/api/analysis/run", json={"paths": paths, "kinds": {"letra": "letra-mozgo"}}).json()
        self.assertEqual(len(st["jobs"]), 3)  # letra t0, letra t1, hotpad t0
        st = self._wait_jobs()
        self.assertTrue(all(j["state"] == "kész" for j in st["jobs"]), st)
        letra_t0 = self.tmp / "p" / "eredmenyek" / "letra" / "t0"
        self.assertTrue((letra_t0 / "Egyed_A1_eredmenyek").is_dir())
        self.assertTrue((letra_t0 / "Egyed_A1_p2_eredmenyek").is_dir())
        self.assertTrue((self.tmp / "p" / "eredmenyek" / "letra" / "t1" / "Egyed_B7_eredmenyek").is_dir())
        self.assertTrue((self.tmp / "p" / "eredmenyek" / "hotpad" / "t0" / "Egyed_A1_hotpad").is_dir())
        job = next(j for j in st["jobs"] if j["session"] == "t0" and j["kind"] == "letra-mozgo")
        self.assertTrue(any("mozgo" in line for line in job["log"]))
        by = {i["name"]: i for i in self.client.get("/api/analysis/videos").json()["items"]}
        self.assertEqual(by["EXP3_letra_t0_A1_p1.mp4"]["status"], "elemezve")
        self.assertEqual(by["EXP3_letra_t0_A2_p1.mp4"]["status"], "új")
        res = self.client.get("/api/analysis/results").json()["results"]
        self.assertEqual({(r["test"], r["session"]) for r in res}, {("letra", "t0"), ("letra", "t1"), ("hotpad", "t0")})
        self.assertEqual(self.client.post("/api/analysis/open", json={"folder": str(self.tmp)}).status_code, 400)
        from mousekinetics.core import audit  # noqa: PLC0415

        ev = audit.read(self.tmp / "p")
        self.assertEqual([e["action"] for e in ev].count("elemzes_kesz"), 3)
        done = next(e for e in ev if e["action"] == "elemzes_kesz" and e["details"]["kind"] == "hotpad")
        self.assertEqual(done["details"]["state"], "kész")
        self.assertEqual(done["details"]["files"][0]["file"], "EXP3_hotpad_t0_A1_p1.mp4")
        self.assertRegex(done["details"]["files"][0]["fingerprint"], r"^5:[0-9a-f]{16}$")
        self.assertTrue(list((self.tmp / "p" / "eredmenyek" / "hotpad" / "t0").glob("_jegyzokonyv_*.json")))
        text = self.client.get("/api/audit/methods").json()["text"]
        self.assertIn("hot plate", text)
        self.assertIn("A videókat", self.client.get("/api/audit/methods", params={"lang": "hu"}).json()["text"])

    def test_failure_and_cancel(self) -> None:
        self.client.put("/api/analysis/engine", json={"folder": str(self.engine)})
        by = {i["name"]: i for i in self.client.get("/api/analysis/videos").json()["items"]}
        with mock.patch.dict("os.environ", {"FAKE_RC": "3"}):
            self.client.post("/api/analysis/run", json={"paths": [by["EXP3_letra_t0_A2_p1.mp4"]["path"]]})
            st = self._wait_jobs()
        self.assertEqual((st["jobs"][0]["state"], st["jobs"][0]["returncode"]), ("hiba", 3))
        with mock.patch.dict("os.environ", {"FAKE_SLOW": "1"}):
            self.client.post("/api/analysis/run", json={"paths": [by["EXP3_letra_t0_A2_p1.mp4"]["path"]]})
            deadline = time.monotonic() + 10
            while not any("feldolgozas" in line for line in self.client.get("/api/analysis/jobs").json()["jobs"][0]["log"]):
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.1)
            self.client.post("/api/analysis/cancel", json={})
            st = self._wait_jobs()
        self.assertEqual(st["jobs"][0]["state"], "leállítva")


HIBAK_CSV = """﻿Egyed_ID;Video_Fajl;Futas;Esemeny;Sorszam;Tipus_Kod;Tipus;Video_Ido_mp;Starttol_mp;Letrafok_ID;Pozicio_mm
A1;A1.mp4;1;START;;;Orr átlépi a startvonalat;1.000;0.000;;
A1;A1.mp4;1;HIBA;1;FOREPAW;MELLSŐ LÁB (Lábhiba);1.500;0.500;3;60.5
A1;A1.mp4;1;CEL;;;Orr átlépi a célvonalat;2.200;1.200;;
A1;A1.mp4;2;START;;;Orr átlépi a startvonalat;3.000;0.000;;
A1;A1.mp4;2;HIBA;1;HINDPAW;HÁTSÓ LÁB (Lábhiba);3.400;0.400;7;140.0
A1;A1.mp4;2;CEL;;;Orr átlépi a célvonalat;3.900;0.900;;
"""
MERES_CSV = """﻿Egyed_ID;Video_Fajl;Futas_Sorszam;Irany;Belepesi_Ido_mp;Kilepesi_Ido_mp;Melynyulasok_Idopontjai_mp
A2;A2.avi;1;FORWARD;0.50;2.00;0.80s[NOSE], 1.60s[PAW]
A2;A2.avi;2;FORWARD;2.50;3.80;
"""
HOTPAD_SUM = """﻿Egyed_ID;Video_Fajl;Kezdes_t0_mp;Veg_t_end_mp
B1;B1.mp4;0.40;3.50
"""
HOTPAD_EV = """﻿Egyed_ID;Video_Fajl;Esemeny_Sorszam;Tipus;Tipus_Kod;Kezdet_Video_mp;Veg_Video_mp;Megbizhatosag
B1;B1.mp4;1;Ágaskodás;REARING;1.10;1.40;0.8
"""


class TestReview(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = self.app_mod = make_app_module()

        self.tmp = Path(tempfile.mkdtemp(prefix="mks_rev_"))
        app_mod._STATE["project"] = None
        self.client = TestClient(app_mod.app)
        self.client.post("/api/project/create", json={"folder": str(self.tmp / "p"), "name": "P", "code": "EXP3",
                                                      "tests": ["letra", "hotpad"], "sessions": [{"name": "t0"}]})
        res = self.tmp / "p" / "eredmenyek"
        lt = res / "letra" / "t0"
        (lt / "Egyed_A1_eredmenyek").mkdir(parents=True)
        (lt / "Egyed_A1_eredmenyek" / "egyed_A1_letra_hibak.csv").write_text(HIBAK_CSV, encoding="utf-8")
        (lt / "Egyed_A1_eredmenyek" / "egyed_A1_ladder_registration.json").write_text(
            '{"length_mm": 530, "start_gate_x_mm": 0, "end_gate_x_mm": 529.8, "total_rungs": 30}', encoding="utf-8")
        (lt / "Egyed_A2_eredmenyek").mkdir()
        (lt / "Egyed_A2_eredmenyek" / "egyed_A2_meresi_adatok.csv").write_text(MERES_CSV, encoding="utf-8")
        hp = res / "hotpad" / "t0" / "Egyed_B1_hotpad"
        hp.mkdir(parents=True)
        (hp / "egyed_B1_hotpad_osszesito.csv").write_text(HOTPAD_SUM, encoding="utf-8")
        (hp / "egyed_B1_hotpad_esemenyek.csv").write_text(HOTPAD_EV, encoding="utf-8")
        # the staged recordings: A1 plays in the browser, A2 (.avi) needs a preview
        stage = lt / "_bemenet"
        stage.mkdir()
        (stage / "A1.mp4").write_bytes(b"0123456789" * 100)
        w = cv2.VideoWriter(str(stage / "A2.avi"), cv2.VideoWriter_fourcc(*"MJPG"), 10, (160, 120))
        for i in range(20):
            w.write(np.full((120, 160, 3), i * 10, np.uint8))
        w.release()
        self.lt = lt

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_subjects_events_and_decisions(self) -> None:
        subs = {s["animal"]: s for s in self.client.get("/api/review/subjects").json()["subjects"]}
        self.assertEqual(set(subs), {"A1", "A2", "B1"})
        self.assertEqual((subs["A1"]["found"], subs["A1"]["runs"], subs["A2"]["found"], subs["B1"]["found"]), (2, 2, 2, 1))
        a1 = self.client.get("/api/review/subject", params={"folder": subs["A1"]["folder"]}).json()
        self.assertEqual([e["code"] for e in a1["events"]], ["FOREPAW", "HINDPAW"])
        self.assertEqual((a1["events"][0]["rung"], a1["events"][0]["pos_mm"], a1["ladder"]["rungs"]), (3, 60.5, 30))
        self.assertTrue(a1["video_playable"])
        a2 = self.client.get("/api/review/subject", params={"folder": subs["A2"]["folder"]}).json()
        self.assertEqual([(e["run"], e["code"]) for e in a2["events"]], [(1, "NOSE"), (1, "PAW")])
        self.assertFalse(a2["video_playable"])
        b1 = self.client.get("/api/review/subject", params={"folder": subs["B1"]["folder"]}).json()
        self.assertEqual((b1["kind"], b1["runs"][0]["start"], b1["events"][0]["end"]), ("hotpad", 0.4, 1.4))

        ids = [e["id"] for e in a1["events"]]
        r = self.client.put("/api/review/subject", json={
            "folder": subs["A1"]["folder"], "decisions": {ids[0]: "ok", ids[1]: "no", "bogus": "ok"},
            "added": [{"t": 1.8, "run": 1, "code": "DEEP"}], "types": {ids[0]: "SLIP"}, "reviewer": "ZM"}).json()
        self.assertEqual(r["summary"], {"found": 2, "confirmed": 1, "rejected": 1, "added": 1, "open": 0, "filtered": 0, "restored": 0})
        self.assertNotIn("bogus", r["decisions"])
        self.assertEqual(r["events"][0]["code"], "SLIP")
        self.assertEqual(r["types"].get(ids[0]), "SLIP")
        self.assertTrue(any(o["code"] == "SLIP" for o in r["code_options"]))
        rows = (self.lt / "atnezes_osszesito.csv").read_text(encoding="utf-8-sig").splitlines()
        self.assertEqual(rows[0].split(";")[:8], ["Egyed_ID", "Futas", "Talalt_Db", "Megerositett_Db", "Elvetett_Db",
                                                   "Hozzaadott_Db", "Ellenorizetlen_Db", "Vegleges_Db"])
        self.assertIn("A1;1;1;1;0;1;0;2;igen;ZM", rows)  # confirmed + added
        self.assertIn("A1;2;1;0;1;0;0;0;igen;ZM", rows)  # rejected
        self.assertIn("A2;1;2;0;0;0;2;2;nem;", rows)  # not reviewed: engine count stays
        self.client.put("/api/review/subject", json={"folder": subs["A1"]["folder"], "decisions": {ids[0]: "ok"}, "reviewer": "ZM"})
        ev = self.client.get("/api/audit").json()["events"]
        self.assertEqual([e["action"] for e in ev], ["atnezes", "projekt"])  # repeated saves update one entry
        self.assertEqual((ev[0]["who"], ev[0]["details"]["summary"]["confirmed"]), ("ZM", 1))
        self.assertFalse(ev[0]["details"]["blind"])
        self.assertIn("fps", a1)  # frame stepping uses the recording's own rate (None for an unreadable file)
        # blind review: kept in atnezes.json (also after a later non-blind save) and in the methods paragraph
        r = self.client.put("/api/review/subject", json={"folder": subs["A1"]["folder"], "decisions": {ids[0]: "ok"},
                                                         "reviewer": "ZM", "blind": True}).json()
        self.assertTrue(r["blind"])
        r = self.client.put("/api/review/subject", json={"folder": subs["A1"]["folder"], "decisions": {}, "reviewer": "ZM"}).json()
        self.assertTrue(r["blind"])
        from mousekinetics.core import audit as audit_mod  # noqa: PLC0415

        txt = audit_mod.methods_text(self.tmp / "p", lang="hu")
        self.assertIn("vakon", txt)
        self.assertIn("blind", audit_mod.methods_text(self.tmp / "p", lang="en"))
        bad = self.client.get("/api/review/subject", params={"folder": str(self.tmp)})
        self.assertEqual(bad.status_code, 400)

    def test_pose_model_selection_and_discovery(self) -> None:
        from mousekinetics.modules.review import pose  # noqa: PLC0415

        eng = self.tmp / "fake_eng"
        (eng / "assets").mkdir(parents=True)
        builtin_pt = eng / "assets" / "mouse_pose_ai.pt"
        builtin_pt.write_bytes(b"builtin")

        models_root = self.tmp / "scan_root"
        custom_dir = models_root / "models"
        custom_dir.mkdir(parents=True)
        custom_pt = custom_dir / "custom_mouse_pose.pt"
        custom_pt.write_bytes(b"pt-weights")

        sleap_dir = models_root / "261015.single_instance"
        sleap_dir.mkdir()
        (sleap_dir / "training_config.yaml").write_text("trainer: {}\n", encoding="utf-8")
        (sleap_dir / "best.ckpt").write_bytes(b"ckpt")

        with mock.patch.dict("os.environ", {"MKS_SETTINGS_DIR": str(self.tmp / "settings")}):
            found = pose.discover_pose_models(extra_roots=[models_root])
            by_name = {m["name"]: m for m in found}
            self.assertIn("custom_mouse_pose.pt", by_name)
            self.assertTrue(by_name["custom_mouse_pose.pt"]["compatible"])
            self.assertIn("261015.single_instance", by_name)
            self.assertFalse(by_name["261015.single_instance"]["compatible"])
            self.assertEqual(by_name["261015.single_instance"]["format"], "sleap")

            # Default resolves to built-in model
            self.assertEqual(pose.resolve_model(eng, "static"), (builtin_pt, False))

            # Select custom .pt via API -> resolve_model returns it
            res = self.client.put("/api/pose/models", json={"kind": "ladder", "path": str(custom_pt)})
            self.assertEqual(res.status_code, 200)
            self.assertEqual(Path(res.json()["active"]["ladder"]["path"]).resolve(), custom_pt.resolve())
            resolved, is_custom = pose.resolve_model(eng, "static")
            self.assertTrue(is_custom)
            self.assertEqual(resolved.resolve(), custom_pt.resolve())

            # Non-.pt file is rejected cleanly
            bad_pt = self.client.put("/api/pose/models", json={"kind": "ladder", "path": str(sleap_dir / "best.ckpt")})
            self.assertEqual(bad_pt.status_code, 400)

            # Reset restores built-in model
            rst = self.client.put("/api/pose/models", json={"kind": "ladder", "path": ""})
            self.assertEqual(rst.status_code, 200)
            self.assertEqual(pose.resolve_model(eng, "static"), (builtin_pt, False))

    def test_video_and_preview(self) -> None:
        subs = {s["animal"]: s for s in self.client.get("/api/review/subjects").json()["subjects"]}
        r = self.client.get("/api/review/video", params={"folder": subs["A1"]["folder"]}, headers={"Range": "bytes=0-9"})
        self.assertEqual((r.status_code, r.content), (206, b"0123456789"))
        from mousekinetics.modules.review import review  # noqa: PLC0415

        if review.ffmpeg_exe() is None:
            self.skipTest("nincs FFmpeg")
        d = self.client.post("/api/review/preview", json={"folder": subs["A2"]["folder"]}).json()
        deadline = time.monotonic() + 60
        while not d["preview_ready"] and time.monotonic() < deadline:
            self.assertNotIn("nem készült", d["preview_state"])
            time.sleep(0.3)
            d = self.client.get("/api/review/subject", params={"folder": subs["A2"]["folder"]}).json()
        self.assertTrue(d["preview_ready"], d["preview_state"])
        r = self.client.get("/api/review/video", params={"folder": subs["A2"]["folder"], "preview": True})
        self.assertEqual(r.headers["content-type"], "video/mp4")


    def test_pose_overlay_and_fixes(self) -> None:
        from mousekinetics.modules.review import pose, pose_track  # noqa: PLC0415

        folder = self.tmp / "p" / "eredmenyek" / "letra" / "t0" / "Egyed_A2_eredmenyek"
        a1 = self.tmp / "p" / "eredmenyek" / "letra" / "t0" / "Egyed_A1_eredmenyek"
        hp = self.tmp / "p" / "eredmenyek" / "hotpad" / "t0" / "Egyed_B1_hotpad"
        st = self.client.get("/api/review/pose", params={"folder": str(folder)}).json()
        self.assertIsNone(st["pose"])
        self.assertEqual(st["mode"], "static")
        self.assertEqual(len(st["points"]), 9)
        self.assertEqual(pose.detect_mode(a1), "moving")
        self.assertEqual(pose.detect_mode(hp), "hotpad")

        # the engine's region and thresholds for this video are read from _kalibracio/kalibracio.csv
        kal = folder.parent / "_kalibracio"
        kal.mkdir()
        (kal / "kalibracio.csv").write_text(
            "Video;ROI_x;ROI_y;ROI_w;ROI_h;Fenyesseg;Diff;Letra;Hibavonal_pct\n"
            "A2.avi;10;20;140;60;115;24;98;70\n",
            encoding="utf-8-sig",
        )
        self.assertEqual(pose.engine_roi(folder), "10,20,140,60")
        self.assertEqual(pose.engine_calib(folder), {
            "roi": "10,20,140,60", "dark_t": 115, "diff_t": 24, "ladder_t": 98, "fault_pct": 70,
        })
        # a fake pose script stands in for the model
        fake = self.tmp / "fake_pose.py"
        fake.write_text("""import argparse, json
ap = argparse.ArgumentParser()
for a in ("--video", "--model", "--out", "--roi", "--start", "--end", "--engine", "--mode", "--calib-params"):
    ap.add_argument(a, default="")
a = ap.parse_args()
if a.mode == "hotpad":
    pts_names = ["orr", "bal_ful", "jobb_ful", "nyak", "hat_kozep", "bal_csipo", "jobb_csipo", "farokto"]
    pts = ";".join(f"{30 + k};{40 + k};0.9" for k in range(8))
    hdr = "Kepkocka;Ido_mp;" + ";".join(f"{p}_{c}" for p in pts_names for c in ("x", "y", "c"))
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(hdr + "\\n#;fps=10.0000;meret=160x120;kivagas=0,0,160,120;mod=hotpad;motor=Hotpad YOLO-Pose;pontok=" + ",".join(pts_names) + "\\n")
        for i in range(10):
            fh.write(f"{i};{i / 10:.4f};{pts}\\n")
else:
    assert a.roi == "10,20,140,60"
    assert a.mode == "static"
    assert json.loads(a.calib_params)["dark_t"] == 115
    pts = ";".join(f"{40 + k};{50 + k};0.9" for k in range(9))
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("Kepkocka;Ido_mp\\n#;fps=10.0000;meret=160x120;kivagas=0,0,160,120;mod=static;motor=MouseTracker + RoI Zoom\\n")
        for i in range(20):
            fh.write(f"{i};{i / 10:.4f};{pts}\\n" if i != 5 else f"{i};0.5;" + ";" * 26 + "\\n")
print("progress 20/20", flush=True)
""", encoding="utf-8")
        eng = self.tmp / "eng"
        (eng / "assets").mkdir(parents=True)
        (eng / "assets" / "mouse_pose_ai.pt").write_bytes(b"x")
        (eng / "assets" / "hotpad_pose_ai.pt").write_bytes(b"x")
        fake_engine = mock.Mock(python=sys.executable, folder=eng)
        with mock.patch("mousekinetics.modules.analysis.engine.find_engine", return_value=fake_engine), \
                mock.patch("mousekinetics.modules.review.pose.SCRIPT", fake):
            self.client.post("/api/review/pose", json={"folder": str(folder)})
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                st = self.client.get("/api/review/pose", params={"folder": str(folder)}).json()
                if st["runner"]["state"] != "fut":
                    break
                time.sleep(0.1)
        self.assertEqual(st["runner"]["state"], "kész", st["runner"])
        p = st["pose"]
        self.assertEqual((p["fps"], p["width"], len(p["frames"]), p["engine"]), (10.0, 160, 20, "MouseTracker + RoI Zoom"))
        self.assertIsNone(p["frames"][5][1])  # mouse not found in that frame
        # a hand correction is kept apart from the model's output and applied on reading
        r = self.client.put("/api/review/pose/fix", json={"folder": str(folder), "frame": 3, "point": "orr", "x": 61.5, "y": 70})
        self.assertEqual(r.json()["fixed"], 1)
        f3 = self.client.get("/api/review/pose", params={"folder": str(folder)}).json()["pose"]["frames"][3]
        self.assertEqual(f3[1:4], [61.5, 70.0, -1.0])
        self.assertIn("3;0.3000;40;50;", (folder / pose.POSE_FILE).read_text(encoding="utf-8"))
        self.assertEqual(self.client.put("/api/review/pose/fix", json={"folder": str(folder), "frame": 3, "point": "x"}).status_code, 400)
        self.client.put("/api/review/pose/fix", json={"folder": str(folder), "frame": 3, "point": "orr"})
        self.assertEqual(self.client.get("/api/review/pose", params={"folder": str(folder)}).json()["pose"]["fixed"], 0)
        self.assertEqual(self.client.post("/api/review/pose", json={"folder": str(hp)}).status_code, 404)  # no video for the hot plate subject

        # hotpad 8-point pose when a video exists + mode-specific fix validation
        (hp.parent / "_bemenet").mkdir(parents=True, exist_ok=True)
        (hp.parent / "_bemenet" / "B1.mp4").write_bytes(b"0")
        with mock.patch("mousekinetics.modules.analysis.engine.find_engine", return_value=fake_engine), \
                mock.patch("mousekinetics.modules.review.pose.SCRIPT", fake):
            self.client.post("/api/review/pose", json={"folder": str(hp)})
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                st_hp = self.client.get("/api/review/pose", params={"folder": str(hp)}).json()
                if st_hp["runner"]["state"] != "fut":
                    break
                time.sleep(0.1)
        self.assertEqual(st_hp["runner"]["state"], "kész", st_hp["runner"])
        self.assertEqual((st_hp["mode"], len(st_hp["points"]), len(st_hp["pose"]["frames"])), ("hotpad", 8, 10))
        self.assertEqual(self.client.put("/api/review/pose/fix", json={"folder": str(hp), "frame": 0, "point": "bal_ful", "x": 12, "y": 15}).json()["fixed"], 1)
        self.assertEqual(self.client.put("/api/review/pose/fix", json={"folder": str(hp), "frame": 0, "point": "mellso_mancs", "x": 12, "y": 15}).status_code, 400)

        # post-processing: isolated 1-frame spike & teleport removal, short-gap (<=5) interpolation, long gap preserved
        arr = np.full((15, 9, 3), np.nan, dtype=np.float64)
        for fi in (2, 3, 4, 8, 9, 10, 11, 12, 13):  # gap at 5..7 (3 frames) bridged; isolated frame 0 cleared
            for k in range(9):
                arr[fi, k] = [100.0 + fi * 4.0 + k * 8.0, 200.0, 0.9]
        arr[0, 0] = [10.0, 10.0, 0.8]  # isolated single-frame detection
        arr[10, :, 0] += 600.0  # single-frame teleport glitch -> removed & bridged as 1-frame gap
        out = pose_track._postprocess_tracks(arr, smooth=True)
        self.assertTrue(np.isnan(out[0, 0, 0]))  # isolated 1-frame hit removed
        self.assertTrue(np.isfinite(out[6, 0, 0]))  # 3-frame gap bridged
        self.assertAlmostEqual(float(out[6, 0, 2]), 0.24, places=2)  # interpolated confidence = 0.24
        self.assertAlmostEqual(float(out[6, 0, 0]), 124.0, delta=1.5)  # linear trajectory preserved
        self.assertAlmostEqual(float(out[10, 0, 0]), 140.0, delta=1.5)  # teleport rejected and interpolated
        arr_long = np.full((14, 9, 3), np.nan, dtype=np.float64)
        for fi in (0, 1, 2, 10, 11, 12):  # 7-frame gap (>5) must NOT be bridged
            for k in range(9):
                arr_long[fi, k] = [100.0 + fi * 4.0, 200.0, 0.9]
        out_long = pose_track._postprocess_tracks(arr_long, smooth=False)
        self.assertTrue(np.isnan(out_long[5, 0, 0]))

        # sequential frame reader: skipping gaps must advance decoder so active frames match exact indices
        import cv2  # noqa: PLC0415

        seq_vid = self.tmp / "seq_sync.avi"
        wr = cv2.VideoWriter(str(seq_vid), cv2.VideoWriter_fourcc(*"MJPG"), 20.0, (64, 64))
        self.assertTrue(wr.isOpened())
        for f in range(40):
            wr.write(np.full((64, 64, 3), f * 5, dtype=np.uint8))
        wr.release()

        reader = pose_track._SequentialVideoReader(str(seq_vid), 20.0)
        try:
            reader.skip_to(5)
            fids: list[int] = []
            ftimes: list[float] = []
            vals: list[float | None] = []
            for seg_a, seg_b in [(5, 7), (12, 15), (25, 32)]:
                for s_fi, s_t in reader.skip_to(seg_a):
                    fids.append(s_fi)
                    ftimes.append(s_t)
                    vals.append(None)
                while reader.pos <= seg_b:
                    ok, fi, t_sec, fr = reader.read_frame()
                    self.assertTrue(ok)
                    fids.append(fi)
                    ftimes.append(t_sec)
                    vals.append(float(np.mean(fr)))
        finally:
            reader.release()
        self.assertEqual(fids, list(range(5, 33)))
        self.assertTrue(all(ftimes[j] < ftimes[j + 1] for j in range(len(ftimes) - 1)))
        for fi, val in zip(fids, vals, strict=True):
            if val is not None:
                self.assertAlmostEqual(val, fi * 5.0, delta=6.0)

    def test_kinematics_batch_ai_and_training(self) -> None:
        import json as _json  # noqa: PLC0415

        app_mod = self.app_mod
        from mousekinetics.modules.export import run_export  # noqa: PLC0415
        from mousekinetics.modules.review import kinematics, pose, pose_ai, pose_track, pose_train  # noqa: PLC0415
        from mousekinetics.modules.stats import run_stats  # noqa: PLC0415

        lt = self.tmp / "p" / "eredmenyek" / "letra" / "t0"
        a1 = lt / "Egyed_A1_eredmenyek"
        a2 = lt / "Egyed_A2_eredmenyek"
        hp = self.tmp / "p" / "eredmenyek" / "hotpad" / "t0" / "Egyed_B1_hotpad"
        a2_vid = lt / "_bemenet" / "A2.avi"

        # 1. Kinematics & paw-depth suspects (static mm, uncalibrated px, moving mm, hotpad)
        frames = []
        for i in range(20):
            x = 20.0 + i * 5.0
            paw_y = 110.0 if 10 <= i <= 12 else 78.0
            nose_y = 74.0 if i in (4, 5) else 58.0
            pts = [
                x + 16.0, nose_y, 0.9,   # orr
                x + 11.0, 56.0, 0.9,      # ful
                x + 8.0, 60.0, 0.9,       # vall
                x + 6.0, paw_y, 0.9,     # mellso_mancs
                x, 56.0, 0.9,             # hat_kozep
                x - 8.0, 61.0, 0.9,      # csipo
                x - 10.0, 77.0, 0.9,     # hatso_mancs
                x - 14.0, 62.0, 0.9,     # farokto
                x - 22.0, 66.0, 0.85,    # farok_kozep
            ]
            frames.append([round(i / 10.0, 4), *pts])
        static_pose = {"fps": 10.0, "width": 160, "height": 120, "first_frame": 0, "mode": "static",
                       "points": pose.POINTS, "frames": frames}
        cal_mm = {
            "H_img_to_mm": [[2.0, 0.0, 0.0], [0.0, 0.5, -40.0], [0.0, 0.0, 1.0]],
            "rungs": [{"id": rid, "x_mm": float(rid * 20)} for rid in range(1, 15)],
        }
        ev = {"runs": [{"run": 1, "start": 0.0, "end": 1.9}], "events": []}
        kin_mm = kinematics.summarize_subject(a2, static_pose, cal_mm, ev)
        self.assertEqual(kin_mm["unit"], "mm")
        self.assertEqual(len(kin_mm["series"]), 20)
        self.assertTrue(any(s["code"] == "FOREPAW" and not s["matched"] and s["depth"] >= 14.0 for s in kin_mm["suspects"]))
        self.assertGreater(kin_mm["overall"]["Max_Mancs_Melyseg_mm"], 10.0)
        self.assertGreater(kin_mm["overall"]["Gerinc_Szog_fok"], 90.0)
        self.assertGreater(kin_mm["overall"]["Poz_Sebesseg_cm_mp"], 5.0)
        self.assertIn(1, kin_mm["by_run"])

        kin_px = kinematics.summarize_subject(a2, static_pose, None, ev)
        self.assertEqual(kin_px["unit"], "px")
        self.assertIsNone(kin_px["overall"]["Poz_Sebesseg_cm_mp"])

        hp_frames = []
        for i in range(10):
            ang = i * 0.25
            nx, ny = 80.0 + 20.0 * np.cos(ang), 60.0 + 20.0 * np.sin(ang)
            tx, ty = 80.0 - 20.0 * np.cos(ang), 60.0 - 20.0 * np.sin(ang)
            len_f = 0.6 if i == 5 else 1.0
            pts = [
                80.0 + (nx - 80.0) * len_f, 60.0 + (ny - 60.0) * len_f, 0.9,  # orr
                nx - 2.0, ny - 3.0, 0.9,  # bal_ful
                nx + 2.0, ny + 3.0, 0.9,  # jobb_ful
                80.0 + (nx - 80.0) * 0.6, 60.0 + (ny - 60.0) * 0.6, 0.9,  # nyak
                82.0, 58.0, 0.9,  # hat_kozep
                tx - 2.0, ty - 2.0, 0.9,  # bal_csipo
                tx + 2.0, ty + 2.0, 0.9,  # jobb_csipo
                tx, ty, 0.9,  # farokto
            ]
            hp_frames.append([round(i / 10.0, 4), *pts])
        kin_hp = kinematics.summarize_subject(
            hp, {"fps": 10.0, "width": 160, "mode": "hotpad", "frames": hp_frames}, None, None
        )
        self.assertEqual(kin_hp["mode"], "hotpad")
        self.assertGreater(kin_hp["overall"]["Hotpad_TestHossz_px"], 25.0)
        self.assertGreater(kin_hp["overall"]["Hotpad_Fordulasi_Seb_fok_mp"], 50.0)

        # 2. Moving-camera intervals & testhelyzet_mm.json sidecar
        ivs = pose_track._parse_intervals("[[0.2, 0.6], [0.7, 1.0], [3.0, 5.0]]", fps=10.0, first=0, last=19)
        self.assertEqual(ivs, [(2, 10)])
        self.assertEqual(pose_track._parse_intervals("bad", fps=10.0, first=0, last=19), [(0, 19)])

        mv_dir = self.tmp / "mv_sidecar"
        mv_dir.mkdir()
        reg_p = mv_dir / "test_ladder_registration.json"
        reg_p.write_text(_json.dumps({
            "valid": True, "length_mm": 530.0, "flipped": False,
            "u_c_s": 500.0, "focal_s": 1000.0, "alpha": 0.002, "beta": -0.5,
            "start_gate_x_mm": 10.0, "end_gate_x_mm": 520.0,
            "rungs": [{"id": 1, "x_mm": 100.0, "gap_from_prev_mm": 20.0}],
        }), encoding="utf-8")
        ev_p = mv_dir / "test_letra_hibak.csv"
        ev_p.write_text("Egyed_ID;Video_Fajl;Futas;Esemeny;Sorszam;Tipus_Kod;Tipus;Video_Ido_mp;Starttol_mp;Letrafok_ID;Pozicio_mm\n"
                        "M1;M1.MTS;1;START;;;;0.500;0.000;;\n", encoding="utf-8")
        engine_dir = str(Path(__file__).resolve().parents[1] / "mousekinetics" / "engine")
        pose_track._write_moving_mm_sidecar(
            str(mv_dir / pose.POSE_FILE), str(reg_p), str(ev_p),
            list(range(10)), 10.0, 160, [(0, 10.0 * i, 78.0, 80.0) for i in range(10)], engine_dir
        )
        cal_mv = pose.calibration(mv_dir)
        self.assertIsNotNone(cal_mv)
        self.assertEqual(len(cal_mv["frame_mm"]), 10)

        # 3. Batch pose estimation with runs_only=True passing --intervals
        for old_pose in (a1 / pose.POSE_FILE, a2 / pose.POSE_FILE):
            if old_pose.is_file():
                old_pose.unlink()
        args_log = self.tmp / "batch_args.jsonl"
        fake_batch = self.tmp / "fake_batch_pose.py"
        fake_batch.write_text(f"""import argparse, json
ap = argparse.ArgumentParser()
for a in ("--video", "--model", "--out", "--roi", "--start", "--end", "--engine", "--mode", "--calib-params", "--intervals", "--reg", "--events"):
    ap.add_argument(a, default="")
a = ap.parse_args()
with open({str(args_log)!r}, "a", encoding="utf-8") as lf:
    lf.write(json.dumps({{"out": a.out, "intervals": a.intervals}}) + "\\n")
pts = ";".join(f"{{40 + k}};{{70 if k in (3, 6) else 55}};0.9" for k in range(9))
with open(a.out, "w", encoding="utf-8") as fh:
    fh.write("Kepkocka;Ido_mp\\n#;fps=10.0000;meret=160x120;kivagas=0,0,160,120;mod=static;motor=MouseTracker + RoI Zoom\\n")
    for i in range(20):
        fh.write(f"{{i}};{{i / 10:.4f}};{{pts}}\\n")
print("progress 20/20", flush=True)
""", encoding="utf-8")
        eng = self.tmp / "eng_b"
        (eng / "assets").mkdir(parents=True, exist_ok=True)
        (eng / "assets" / "mouse_pose_ai.pt").write_bytes(b"x")
        fake_engine = mock.Mock(python=sys.executable, folder=eng)
        with mock.patch("mousekinetics.modules.analysis.engine.find_engine", return_value=fake_engine), \
                mock.patch("mousekinetics.modules.review.pose.SCRIPT", fake_batch):
            r = self.client.post("/api/review/pose/batch", json={"folders": [str(a2), str(a1)], "runs_only": True, "only_missing": True})
            self.assertEqual(r.status_code, 200, r.text)
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                bst = self.client.get("/api/review/pose/batch").json()
                if bst["state"] != "fut":
                    break
                time.sleep(0.1)
        self.assertEqual(bst["state"], "kész", bst)
        self.assertEqual(bst["done"], 2)
        logged = [_json.loads(ln) for ln in args_log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(logged), 2)
        self.assertTrue(all(it["intervals"] for it in logged))

        # 4. Multi-provider AI settings & mocked frame review + 5. Active-learning dataset build
        ai_dir = self.tmp / "ai_settings"
        env_clean = {
            "MKS_SETTINGS_DIR": str(ai_dir),
            "GEMINI_API_KEY": "",
            "OPENAI_API_KEY": "",
            "ANTHROPIC_API_KEY": "",
            "AI_API_KEY": "",
        }
        with mock.patch.dict("os.environ", env_clean, clear=False):
            with mock.patch("importlib.util.find_spec", side_effect=ModuleNotFoundError("No module named 'google'")):
                self.assertFalse(pose_ai.sdk_installed())
            init_ai = self.client.get("/api/ai/settings").json()
            self.assertFalse(init_ai["configured"])
            self.assertEqual({p["id"] for p in init_ai["providers"]}, {"openai", "anthropic", "gemini", "openai_compat"})

            # Gemini settings + SDK review_frames
            put_gem = self.client.put(
                "/api/ai/settings",
                json={"provider": "gemini", "api_key": "AIzaSecretUnitTest9876", "model": "gemini-4-neon"},
            ).json()
            self.assertEqual(put_gem["provider"], "gemini")
            self.assertTrue(put_gem["configured"])
            self.assertEqual(put_gem["key_hint"], "••••9876")
            self.assertEqual(put_gem["model"], "gemini-4-neon")
            self.assertNotIn("AIzaSecretUnitTest9876", _json.dumps(put_gem))

            ai_payload = {
                "mouse_visible": True,
                "event_assessment": "FOREPAW",
                "confidence": 0.91,
                "note": "Mellső mancs lecsúszása a fokról.",
                "points": [{"name": pt, "visible": True, "x": 500 + idx * 30, "y": 500} for idx, pt in enumerate(pose.POINTS)],
            }
            fake_client = mock.Mock()
            fake_client.interactions.create.return_value = mock.Mock(output_text=_json.dumps(ai_payload))
            ai_res = pose_ai.review_frames(a2, a2_vid, [2], apply=True, _client_override=fake_client)
            self.assertEqual((ai_res["provider"], ai_res["checked"], ai_res["applied_points"]), ("gemini", 1, 9))
            fixes_raw = _json.loads((a2 / pose.FIX_FILE).read_text(encoding="utf-8"))
            self.assertEqual(fixes_raw["who"], "AI (gemini/gemini-4-neon)")
            self.assertIn("2", fixes_raw["fixes"])

            # OpenAI settings + HTTP review_frames + API route
            put_oai = self.client.put(
                "/api/ai/settings",
                json={"provider": "openai", "api_key": "sk-openaiTest4321", "model": "gpt-4.1-mini"},
            ).json()
            self.assertEqual((put_oai["provider"], put_oai["key_hint"]), ("openai", "••••4321"))
            self.assertNotIn("sk-openaiTest4321", _json.dumps(put_oai))
            seen_http: list[tuple[str, dict[str, str], dict[str, object]]] = []

            def fake_oai_http(url: str, headers: dict[str, str], payload: dict[str, object], _t: int) -> dict[str, object]:
                seen_http.append((url, headers, payload))
                return {"choices": [{"message": {"content": _json.dumps(ai_payload)}}]}

            res_oai = pose_ai.review_frames(a2, a2_vid, [1], apply=True, _http_override=fake_oai_http)
            self.assertEqual((res_oai["provider"], res_oai["applied_points"]), ("openai", 9))
            self.assertTrue(seen_http[0][0].endswith("/chat/completions"))
            self.assertEqual(seen_http[0][1]["Authorization"], "Bearer sk-openaiTest4321")
            self.assertEqual(seen_http[0][2]["response_format"]["type"], "json_schema")  # type: ignore[index]

            with mock.patch("mousekinetics.modules.review.pose_ai._http_json", side_effect=fake_oai_http):
                r_ai = self.client.post("/api/review/pose/ai-check", json={"folder": str(a2), "frame": 1, "apply": True, "provider": "openai"})
                self.assertEqual(r_ai.status_code, 200, r_ai.text)
                self.assertEqual((r_ai.json()["provider"], r_ai.json()["checked"]), ("openai", 1))

            # Anthropic (tool_use output)
            self.client.put("/api/ai/settings", json={"provider": "anthropic", "api_key": "sk-ant-Test1111", "model": "claude-sonnet-4-20250514"})

            def fake_ant_http(url: str, headers: dict[str, str], payload: dict[str, object], _t: int) -> dict[str, object]:
                seen_http.append((url, headers, payload))
                return {"content": [{"type": "tool_use", "name": "submit_pose_review", "input": ai_payload}]}

            res_ant = pose_ai.review_frames(a2, a2_vid, [1], apply=True, _http_override=fake_ant_http)
            self.assertEqual((res_ant["provider"], res_ant["applied_points"]), ("anthropic", 9))
            self.assertEqual(seen_http[-1][1]["x-api-key"], "sk-ant-Test1111")

            # OpenAI-compatible local server (no API key required, markdown-fenced JSON response)
            put_loc = self.client.put(
                "/api/ai/settings",
                json={"provider": "openai_compat", "base_url": "http://localhost:11434/v1", "model": "qwen2.5vl:7b"},
            ).json()
            self.assertTrue(put_loc["configured"])
            self.assertTrue(put_loc["key_optional"])
            self.assertEqual(put_loc["source"], "local")

            def fake_loc_http(url: str, headers: dict[str, str], payload: dict[str, object], _t: int) -> dict[str, object]:
                seen_http.append((url, headers, payload))
                return {"choices": [{"message": {"content": "```json\n" + _json.dumps(ai_payload) + "\n```"}}]}

            res_loc = pose_ai.review_frames(a2, a2_vid, [2], apply=False, _http_override=fake_loc_http)
            self.assertEqual((res_loc["provider"], res_loc["checked"]), ("openai_compat", 1))
            self.assertNotIn("Authorization", seen_http[-1][1])

            # Clearing OpenAI key hides key while leaving Gemini isolated until cleared
            self.assertFalse(self.client.put("/api/ai/settings", json={"provider": "openai", "clear": True}).json()["configured"])
            self.assertTrue(self.client.put("/api/ai/settings", json={"provider": "gemini"}).json()["configured"])
            self.assertFalse(self.client.put("/api/ai/settings", json={"provider": "gemini", "clear": True}).json()["configured"])

        # Add more hand fixes on A2 so total corrected frames >= 4 for dataset build
        for fi in (0, 3, 4):
            self.assertEqual(self.client.put("/api/review/pose/fix", json={"folder": str(a2), "frame": fi, "point": "orr", "x": 55, "y": 60}).status_code, 200)
        tr_st = self.client.get("/api/review/pose/train").json()
        self.assertGreaterEqual(tr_st["samples"]["ladder"], 4)
        ds = pose_train.build_dataset(app_mod._project(), "ladder")
        self.assertGreaterEqual(ds["samples"], 4)
        self.assertTrue(Path(ds["yaml"]).is_file())
        lbl_files = list((Path(ds["dataset"]) / "labels" / "train").glob("*.txt"))
        self.assertTrue(lbl_files)
        tokens = lbl_files[0].read_text(encoding="utf-8").strip().split()
        self.assertEqual(len(tokens), 5 + 9 * 3)

        # 6. Pose kinematics integration in run_stats.stage and run_export
        self.client.put("/api/project/animals", json={"csv_text": "Egyed_ID;Csoport;Bevon\nA1;K;igen\nA2;Q;igen"})
        (a2 / pose.POSE_FILE).write_text(
            "Kepkocka;Ido_mp;" + ";".join(f"{p}_{c}" for p in pose.POINTS for c in ("x", "y", "c")) + "\n"
            + "#;fps=10.0000;meret=160x120;kivagas=0,0,160,120;mod=static;motor=MouseTracker + RoI Zoom\n"
            + "\n".join(
                f"{f[0] if False else idx};{f[0]};" + ";".join(f"{v:.2f}" if v is not None else "" for v in f[1:])
                for idx, f in enumerate(frames)
            ) + "\n",
            encoding="utf-8",
        )
        # Re-read frames timestamps matching A2's MERES_CSV (run 1: 0.5..2.0, run 2: 2.5..3.8)
        meas_hdr = ("Egyed_ID;Video_Fajl;Futas_Sorszam;Irany;Belepesi_Ido_mp;Kilepesi_Ido_mp;"
                    "Teljes_Athaladasi_Ido_mp;Netto_Mozgasi_Ido_mp;Melynyulasok_Szama;Mancs_Labhiba_Db;"
                    "Orr_Lenezes_Db;Melynyulasok_Idopontjai_mp;Megallasok_OsszIdeje_mp;Atlagsebesseg_cm_mp")
        (a2 / "egyed_A2_meresi_adatok.csv").write_text(
            meas_hdr + "\nA2;A2.avi;1;FORWARD;0.10;1.80;1.70;1.50;0;0;0;;0.10;8.0\n", encoding="utf-8-sig"
        )
        with mock.patch("mousekinetics.modules.review.pose.calibration", return_value=cal_mm):
            st_info = run_stats.stage(
                {"project": str(self.tmp / "p"), "sessions": ["t0"], "use_review": False},
                {"A1": "1", "A2": "2"},
                self.tmp / "p" / "statisztika" / "_bemenet",
            )
            self.assertIn("Gerinc_Szog_fok", st_info["pose_cols"])
            staged_csv = (self.tmp / "p" / "statisztika" / "_bemenet" / "letra" / "t0" / "Egyed_2_eredmenyek" / "egyed_2_meresi_adatok.csv").read_text(encoding="utf-8-sig")
            self.assertIn("Gerinc_Szog_fok", staged_csv.splitlines()[0])

            # a video whose scale is the stand-in (tartalek_40): its cm and cm/s values stay out of the statistics unless approved
            (self.lt / "_kalibracio").mkdir(exist_ok=True)
            (self.lt / "_kalibracio" / "kalibracio.csv").write_text(
                "Video;Kalibracio_forras;Skala_forras;FPS_forras;Visszaeses\nA2.avi;mozgo_kamera;tartalek_40;container;igen\n", encoding="utf-8-sig")

            def staged_speed(approve: bool) -> tuple[dict, str]:
                out = self.tmp / "p" / "statisztika" / ("_bemenet_ok" if approve else "_bemenet_no")
                info = run_stats.stage({"project": str(self.tmp / "p"), "sessions": ["t0"], "use_review": False,
                                        "approve_fallback_scale": approve}, {"A1": "1", "A2": "2"}, out)
                text = (out / "letra" / "t0" / "Egyed_2_eredmenyek" / "egyed_2_meresi_adatok.csv").read_text(encoding="utf-8-sig").splitlines()
                row = dict(zip(text[0].split(";"), text[1].split(";"), strict=False))
                return info, row["Atlagsebesseg_cm_mp"]

            info_no, speed_no = staged_speed(False)
            self.assertEqual(speed_no, "")
            self.assertEqual(info_no["fallback_scale_videos"], 1)
            self.assertGreater(info_no["fallback_scale_values_left_out"], 0)
            self.assertNotEqual(staged_speed(True)[1], "")

            ex_job = self.tmp / "ex_job.json"
            ex_job.write_text(_json.dumps({
                "project": str(self.tmp / "p"),
                "code": "EXP3",
                "sessions": [{"key": "t0", "name": "t0"}],
                "use_review": False,
                "formats": ["origin"],
            }), encoding="utf-8")
            with mock.patch.object(sys, "argv", ["run_export.py", str(ex_job)]):
                self.assertEqual(run_export.main(), 0)
            self.assertTrue((self.tmp / "p" / "export" / "origin" / "poz_Gerinc_Szog_fok.csv").is_file())

    def test_local_model_hybrid(self) -> None:
        import json as _json  # noqa: PLC0415
        from unittest import mock  # noqa: PLC0415

        app_mod = self.app_mod
        from mousekinetics.modules.review import ai_verdict, local_model, review  # noqa: PLC0415

        proj = app_mod._STATE["project"]
        a2 = self.lt / "Egyed_A2_eredmenyek"
        vid = self.lt / "_bemenet" / "A2.avi"
        # features come from a real pose file: finite numbers, one vector per event
        from mousekinetics.modules.review import pose  # noqa: PLC0415

        rows = []
        for i in range(40):
            pts = [f"{20.0 + i:.2f};{60.0:.2f};0.90" for _ in pose.POINTS]
            rows.append(f"{i};{i / 10.0};" + ";".join(pts))
        (a2 / pose.POSE_FILE).write_text(
            "Kepkocka;Ido_mp;" + ";".join(f"{q}_{c}" for q in pose.POINTS for c in ("x", "y", "c")) + "\n"
            + "#;fps=10.0000;meret=160x120;kivagas=0,0,160,120;mod=static;motor=test\n" + "\n".join(rows) + "\n", encoding="utf-8")
        real_feats = local_model.features(a2)
        self.assertEqual(len(real_feats), 2)
        self.assertTrue(all(len(v) == len(local_model.NAMES) and np.isfinite(v).all() for v in real_feats.values()))
        # too few decisions: the message says how many are missing
        with self.assertRaises(ValueError) as cm:
            local_model.train(proj)
        self.assertIn("kell még 20 valódi és 20 elvetett", str(cm.exception))
        rng = np.random.default_rng(1)
        n = len(local_model.NAMES)
        real = rng.normal(0.0, 0.3, (40, n)); real[:, 0] += 3.0
        fake = rng.normal(0.0, 0.3, (40, n)); fake[:, 0] += 0.2
        x = np.vstack([real, fake]); y = np.r_[np.ones(40), np.zeros(40)]
        with mock.patch.object(local_model, "training_set", return_value=(x, y)):
            st = local_model.train(proj)
        self.assertTrue(st["model"]["active"])
        self.assertGreaterEqual(st["model"]["cv"]["accuracy_sure"], 0.9)
        ids = [e["id"] for e in review.load_events(a2)["events"]]
        clear_real = [3.0] + [0.0] * (n - 1)
        feats = {ids[0]: clear_real, ids[1]: [1.6] + [0.0] * (n - 1)}
        with mock.patch.object(local_model, "features", return_value=feats):
            pred = local_model.predict(proj, a2)
        self.assertEqual(pred[ids[0]]["verdict"], "ok")
        self.assertEqual(pred[ids[1]]["verdict"], "unsure")
        # hybrid: the clear event is decided locally, only the unclear one goes to the vision model
        sent: list[int] = []

        def fake_http(url: str, headers: dict[str, str], payload: dict[str, object], _t: int) -> dict[str, object]:
            sent.append(1)
            return {"choices": [{"message": {"content": _json.dumps({"verdict": "REJECT", "seen": "NONE", "confidence": 0.9, "note": "x"})}}]}

        self.client.put("/api/ai/settings", json={"provider": "openai", "api_key": "sk-test1234", "model": "gpt-4.1-mini"})
        with mock.patch.object(local_model, "features", return_value=feats):
            res = ai_verdict.verify_events(a2, vid, project=proj, confirm_upload=True, _http_override=fake_http)
        self.assertEqual((res["local"], res["checked"], len(sent)), (1, 1, 1))
        v = ai_verdict.load(a2)["verdicts"]
        self.assertEqual((v[ids[0]]["model"], v[ids[0]]["verdict"]), ("helyi", "ok"))
        self.assertEqual(v[ids[1]]["verdict"], "no")
        self.assertEqual(self.client.get("/api/review/local-model").status_code, 200)

    def test_ai_verdict_flow(self) -> None:
        import json as _json  # noqa: PLC0415
        from unittest import mock  # noqa: PLC0415

        from mousekinetics.modules.review import ai_verdict, review  # noqa: PLC0415

        a2 = self.lt / "Egyed_A2_eredmenyek"
        vid = self.lt / "_bemenet" / "A2.avi"
        seen: list[dict[str, object]] = []
        answers = iter([
            {"verdict": "CONFIRM", "seen": "HINDPAW", "confidence": 0.9, "note": "Lecsúszik."},
            {"verdict": "REJECT", "seen": "NONE", "confidence": 0.4, "note": "Nem egyértelmű."},
        ])

        def fake_http(url: str, headers: dict[str, str], payload: dict[str, object], _t: int) -> dict[str, object]:
            seen.append(payload)
            return {"choices": [{"message": {"content": _json.dumps(next(answers))}}]}

        self.client.put("/api/ai/settings", json={"provider": "openai", "api_key": "sk-test1234", "model": "gpt-4.1-mini"})
        with self.assertRaises(ai_verdict.ConsentRequired):  # remote provider: no frames leave without consent
            ai_verdict.verify_events(a2, vid, _http_override=fake_http)
        self.assertEqual(seen, [])
        res = ai_verdict.verify_events(a2, vid, confirm_upload=True, _http_override=fake_http)
        self.assertEqual(res["checked"], 2)
        content = seen[0]["messages"][0]["content"]  # type: ignore[index]
        self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
        self.assertNotIn("A2", content[0]["text"])  # no animal id in the prompt
        v = ai_verdict.load(a2)["verdicts"]
        ids = [e["id"] for e in review.load_events(a2)["events"]]
        self.assertEqual(v[ids[0]]["verdict"], "ok")
        self.assertEqual(v[ids[1]]["verdict"], "unsure")  # low confidence -> unsure
        # the person's decisions stay untouched; detail carries the suggestions
        det = self.client.get("/api/review/subject", params={"folder": str(a2)}).json()
        self.assertEqual(det["decisions"], {})
        self.assertEqual(det["ai_verdicts"][ids[0]]["verdict"], "ok")
        # accept: only the sure verdict becomes a decision
        r = self.client.post("/api/review/ai-verdict/accept", json={"folder": str(a2)}).json()
        self.assertEqual(r["accepted"], 1)
        self.assertEqual(r["detail"]["decisions"], {ids[0]: "ok"})
        self.assertEqual(r["compare"]["n"], 0)  # accepted from the AI: not counted as agreement
        # a human decision is compared with the AI verdict
        self.client.put("/api/review/subject", json={"folder": str(a2), "decisions": {ids[0]: "ok", ids[1]: "no"}, "added": [], "types": {}, "reviewer": "x"})
        d2 = ai_verdict.load(a2)
        d2["accepted"] = []
        ai_verdict._save(a2, d2)
        self.assertEqual(ai_verdict.compare(a2), {"n": 1, "agree": 1, "ai_confirm_human_no": 0, "ai_reject_human_ok": 0, "unsure": 1})
        # local server needs no confirmation and no key
        self.client.put("/api/ai/settings", json={"provider": "openai_compat", "base_url": "http://localhost:11434/v1", "model": "q"})
        answers2 = iter([{"verdict": "REJECT", "seen": "NONE", "confidence": 85, "note": "ok"}])
        with mock.patch("mousekinetics.modules.review.pose_ai._http_json", side_effect=lambda *a: {"choices": [{"message": {"content": _json.dumps(next(answers2))}}]}):
            res = ai_verdict.verify_events(a2, vid, event_ids=[ids[0]], only_open=False)
        self.assertEqual(res["ai"]["verdicts"][ids[0]]["confidence"], 0.85)  # percent scale tolerated
        # hot plate is not supported
        hp = self.tmp / "p" / "eredmenyek" / "hotpad" / "t0" / "Egyed_B1_hotpad"
        with self.assertRaises(ValueError):
            ai_verdict.verify_events(hp, vid, confirm_upload=True, _http_override=fake_http)


class TestBundledEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_eng_"))
        self.env = mock.patch.dict("os.environ", {"MKS_SETTINGS_DIR": str(self.tmp)})
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_bundled_engine_is_the_default(self) -> None:
        import json as _json  # noqa: PLC0415
        import py_compile  # noqa: PLC0415

        from mousekinetics.modules.analysis import engine  # noqa: PLC0415

        e = engine.find_engine()
        self.assertIsNotNone(e)
        self.assertTrue(e.bundled)
        info = _json.loads((engine.BUNDLED_DIR / "engine_version.json").read_text(encoding="utf-8"))
        self.assertEqual(e.version, info["version"])
        for rel in info["files"]:  # everything the sync tool copies is there
            self.assertTrue((engine.BUNDLED_DIR / rel).is_file(), rel)
            if rel.endswith(".py"):
                py_compile.compile(str(engine.BUNDLED_DIR / rel), cfile=str(self.tmp / "x.pyc"), doraise=True)
        ext = self.tmp / "MA"
        (ext / "scripts").mkdir(parents=True)
        for f in engine.REQUIRED:
            (ext / f).write_text("", encoding="utf-8")
        self.assertFalse(engine.set_engine_folder(str(ext)).bundled)
        self.assertEqual(engine.find_engine().folder, ext.resolve())
        engine.use_bundled()
        self.assertTrue(engine.find_engine().bundled)

    def test_bundled_engine_matches_its_pin(self) -> None:
        import importlib.util as _ilu  # noqa: PLC0415
        import json as _json  # noqa: PLC0415

        from mousekinetics.modules.analysis import engine  # noqa: PLC0415

        spec = _ilu.spec_from_file_location("sync_engine", Path(__file__).resolve().parents[1] / "tools" / "sync_engine.py")
        sync = _ilu.module_from_spec(spec)
        spec.loader.exec_module(sync)
        info = _json.loads((engine.BUNDLED_DIR / "engine_version.json").read_text(encoding="utf-8"))
        self.assertEqual(sync.verify(engine.BUNDLED_DIR), [], "a bundled engine file was edited by hand: change MouseAnalyzer and re-sync")
        self.assertEqual(set(info["sha256"]), set(info["files"]))
        self.assertRegex(info["commit"], r"^[0-9a-f]{40}$")
        (self.tmp / "pin").mkdir()
        for rel in ("engine_version.json", "LICENSE"):
            (self.tmp / "pin" / rel).write_bytes((engine.BUNDLED_DIR / rel).read_bytes())
        broken = _json.loads((self.tmp / "pin" / "engine_version.json").read_text(encoding="utf-8"))
        broken["files"] = ["LICENSE"]
        broken["sha256"] = {"LICENSE": "0" * 64}
        (self.tmp / "pin" / "engine_version.json").write_text(_json.dumps(broken), encoding="utf-8")
        self.assertEqual(sync.verify(self.tmp / "pin"), ["changed: LICENSE"])
        (self.tmp / "pin" / "LICENSE").write_bytes(b"x\r\n" * 3)
        broken["sha256"] = {"LICENSE": sync.digest("LICENSE", b"x\n" * 3)}
        (self.tmp / "pin" / "engine_version.json").write_text(_json.dumps(broken), encoding="utf-8")
        self.assertEqual(sync.verify(self.tmp / "pin"), [], "a Windows (CRLF) checkout must still match the pin")

    def test_missing_packages_and_installer(self) -> None:
        from mousekinetics.modules.analysis import engine  # noqa: PLC0415

        miss = engine.missing_packages()
        self.assertTrue(set(miss) <= set(engine.PACKAGES.values()))
        self.assertEqual(engine.missing_packages("/nincs/ilyen/python"), list(engine.PACKAGES.values()))
        inst = engine.Installer()
        with mock.patch.object(engine, "REQUIREMENTS_FILE", self.tmp / "nincs.txt"), \
                mock.patch.object(engine, "locked_requirements", return_value=None):  # never the real pinned install
            inst.start(sys.executable, ["--version"])  # harmless pip call stands in for an install
            inst.wait(120)
        st = inst.status()
        self.assertIn(st["state"], ("kész", "hiba"))
        self.assertTrue(st["log"][0].startswith(sys.executable))


def _have(*mods: str) -> bool:
    import importlib.util  # noqa: PLC0415

    return all(importlib.util.find_spec(m) is not None for m in mods)


@unittest.skipUnless(_have("pandas", "scipy", "matplotlib"), "a statisztikához pandas, scipy és matplotlib kell")
class TestStats(unittest.TestCase):
    """End to end on a small invented project: two groups, one changes between the sessions."""

    def setUp(self) -> None:
        import json as _json  # noqa: PLC0415
        import random  # noqa: PLC0415

        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        self.tmp = Path(tempfile.mkdtemp(prefix="mks_stat_"))
        self.env = mock.patch.dict("os.environ", {"MKS_SETTINGS_DIR": str(self.tmp / "settings")})
        self.env.start()
        app_mod._STATE["project"] = None
        self.app_mod = app_mod
        self.client = TestClient(app_mod.app)
        root = self.tmp / "p"
        r = self.client.post("/api/project/create", json={"folder": str(root), "name": "P", "code": "ST", "tests": ["letra", "hotpad"],
                                                          "sessions": [{"name": "t0", "date": "2027-01-04"},
                                                                       {"name": "t1", "date": "2027-01-18"}]})
        self.assertEqual(r.status_code, 200, r.text)
        rnd = random.Random(7)
        animals = [(f"A{i}", "K" if i <= 6 else "Q") for i in range(1, 13)] + [("Kontroll-x", "K")]
        tab = "Egyed_ID;Csoport;Bevon;Megjegyzes\n" + "\n".join(f"{a};{g};igen;" for a, g in animals)
        self.client.put("/api/project/animals", json={"csv_text": tab})
        hdr = ("Egyed_ID;Video_Fajl;Futas_Sorszam;Irany;Belepesi_Ido_mp;Kilepesi_Ido_mp;Teljes_Athaladasi_Ido_mp;Netto_Mozgasi_Ido_mp;"
               "Melynyulasok_Szama;Mancs_Labhiba_Db;Orr_Lenezes_Db;Melynyulasok_Idopontjai_mp;Megallasok_OsszIdeje_mp;Atlagsebesseg_cm_mp")
        for sess in ("t0", "t1"):
            hp = ["Egyed_ID;Video_Fajl;Kezdes_t0_mp;Veg_t_end_mp;Allat_Ideje_mp;Allat_Ideje_Forras"]
            for a, g in animals:
                d = root / "eredmenyek" / "letra" / sess / f"Egyed_{a}_eredmenyek"
                d.mkdir(parents=True)
                rows = [hdr]
                for run in (1, 2, 3):
                    slow = 1.8 if (g == "Q" and sess == "t1") else 1.0
                    t = round((10 + rnd.random() * 4) * slow, 2)
                    paw = rnd.randint(0, 2) + (2 if g == "Q" and sess == "t1" else 0)
                    t0 = 5 + run * 20
                    dips = ", ".join(f"{t0 + 1 + k * 0.5:.2f}s[PAW]" for k in range(paw))
                    rows.append(f"{a};{a}.mp4;{run};FORWARD;{t0};{t0 + t};{t};{t * 0.8:.2f};{paw};{paw};0;{dips};{rnd.random() * 3:.2f};{60 / t:.2f}")
                (d / f"egyed_{a}_meresi_adatok.csv").write_text("﻿" + "\n".join(rows) + "\n", encoding="utf-8")
                tt = round(rnd.uniform(5, 20) if g == "K" else rnd.uniform(3, 12), 2)
                hp.append(f"{a};{a}.mp4;1;{tt + 1};{tt};Levétel")
            hd = root / "eredmenyek" / "hotpad" / sess
            hd.mkdir(parents=True)
            (hd / "Hotpad_Osszesito.csv").write_text("﻿" + "\n".join(hp) + "\n", encoding="utf-8")
        # review: one slip of A7 at t1 rejected, one missed slip added
        from mousekinetics.modules.review import review  # noqa: PLC0415

        f = root / "eredmenyek" / "letra" / "t1" / "Egyed_A7_eredmenyek"
        ev = [e for e in review.load_events(f)["events"] if e["run"] == 1]
        self.a7_run1 = len(ev)
        (f / "atnezes.json").write_text(_json.dumps({"decisions": {ev[0]["id"]: "no"},
                                                     "added": [{"t": 30.0, "run": 1}, {"t": 31.0, "run": 1}]}), encoding="utf-8")
        self.root = root

    def tearDown(self) -> None:
        self.app_mod._STATE["project"] = None
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_primary_endpoint_is_part_of_the_plan(self) -> None:
        from mousekinetics.modules.stats import stats as st_mod  # noqa: PLC0415

        base = {"sessions": ["t0"], "color": "Csoport", "facet": "", "use_review": True, "covariate": "",
                "comparisons": [{"factor": "Csoport", "type": "categorical"}]}
        old = st_mod.plan_hash(base)
        self.assertEqual(st_mod.plan_hash({**base, "primary": ""}), old)  # plans locked before the primary endpoint existed keep their fingerprint
        self.assertNotEqual(st_mod.plan_hash({**base, "primary": "Hibas_Lepes_Db"}), old)
        opts = [o["value"] for o in st_mod.primary_options()]
        self.assertEqual(opts[0], "Hibas_Lepes_Db")
        self.assertEqual(opts[-1], "hotpad")
        r = self.client.put("/api/stats/settings", json={**base, "primary": "nem_letezik"})
        self.assertEqual(r.json()["settings"]["primary"], "")
        r = self.client.put("/api/stats/settings", json={**base, "primary": "Hibas_Lepes_Db"})
        self.assertEqual(r.json()["settings"]["primary"], "Hibas_Lepes_Db")

    def test_overview_settings_run_results(self) -> None:
        st = self.client.get("/api/stats").json()
        self.assertEqual([(o["session"], o["letra"], o["hotpad"]) for o in st["overview"]], [("t0", 13, 13), ("t1", 13, 13)])
        self.assertEqual(st["settings"]["comparisons"], [{"factor": "Csoport", "type": "categorical"}])
        self.assertEqual(self.client.post("/api/stats/run", json={"sessions": [], "comparisons": []}).status_code, 400)
        for day, base in (("2027-01-05", 20.0), ("2027-01-17", 22.0)):  # journal weights near the session dates
            vals = {f"A{i}": {"testsuly": str(base + i * 0.3)} for i in range(1, 13)}
            self.assertEqual(self.client.put("/api/journal/day", json={"date": day, "values": vals}).status_code, 200)
        body = {"sessions": ["t0", "t1"], "comparisons": [{"factor": "Csoport", "type": "categorical"}], "color": "Csoport",
                "facet": "", "use_review": True, "covariate": "testsuly"}
        with mock.patch.object(self.app_mod._STATS_API, "_stats_packages", return_value=[]):
            no_primary = self.client.post("/api/stats/run", json=body)  # the endpoint has to be fixed before the run
            self.assertEqual(no_primary.status_code, 400)
            self.assertIn("elsődleges végpont", no_primary.json()["detail"])
            self.assertIn("hotpad", [o["value"] for o in st["primary_options"]])
            r = self.client.post("/api/stats/run", json={**body, "primary": "Teljes_Athaladasi_Ido_mp"})
        self.assertEqual(r.status_code, 200, r.text)
        self.app_mod._STATS.wait(240)
        out = self.client.get("/api/stats/status").json()
        self.assertEqual(out["runner"]["state"], "kész", "\n".join(out["runner"]["log"]))
        res = out["results"]
        self.assertTrue(res["ready"])
        self.assertTrue(res["report"].endswith(".pdf"))
        self.assertIn("hotpad_kaplan_meier.png", res["figures"])
        self.assertTrue(any(f.startswith("kovarians_") for f in res["figures"]), res["figures"])
        self.assertIn("kovariáns a naplóból", "\n".join(out["runner"]["log"]))
        speed = next(t for t in res["tests"] if t["mutato"].startswith("Teljes"))
        self.assertLess(float(speed["q"]), 0.05)  # the group that slowed down at t1 is found
        self.assertEqual(res["summary"]["primary"], "Teljes_Athaladasi_Ido_mp")
        self.assertIn("hatasmeret_szoveg", speed)
        rec = json.loads((self.root / "statisztika" / "jegyzokonyv.json").read_text(encoding="utf-8"))
        self.assertEqual(rec["primary"], "Teljes_Athaladasi_Ido_mp")  # fixed before the run, in the audit record
        self.assertIn("teljes áthaladási idő", self.client.get("/api/audit/methods", params={"lang": "hu"}).json()["text"])
        self.assertEqual(res["summary"]["reviewed"], 1)
        # IDs come back as the studio's own, the unusual one through a temporary number
        futas = (self.root / "statisztika" / "letra_futasok.csv").read_text(encoding="utf-8-sig")
        self.assertIn("Kontroll-x;", futas)
        self.assertNotIn("9001", futas)
        a7 = [ln.split(";") for ln in futas.splitlines() if ln.startswith("A7;") and ";t1;" in ln]
        head = futas.splitlines()[0].split(";")
        run1 = next(r for r in a7 if r[head.index("Futas_Sorszam")] == "1")
        self.assertEqual(int(float(run1[head.index("Mancs_Labhiba_Db")])), self.a7_run1 - 1 + 2)  # 1 rejected, 2 added
        st_ev = [e for e in self.client.get("/api/audit").json()["events"] if e["action"] == "statisztika"]
        self.assertEqual(st_ev[0]["details"]["summary"]["versions"]["stats_engine"], __import__("mousekinetics.engine.stats_engine", fromlist=["x"]).STATS_ENGINE_VERSION)
        self.assertTrue((self.root / "statisztika" / "jegyzokonyv.json").is_file())
        pdf = self.client.get("/api/stats/file", params={"name": res["report"]})
        self.assertEqual((pdf.status_code, pdf.headers["content-type"]), (200, "application/pdf"))
        self.assertEqual(self.client.get("/api/stats/file", params={"name": "../allatok.csv"}).status_code, 404)
        # export of the same project: Excel, OriginPro tables and figures
        if not _have("openpyxl"):
            return
        body = {"formats": ["excel", "origin", "figures"], "figure_formats": ["svg", "png"], "width_mm": 85, "font_pt": 8}
        with mock.patch.object(self.app_mod.ana_engine, "missing_packages", return_value=[]):
            r = self.client.post("/api/export/run", json=body)
        self.assertEqual(r.status_code, 200, r.text)
        self.app_mod._EXPORT.wait(240)
        st = self.client.get("/api/export/status").json()
        self.assertEqual(st["runner"]["state"], "kész", "\n".join(st["runner"]["log"]))
        names = [f["name"] for f in st["files"]["files"]]
        self.assertIn("ST_osszesito.xlsx", names)
        self.assertIn("origin/letra_Mancs_Labhiba_Db.csv", names)
        self.assertIn("abrak/letra_Teljes_Athaladasi_Ido_mp.svg", names)
        import openpyxl  # noqa: PLC0415

        wb = openpyxl.load_workbook(self.root / "export" / "ST_osszesito.xlsx")
        self.assertEqual(wb.sheetnames[:4], ["Állatok", "Létra futások", "Létra állatátlagok", "Hotpad"])
        self.assertIn("Statisztika", wb.sheetnames)
        self.assertIn("Jegyzőkönyv", wb.sheetnames)
        ws = wb["Létra futások"]
        head = [c.value for c in ws[1]]
        a7 = [row for row in ws.iter_rows(min_row=2, values_only=True) if row[0] == "A7" and row[2] == "t1" and row[3] == 1][0]
        self.assertEqual(a7[head.index("Mancs_Labhiba_Db")], self.a7_run1 - 1 + 2)  # the review counts here too
        self.assertIsInstance(a7[head.index("Teljes_Athaladasi_Ido_mp")], float)
        origin = (self.root / "export" / "origin" / "letra_Mancs_Labhiba_Db.csv").read_text(encoding="utf-8").splitlines()
        self.assertEqual(origin[:3], ["Egyed_ID,Csoport,t0,t1", ",,count,count", ",,Foot faults per run,Foot faults per run"])
        svg = self.client.get("/api/export/file", params={"name": "abrak/letra_Teljes_Athaladasi_Ido_mp.svg"})
        self.assertEqual((svg.status_code, svg.headers["content-type"].split(";")[0]), (200, "image/svg+xml"))
        self.assertEqual(self.client.get("/api/export/file", params={"name": "../allatok.csv"}).status_code, 404)


class TestJournal(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        self.tmp = Path(tempfile.mkdtemp(prefix="mks_jr_"))
        app_mod._STATE["project"] = None
        self.client = TestClient(app_mod.app)
        self.client.post("/api/project/create", json={"folder": str(self.tmp / "p"), "name": "P", "code": "J1", "tests": ["letra"],
                                                      "sessions": [{"name": "t0", "date": "2027-02-01"}]})
        self.client.put("/api/project/animals", json={"csv_text": "Egyed_ID;Csoport;Bevon\nA1;K;igen\nA2;Q;igen\nA3;Q;nem"})

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_dictation(self) -> None:
        self.client.put("/api/project/animals", json={"csv_text": "Egyed_ID;Csoport;Bevon\n13;K;igen\n7;Q;igen\nB2;Q;igen"})
        self.client.put("/api/journal/quantities", json={"quantities": [
            {"name": "Testsúly", "unit": "g"}, {"name": "Mért érték", "unit": "mmol/l"}]})

        def parse(text: str) -> dict:
            return self.client.post("/api/journal/parse", json={"text": text}).json()

        r = parse("13-as állat 14,34 érték, 20 tömeg")
        self.assertEqual((r["animal"], r["values"], r["problems"]), ("13", {"mert_ertek": 14.34, "testsuly": 20.0}, []))
        r = parse("Állat 7 tömeg 21,5 mért érték 9.1")  # label first, dot decimals, two-word label
        self.assertEqual((r["animal"], r["values"]), ("7", {"testsuly": 21.5, "mert_ertek": 9.1}))
        r = parse("7 14 egész 34 érték 20 súly")  # spoken decimal point, no marker word
        self.assertEqual((r["animal"], r["values"]), ("7", {"mert_ertek": 14.34, "testsuly": 20.0}))
        r = parse("B 2 20 14,3")  # letter + number spoken apart, only numbers: in column order
        self.assertEqual((r["animal"], r["values"]), ("B2", {"testsuly": 20.0, "mert_ertek": 14.3}))
        self.assertEqual(parse("99-es állat 20 tömeg")["problems"], ["Ismeretlen állat: 99"])
        self.assertIsNone(parse("20 tömeg")["animal"])
        self.assertTrue(parse("13 állat 20 tömeg 30")["problems"])  # a number without its name
        self.assertTrue(parse("13 állat 20 tömeg 21 tömeg")["problems"])  # the same quantity twice
        # it only reads: nothing is stored until the day is saved
        self.assertEqual(self.client.get("/api/journal/day", params={"date": "2027-02-01"}).json()["values"], {})

    def test_life_status(self) -> None:
        from mousekinetics.core import animals  # noqa: PLC0415

        dead = {"Egyed_ID": "A2", "Allapot": "elhullott", "Allapot_datum": "2027-02-05"}
        late = {"Egyed_ID": "A4", "Bevetel_datum": "2027-02-03"}
        self.assertTrue(animals.active_on(dead, "2027-02-01"))
        self.assertFalse(animals.active_on(dead, "2027-02-05"))
        self.assertFalse(animals.active_on(dead, ""))
        self.assertFalse(animals.active_on(late, "2027-02-01"))
        self.assertTrue(animals.active_on(late, "2027-02-04"))
        self.client.put("/api/project/animals", json={"csv_text": "Egyed_ID;Csoport;Bevon;Allapot;Allapot_datum;Allapot_ok\n"
                                                      "A1;K;igen;;;\nA2;Q;igen;elhullott;2027-02-05;ketrecben\nA3;Q;nem;;;"})
        self.assertEqual(self.client.get("/api/journal/day", params={"date": "2027-02-06"}).json()["inactive"],
                         {"A2": "Elhullott (2027-02-05)"})
        self.assertEqual(self.client.get("/api/journal/day", params={"date": "2027-02-01"}).json()["inactive"], {})
        # a card seen during recording for an animal not in the table can be added
        p = self.client.post("/api/project/animals/add", json={"id": "A9", "group": "K"}).json()
        self.assertIn("A9", [r["Egyed_ID"] for r in p["animals"]])
        self.assertEqual(self.client.post("/api/project/animals/add", json={"id": "a9"}).status_code, 409)
        events = [e["details"].get("event") for e in self.client.get("/api/audit").json()["events"] if e["action"] == "allat"]
        self.assertEqual(sorted(events), ["elhullott", "uj"])
        self.assertEqual([e["animal"] for e in self.client.get("/api/stats").json()["life_events"]], ["A2", "A9"])

    def test_quantities_days_flags_series_export(self) -> None:
        st = self.client.get("/api/journal").json()
        self.assertEqual([q["key"] for q in st["quantities"]], ["testsuly"])
        self.assertEqual([a["id"] for a in st["animals"]], ["A1", "A2"])  # excluded animal not listed
        r = self.client.put("/api/journal/quantities", json={"quantities": [
            {"key": "testsuly", "name": "Testsúly", "unit": "g", "change_pct": 10},
            {"name": "Hőmérséklet", "unit": "°C", "min": 35.5, "max": 38.5}]})
        self.assertEqual([q["key"] for q in r.json()["quantities"]], ["testsuly", "homerseklet"])
        self.assertEqual(self.client.put("/api/journal/quantities", json={"quantities": [{"name": "X", "min": 5, "max": 1}]}).status_code, 400)

        self.client.put("/api/journal/day", json={"date": "2027-01-25", "values": {"A1": {"testsuly": "20,0"}, "A2": {"testsuly": "21"}}})
        d = self.client.put("/api/journal/day", json={"date": "2027-02-01", "recorder": "ZM",
                                                      "values": {"A1": {"testsuly": "23,5", "homerseklet": "37,1"}}}).json()
        self.assertEqual(d["values"]["A1"], {"testsuly": 23.5, "homerseklet": 37.1})
        self.assertEqual(d["previous"]["A1"]["testsuly"], {"date": "2027-01-25", "value": 20.0})
        from mousekinetics.modules.journal import journal  # noqa: PLC0415

        q = {"min": None, "max": None, "change_pct": 10}
        self.assertEqual(journal.flags(q, 23.5, 20.0), ["+18% az előzőhöz képest"])
        self.assertEqual(journal.flags({"min": 35.5, "max": 38.5}, 39.0, None), ["a normál tartomány fölött"])
        # empty value deletes; bad input is refused
        self.client.put("/api/journal/day", json={"date": "2027-02-01", "values": {"A1": {"homerseklet": ""}}})
        self.assertNotIn("homerseklet", self.client.get("/api/journal/day", params={"date": "2027-02-01"}).json()["values"]["A1"])
        self.assertEqual(self.client.put("/api/journal/day", json={"date": "2027-02-01", "values": {"A1": {"testsuly": "sok"}}}).status_code, 400)
        self.assertEqual(self.client.put("/api/journal/day", json={"date": "2027-02-01", "values": {"Z9": {"testsuly": "1"}}}).status_code, 400)
        self.assertEqual(self.client.get("/api/journal/day", params={"date": "02/01/2027"}).status_code, 400)

        ser = self.client.get("/api/journal/series", params={"q": "testsuly"}).json()
        self.assertEqual(ser["series"]["A1"], [["2027-01-25", 20.0], ["2027-02-01", 23.5]])
        self.assertEqual(ser["groups"], {"A1": "K", "A2": "Q"})
        self.assertEqual(self.client.get("/api/journal").json()["dates"], ["2027-02-01", "2027-01-25"])
        csv_text = self.client.get("/api/journal/export.csv").text
        self.assertIn("Datum;Egyed_ID;Csoport;Testsúly (g);Hőmérséklet (°C)", csv_text)
        self.assertIn("2027-02-01;A1;K;23,5;", csv_text)
        from mousekinetics.core.project import open_project  # noqa: PLC0415

        p = open_project(self.tmp / "p")
        self.assertEqual(journal.nearest_values(p, "testsuly", "2027-01-30"), {"A1": 23.5, "A2": 21.0})
        self.assertEqual(journal.nearest_values(p, "testsuly", "2027-03-30"), {})


class TestAudit(unittest.TestCase):
    def test_log_coalesce_fingerprint_export(self) -> None:
        from mousekinetics.core import audit  # noqa: PLC0415

        tmp = Path(tempfile.mkdtemp(prefix="mks_audit_"))
        try:
            with mock.patch.dict("os.environ", {"MKS_SETTINGS_DIR": str(tmp / "s")}):
                audit.log(tmp, "naplo", {"date": "2027-01-01", "cells": 1}, who="ZM", key="2027-01-01")
                audit.log(tmp, "naplo", {"date": "2027-01-01", "cells": 5}, who="ZM", key="2027-01-01")
                audit.log(tmp, "naplo", {"date": "2027-01-01", "cells": 6}, who="KA", key="2027-01-01")  # other person: new entry
                ev = audit.read(tmp)
                self.assertEqual([(e["who"], e["details"]["cells"]) for e in ev], [("ZM", 5), ("KA", 6)])
                self.assertIn("first_time", ev[0])
                self.assertEqual(audit.summary_text(ev[0]), "2027-01-01: 5 érték")
                f = tmp / "v.bin"
                f.write_bytes(b"a" * (9 * 1024 * 1024))
                fp1 = audit.fingerprint(f)
                f.write_bytes(b"a" * (9 * 1024 * 1024 - 1) + b"b")
                self.assertNotEqual(fp1, audit.fingerprint(f))
                self.assertIn("No analysis has been logged", audit.methods_text(tmp))
                self.assertIn("még nincs", audit.methods_text(tmp, "hu"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestBackup(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        self.tmp = Path(tempfile.mkdtemp(prefix="mks_bk_"))
        self.env = mock.patch.dict("os.environ", {"MKS_SETTINGS_DIR": str(self.tmp / "settings")})
        self.env.start()
        app_mod._STATE["project"] = None
        self.client = TestClient(app_mod.app)
        self.client.post("/api/project/create", json={"folder": str(self.tmp / "p"), "name": "Mentés próba", "code": "B1",
                                                      "tests": ["letra"], "sessions": [{"name": "t0", "date": "2027-02-01"}]})
        self.client.put("/api/project/animals", json={"csv_text": "Egyed_ID;Csoport\nA1;K"})

    def tearDown(self) -> None:
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _age(self, folder: Path, seconds: float) -> None:
        t = int(time.time() - seconds)
        for f in [folder] if folder.is_file() else folder.rglob("*"):
            if f.is_file():
                os.utime(f, (t, t))

    def test_sync_versions_and_restore(self) -> None:
        from mousekinetics.core import backup  # noqa: PLC0415

        proj = self.tmp / "p"
        (proj / "eredmenyek" / "letra" / "t0" / "Egyed_A1_eredmenyek").mkdir(parents=True)
        res = proj / "eredmenyek" / "letra" / "t0" / "Egyed_A1_eredmenyek" / "A1_letra_hibak.csv"
        res.write_text("v1", encoding="utf-8")
        (proj / "eredmenyek" / "letra" / "t0" / "_bemenet").mkdir()
        (proj / "eredmenyek" / "letra" / "t0" / "_bemenet" / "x.mp4").write_bytes(b"0" * 10)
        (proj / "felvetelek" / "t0").mkdir(parents=True)
        (proj / "felvetelek" / "t0" / "B1_letra_t0_A1_p1.mp4").write_bytes(b"0" * 100)
        (proj / "felvetelek.csv").write_text("Fajl\n", encoding="utf-8")
        self._age(proj, 10)
        # default folder: Documents/MouseKinetics mentés
        st = self.client.get("/api/backup").json()
        self.assertTrue(st["root"].endswith(backup.BACKUP_DIR_NAME))
        dest_root = self.tmp / "mentes"
        st = self.client.put("/api/backup/settings", json={"folder": str(dest_root)}).json()
        self.assertEqual(Path(st["this_project"]), dest_root / "B1_Mentes-proba")
        self.assertEqual(self.client.put("/api/backup/settings", json={"folder": str(proj / "x")}).status_code, 400)
        st = self.client.post("/api/backup/run").json()
        dest = Path(st["this_project"])
        self.assertEqual((dest / res.relative_to(proj)).read_text(encoding="utf-8"), "v1")
        self.assertTrue((dest / "allatok.csv").is_file() and (dest / "felvetelek.csv").is_file())
        self.assertFalse((dest / "felvetelek" / "t0" / "B1_letra_t0_A1_p1.mp4").exists())  # raw videos only on request
        self.assertFalse((dest / "eredmenyek" / "letra" / "t0" / "_bemenet").exists())
        self.assertEqual(st["backups"][0]["code"], "B1")
        # unchanged: nothing copied; changed after an hour: the earlier copy is kept
        self.assertEqual(backup.sync(proj, dest)["copied"], 0)
        self._age(proj, 7200)
        self._age(dest, 7200)
        res.write_text("v2", encoding="utf-8")
        self._age(res, 10)
        r = backup.sync(proj, dest)
        self.assertEqual((r["copied"], r["kept_old"]), (1, 1))
        olds = list((dest / backup.OLD_DIR).rglob("A1_letra_hibak.csv"))
        self.assertEqual(olds[0].read_text(encoding="utf-8"), "v1")
        # a file still being written waits for the next pass
        res.write_text("v3", encoding="utf-8")
        self.assertEqual(backup.sync(proj, dest)["busy"], 1)
        # videos too, when asked
        self.client.put("/api/backup/settings", json={"videos": True})
        self.client.post("/api/backup/run")
        self.assertTrue((dest / "felvetelek" / "t0" / "B1_letra_t0_A1_p1.mp4").is_file())
        # restore into a new folder and open it there
        self.assertEqual(self.client.post("/api/backup/restore", json={"backup": str(dest), "target": str(proj)}).status_code, 400)
        r = self.client.post("/api/backup/restore", json={"backup": str(dest), "target": str(self.tmp / "vissza")}).json()
        self.assertEqual(r["project"]["code"], "B1")
        self.assertTrue((self.tmp / "vissza" / res.relative_to(proj)).is_file())
        self.assertFalse((self.tmp / "vissza" / backup.OLD_DIR).exists())
        self.assertEqual(self.client.get("/api/project").json()["folder"], str((self.tmp / "vissza").resolve()))


class TestImageChecks(unittest.TestCase):
    @staticmethod
    def ladder(spacing: int = 30) -> np.ndarray:
        img = np.full((480, 1280, 3), 170, np.uint8)
        for x in range(0, 1280, spacing):
            cv2.rectangle(img, (x, 150), (x + 6, 330), (40, 40, 40), -1)
        cv2.putText(img, "MKS", (100, 100), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 0), 3)
        return img

    def test_checks(self) -> None:
        from mousekinetics.modules.record import quality as q  # noqa: PLC0415

        img = self.ladder()
        m = q.QualityMonitor(nominal_fps=30)
        states = {c["key"]: c["state"] for c in m.check(img, 0.0)["checks"]}
        self.assertEqual(states, {"focus": "ok", "light": "ok", "shake": "ok"})
        self.assertEqual(m.check(cv2.GaussianBlur(img, (31, 31), 12), 0.5)["checks"][0]["state"], "bad")
        dark = {c["key"]: c for c in m.check((img * 0.15).astype(np.uint8), 1.0)["checks"]}
        self.assertEqual(dark["light"]["text"], "Túl sötét")
        m2 = q.QualityMonitor(nominal_fps=30)
        m2.check(img, 0.0)
        moved = cv2.warpAffine(img, np.float32([[1, 0, 24], [0, 1, 8]]), (1280, 480))
        self.assertEqual({c["key"]: c["state"] for c in m2.check(moved, 0.5)["checks"]}["shake"], "warn")
        m3 = q.QualityMonitor(q.QualitySettings(moving_camera=True))
        self.assertNotIn("shake", {c["key"] for c in m3.check(img)["checks"]})
        m4 = q.QualityMonitor()
        m4.set_reference(img)
        self.assertEqual({c["key"]: c for c in m4.check(img)["checks"]}["setup"]["state"], "ok")
        self.assertEqual({c["key"]: c for c in m4.check(moved)["checks"]}["setup"]["state"], "warn")  # camera bumped
        for t in range(40):  # the camera delivers 15 frames/s instead of 30
            m.frame_arrived(t / 15)
        self.assertEqual({c["key"]: c for c in m.check(img, 2.0)["checks"]}["fps"]["state"], "warn")
        m.start_recording()
        for i in range(10):
            m.check(cv2.GaussianBlur(img, (31, 31), 12) if i < 4 else img, 3 + i)
        self.assertIn("Életlen kép 40%", m.recording_summary())

    def test_recorder_reports_quality(self) -> None:
        from mousekinetics.modules.record import recorder  # noqa: PLC0415

        tmp = Path(tempfile.mkdtemp(prefix="mks_q_"))
        try:
            class Src:
                fps = 25.0

                def read(self):
                    time.sleep(0.04)
                    return True, TestImageChecks.ladder()

                def release(self):
                    pass

            r = recorder.Recorder(recorder.RecSettings("EXP3", tmp, quality_every_s=0.1), lambda s: tmp / "felvetelek" / s)
            r.start(Src())
            deadline = time.monotonic() + 5
            while r.status()["quality"] is None and time.monotonic() < deadline:
                time.sleep(0.05)
            q = r.status()["quality"]
            self.assertEqual(q["state"], "ok", q)
            r.manual_start("A1", "letra", "t0")
            time.sleep(0.5)
            r.stop_recording()
            r.stop_camera()
            head, row = (tmp / recorder.LOG_FILE).read_text(encoding="utf-8-sig").splitlines()[:2]
            self.assertTrue(head.endswith(";Kep_minoseg"))
            self.assertTrue(row.endswith(";rendben"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestDiscoveryMatrixImport(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        self.app_mod = app_mod
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_dmi_"))
        self.env = mock.patch.dict("os.environ", {"MKS_SETTINGS_DIR": str(self.tmp / "settings")})
        self.env.start()
        app_mod._STATE["project"] = None
        self.client = TestClient(app_mod.app)

    def tearDown(self) -> None:
        self.app_mod._STATE["project"] = None
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_project_discovery_and_adopt(self) -> None:
        from mousekinetics.core import project as proj_mod  # noqa: PLC0415

        root = self.tmp / "scan_root"
        ready = root / "ReadyExp"
        ready.mkdir(parents=True)
        proj_mod.create_project(ready, "Ready Exp", "RDY1", ["letra"], [{"name": "Day 1", "date": "2027-01-01"}])

        cand = root / "OldLabData"
        (cand / "felvetelek").mkdir(parents=True)
        (cand / "allatok.csv").write_text("Egyed_ID;Csoport;Bevon\nM1;Ctrl;igen\n", encoding="utf-8")
        (cand / "felvetelek" / "RDY_letra_Day-1_M1_p1.mp4").write_bytes(b"\x00\x00fake")

        repo = root / "CodeRepo"
        repo.mkdir(parents=True)
        (repo / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
        (repo / "allatok.csv").write_text("Egyed_ID;Csoport;Bevon\nZ;Z;igen\n", encoding="utf-8")

        mirror = root / "Backups" / "RDY1_Ready-Exp"  # a backup copy is not offered as a project to open
        proj_mod.create_project(mirror, "Ready Exp", "RDY1", ["letra"], [{"name": "Day 1", "date": "2027-01-01"}])
        (mirror / "_mentes.json").write_text("{}", encoding="utf-8")

        found = proj_mod.discover_projects(roots=[root], max_depth=2, time_budget_s=2.0)
        by_path = {f["folder"]: f for f in found}
        self.assertNotIn(str(mirror.resolve()), by_path)
        self.assertIn(str(ready.resolve()), by_path)
        self.assertEqual(by_path[str(ready.resolve())]["kind"], "project")
        self.assertIn(str(cand.resolve()), by_path)
        self.assertEqual(by_path[str(cand.resolve())]["kind"], "candidate")
        self.assertNotIn(str(repo.resolve()), by_path)

        r = self.client.post("/api/project/adopt", json={"folder": str(cand)})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["animals"][0]["Egyed_ID"], "M1")
        self.assertTrue((cand / proj_mod.PROJECT_FILE).is_file())

        # Adopted folder is now remembered in recent_projects
        recent = proj_mod.discover_projects(roots=[])
        self.assertEqual(recent[0]["folder"], str(cand.resolve()))
        self.assertEqual(recent[0]["source"], "recent")
        self.assertEqual(self.client.get("/api/projects/discover").status_code, 200)

    def test_progress_matrix_and_video_import(self) -> None:
        proj_dir = self.tmp / "mat_proj"
        r = self.client.post("/api/project/create", json={
            "folder": str(proj_dir),
            "name": "Matrix Test",
            "code": "MTX1",
            "tests": ["letra", "hotpad"],
            "sessions": [
                {"name": "Kiindulas", "date": "2027-01-10"},
                {"name": "Zaromeres", "date": "2027-02-10"},
            ],
        })
        self.assertEqual(r.status_code, 200, r.text)
        csv_text = (
            "Egyed_ID;Csoport;Bevon;Allapot;Allapot_datum\n"
            "B14;Ctrl;igen;elhullott;2027-02-01\n"
            "A2;Treat;igen;;\n"
        )
        self.assertEqual(self.client.put("/api/project/animals", json={"csv_text": csv_text}).status_code, 200)

        # Reject invalid extension & empty body
        bad_ext = self.client.post("/api/analysis/import-video?filename=notes.txt", content=b"123")
        self.assertEqual(bad_ext.status_code, 400)
        empty_up = self.client.post("/api/analysis/import-video?filename=empty.mp4", content=b"")
        self.assertEqual(empty_up.status_code, 400)

        # Strict scheme match + non-overwriting deduplication
        r1 = self.client.post(
            "/api/analysis/import-video?filename=MTX1_letra_Kiindulas_B14_p1.mp4",
            content=b"fake-mp4-data-1",
        )
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertEqual(r1.json()["matched_by"], "fájlnév")
        r1_dup = self.client.post(
            "/api/analysis/import-video?filename=MTX1_letra_Kiindulas_B14_p1.mp4",
            content=b"fake-mp4-data-2",
        )
        self.assertEqual(r1_dup.status_code, 200, r1_dup.text)
        self.assertEqual(r1_dup.json()["file"], "MTX1_letra_Kiindulas_B14_p1_2.mp4")

        # Loose filename matching with defaults
        r2 = self.client.post(
            "/api/analysis/import-video?filename=2027_clip_B14_hotpad.mp4&session=Kiindulas",
            content=b"fake-mp4-data-3",
        )
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(r2.json()["matched_by"], "javasolt")
        self.assertEqual(r2.json()["animal"], "B14")
        self.assertEqual(r2.json()["test"], "hotpad")

        # Matrix initial states: recorded / inactive / missing
        m = self.client.get("/api/home/matrix").json()
        by_id = {a["id"]: a for a in m["animals"]}
        self.assertEqual(by_id["B14"]["cells"]["letra"]["Kiindulas"]["state"], "recorded")
        self.assertEqual(by_id["B14"]["cells"]["letra"]["Zaromeres"]["state"], "inactive")
        self.assertEqual(by_id["B14"]["cells"]["hotpad"]["Kiindulas"]["state"], "recorded")
        self.assertEqual(by_id["A2"]["cells"]["letra"]["Kiindulas"]["state"], "missing")

        # Analyzed then reviewed transitions
        sub_dir = proj_dir / "eredmenyek" / "letra" / "Kiindulas" / "Egyed_B14_eredmenyek"
        sub_dir.mkdir(parents=True)
        (sub_dir / "egyed_B14_letra_hibak.csv").write_text(
            "Futas;Video_Ido_mp;Esemeny;Tipus_Kod;Letrafok_ID\n"
            "1;0.50;START;;\n"
            "1;1.00;HIBA;PAW;3\n"
            "1;2.00;CEL;;\n",
            encoding="utf-8",
        )
        m2 = self.client.get("/api/home/matrix").json()
        by_id2 = {a["id"]: a for a in m2["animals"]}
        # a result folder without a checked source video is not "analysed"
        self.assertEqual(by_id2["B14"]["cells"]["letra"]["Kiindulas"]["state"], "source")
        self.assertEqual(by_id2["B14"]["cells"]["letra"]["Kiindulas"]["folder"], str(sub_dir.resolve()))
        self.assertEqual(m2["totals"]["letra"]["analyzed"], 0)
        self.assertEqual(m2["totals"]["letra"]["source"], 1)
        # the main menu counts add up to the number of videos, and nothing is "done" early
        hs = self.client.get("/api/home/summary").json()
        c = hs["counts"]
        self.assertEqual(sum(v for k, v in c.items() if k not in ("total", "not_animal")), c["total"])
        self.assertEqual(hs["recordings"], c["total"])
        self.assertEqual(hs["analyzed"], c["analysed"])
        self.assertNotEqual(hs["steps"]["elemzes"], "done")

        self.client.put("/api/review/subject", json={
            "folder": str(sub_dir),
            "decisions": {"1-1.00-PAW": "ok"},
            "added": [],
            "reviewer": "Tester",
        })
        m3 = self.client.get("/api/home/matrix").json()
        self.assertEqual(
            {a["id"]: a for a in m3["animals"]}["B14"]["cells"]["letra"]["Kiindulas"]["state"],
            "reviewed",
        )
        hs3 = self.client.get("/api/home/summary").json()
        self.assertEqual(hs3["reviewed"], 1)
        self.assertEqual(hs3["steps"]["atnezes"], "done")  # the one reviewable subject is reviewed

    def test_import_mouseanalyzer_results(self) -> None:
        proj = self.tmp / "imp_res_proj"
        self.client.post(
            "/api/project/create",
            json={
                "folder": str(proj),
                "name": "Import Results Exp",
                "code": "IMP1",
                "tests": ["letra", "hotpad"],
                "sessions": [{"name": "Kiindulas", "date": "2027-02-01"}],
            },
        )
        self.client.put("/api/project/animals", json={"csv_text": "Egyed_ID;Csoport\nA1;Ctrl\n"})

        # Synthetic external MouseAnalyzer ladder output folder
        ext_let = self.tmp / "ext_ladder_out"
        d1 = ext_let / "Egyed_A1_eredmenyek"
        d1.mkdir(parents=True)
        (d1 / "A1_meresi_adatok.csv").write_text(
            "Egyed_ID;Video_Fajl;Futas_Sorszam;Belepesi_Ido_mp;Kilepesi_Ido_mp;Melynyulasok_Idopontjai_mp\n"
            "OLD_A1;clip_A1.mp4;1;0.50;2.00;1.20s[PAW]\n",
            encoding="utf-8",
        )
        (ext_let / "clip_A1.mp4").write_bytes(b"\x00\x00video-bytes")

        d2 = ext_let / "Egyed_A9extra_eredmenyek"
        d2.mkdir()
        (d2 / "A9extra_meresi_adatok.csv").write_text(
            "Egyed_ID;Video_Fajl;Futas_Sorszam;Belepesi_Ido_mp;Kilepesi_Ido_mp;Melynyulasok_Idopontjai_mp\n"
            "A9extra;;1;0.40;1.80;\n",
            encoding="utf-8",
        )

        pv = self.client.post("/api/analysis/import-results/preview", json={"folder": str(ext_let)})
        self.assertEqual(pv.status_code, 200, pv.text)
        pvd = pv.json()
        self.assertEqual((pvd["test"], pvd["count"], pvd["videos_found"], pvd["unknown_count"]), ("letra", 2, 1, 1))

        imp = self.client.post(
            "/api/analysis/import-results",
            json={"folder": str(ext_let), "session": "Kiindulas", "add_unknown": True, "overwrite": True},
        )
        self.assertEqual(imp.status_code, 200, imp.text)
        imd = imp.json()
        self.assertEqual((imd["test"], imd["imported"], imd["videos_linked"]), ("letra", 2, 1))
        self.assertIn("A9extra", imd["added_animals"])

        # CSV Egyed_ID normalized, video linked, and subject shows up in Review
        csv_txt = (proj / "eredmenyek" / "letra" / "Kiindulas" / "Egyed_A1_eredmenyek" / "A1_meresi_adatok.csv").read_text(encoding="utf-8-sig")
        self.assertIn("A1;clip_A1.mp4", csv_txt)
        subs = {s["animal"]: s for s in self.client.get("/api/review/subjects").json()["subjects"]}
        self.assertIn("A1", subs)
        self.assertIn("A9extra", subs)
        a1_det = self.client.get("/api/review/subject", params={"folder": subs["A1"]["folder"]}).json()
        self.assertTrue(a1_det["video_playable"])

        # Synthetic external hotpad folder synthesizes Hotpad_Osszesito.csv
        ext_hp = self.tmp / "ext_hotpad_out"
        hp1 = ext_hp / "Egyed_A1_hotpad"
        hp1.mkdir(parents=True)
        (hp1 / "A1_hotpad_osszesito.csv").write_text(
            "Egyed_ID;Video_Fajl;Kezdes_t0_mp;Veg_t_end_mp\nA1;;0.50;4.00\n",
            encoding="utf-8",
        )
        (hp1 / "A1_hotpad_esemenyek.csv").write_text(
            "Egyed_ID;Video_Fajl;Esemeny_Sorszam;Tipus;Tipus_Kod;Kezdet_Video_mp;Veg_Video_mp;Megbizhatosag\n"
            "A1;;1;Ágaskodás;REARING;1.10;1.50;0.9\n",
            encoding="utf-8",
        )
        imp_hp = self.client.post("/api/analysis/import-results", json={"folder": str(ext_hp), "session": "Kiindulas"})
        self.assertEqual(imp_hp.status_code, 200, imp_hp.text)
        self.assertTrue((proj / "eredmenyek" / "hotpad" / "Kiindulas" / "Hotpad_Osszesito.csv").is_file())


class TestUpdater(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        self.app_mod = app_mod
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_upd_"))
        self.env = mock.patch.dict("os.environ", {"MKS_SETTINGS_DIR": str(self.tmp / "settings")})
        self.env.start()
        self.client = TestClient(app_mod.app)

    def tearDown(self) -> None:
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_version_asset_and_bundle_detection(self) -> None:
        from mousekinetics.core import updater  # noqa: PLC0415

        self.assertTrue(updater.is_newer("v1.9.0", "1.8.0"))
        self.assertTrue(updater.is_newer("1.10.0", "1.9.0"))
        self.assertFalse(updater.is_newer("v1.9.0", "1.9.0"))
        self.assertFalse(updater.is_newer("1.7.1", "1.8.0"))

        assets = [
            {"name": "MouseKinetics-Studio-1.9.0-macOS.dmg", "browser_download_url": "https://github.com/o/r/releases/download/v1.9.0/app.dmg"},
            {"name": "MouseKinetics-Studio-1.9.0-Windows-Setup.exe", "browser_download_url": "https://github.com/o/r/releases/download/v1.9.0/setup.exe"},
        ]
        self.assertTrue(updater.pick_asset(assets, "darwin")["name"].endswith(".dmg"))
        self.assertTrue(updater.pick_asset(assets, "win32")["name"].endswith(".exe"))
        self.assertIsNone(updater.pick_asset(assets, "linux"))

        bundle_exe = self.tmp / "MouseKinetics Studio.app" / "Contents" / "Resources" / "python" / "bin" / "python3"
        bundle_exe.parent.mkdir(parents=True)
        bundle_exe.write_text("", encoding="utf-8")
        plist = self.tmp / "MouseKinetics Studio.app" / "Contents" / "Info.plist"
        plist.write_text("<plist/>", encoding="utf-8")
        mode, app_dir = updater.detect_install_mode(str(bundle_exe), "darwin")
        self.assertEqual(mode, "macos_app")
        self.assertEqual(app_dir, (self.tmp / "MouseKinetics Studio.app").resolve())
        self.assertEqual(updater.detect_install_mode("/usr/bin/python3", "linux")[0], "manual")

    def test_check_install_and_api_guards(self) -> None:
        import urllib.error  # noqa: PLC0415

        from mousekinetics.core import updater  # noqa: PLC0415

        calls = {"n": 0}

        def fake_fetch() -> dict:
            calls["n"] += 1
            return {
                "tag_name": "v2.0.0",
                "html_url": "https://github.com/Zalma613/MouseKinetics-Studio/releases/tag/v2.0.0",
                "body": "Faster tracking & fixes",
                "assets": [
                    {
                        "name": "MouseKinetics-Studio-2.0.0-macOS.dmg",
                        "browser_download_url": "https://github.com/Zalma613/MouseKinetics-Studio/releases/download/v2.0.0/app.dmg",
                        "size": 1024,
                        "digest": "sha256:" + hashlib.sha256(b"dmg-bytes").hexdigest(),
                    },
                    {
                        "name": "MouseKinetics-Studio-2.0.0-Windows-Setup.exe",
                        "browser_download_url": "https://github.com/Zalma613/MouseKinetics-Studio/releases/download/v2.0.0/setup.exe",
                        "size": 1024,
                        "digest": "sha256:" + "b" * 64,
                    },
                ],
            }

        shut_evt = self.app_mod.threading.Event()
        fake_pkg = self.tmp / "downloaded.dmg"
        fake_pkg.write_bytes(b"dmg-bytes")

        mgr = updater.UpdateManager(
            current_version="1.9.0",
            on_shutdown=shut_evt.set,
            _fetch_release=fake_fetch,
            _download_fn=lambda url, name, total: fake_pkg,
            _install_fn=lambda p: {"state": "restarting", "message": "Restarting…", "restart": True},
        )
        st = mgr.check(force=True)
        self.assertTrue(st["available"])
        self.assertEqual(st["latest_version"], "v2.0.0")
        self.assertEqual(mgr.check(force=False)["latest_version"], "v2.0.0")
        self.assertEqual(calls["n"], 1)  # cached within TTL

        # Reject non-GitHub asset URLs cleanly
        bad_mgr = updater.UpdateManager(
            current_version="1.9.0",
            _fetch_release=lambda: {
                "tag_name": "v2.0.0",
                "assets": [
                    {"name": "bad.dmg", "browser_download_url": "https://evil.example.com/bad.dmg"},
                    {"name": "bad.exe", "browser_download_url": "https://evil.example.com/bad.exe"},
                ],
            },
        )
        with mock.patch("sys.platform", "darwin"):
            bad_mgr.check(force=True)
            with self.assertRaises(ValueError):
                bad_mgr.start_install()

        with mock.patch("sys.platform", "darwin"):
            st2 = mgr.check(force=True)
            self.assertTrue(st2["can_auto_install"])
            mgr.start_install()
            deadline = time.monotonic() + 5
            while mgr.status()["state"] not in ("restarting", "error") and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(mgr.status()["state"], "restarting")
            self.assertTrue(shut_evt.wait(timeout=3.0))

        # Offline resilience
        def fail_fetch() -> dict:
            raise urllib.error.URLError("offline")

        off_mgr = updater.UpdateManager(current_version="1.9.0", _fetch_release=fail_fetch)
        self.assertEqual(off_mgr.check(force=True)["state"], "offline")

        # FastAPI endpoints & busy guard
        self.assertEqual(self.client.get("/api/update/status").status_code, 200)
        with mock.patch.object(self.app_mod._UPDATE_API, "updater", mgr):
            self.assertEqual(self.client.post("/api/update/check?force=true").json()["latest_version"], "v2.0.0")
            with mock.patch.object(self.app_mod._JOBS, "busy", return_value=True):
                self.assertEqual(self.client.post("/api/update/install").status_code, 409)

    def test_windows_updater_script_no_console_popup(self) -> None:
        from mousekinetics.core import updater  # noqa: PLC0415

        ps_dir = self.tmp / "ps_upd"
        cmd, flags, script = updater._build_windows_updater(
            ps_dir,
            Path(r"C:\Temp\O'Brien\Setup.exe"),
            r"C:\App\pythonw.exe",
            8404,
            powershell_exe=r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
        )
        self.assertIn("-WindowStyle", cmd)
        self.assertIn("Hidden", cmd)
        self.assertTrue(flags & 0x08000000)  # CREATE_NO_WINDOW
        self.assertFalse(flags & 0x00000008)  # never DETACHED_PROCESS
        ps_text = script.read_text(encoding="utf-8-sig")
        self.assertIn("Get-Process -Id $targetPid", ps_text)
        self.assertIn("Stop-Process -Id $targetPid -Force", ps_text)
        self.assertIn("O''Brien", ps_text)
        self.assertIn("-Wait", ps_text)
        self.assertNotIn("timeout", ps_text)
        self.assertNotIn("tasklist", ps_text)

        cmd_dir = self.tmp / "cmd_upd"
        cmd2, flags2, script2 = updater._build_windows_updater(
            cmd_dir,
            Path(r"C:\Temp\Setup.exe"),
            r"C:\App\pythonw.exe",
            8404,
            powershell_exe="",
        )
        self.assertEqual(cmd2[:2], ["cmd.exe", "/c"])
        self.assertTrue(flags2 & 0x08000000)
        self.assertFalse(flags2 & 0x00000008)
        cmd_text = script2.read_text(encoding="utf-8")
        self.assertIn("for /L", cmd_text)
        self.assertIn("ping -n 2 127.0.0.1", cmd_text)
        self.assertIn("taskkill /PID %PID% /F", cmd_text)
        self.assertNotIn("timeout", cmd_text)


class TestQualityCheck(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        self.tmp = Path(tempfile.mkdtemp(prefix="mks_qc_"))
        self.env = mock.patch.dict("os.environ", {"MKS_SETTINGS_DIR": str(self.tmp / "settings")})
        self.env.start()
        app_mod._STATE["project"] = None
        self.client = TestClient(app_mod.app)
        self.client.post(
            "/api/project/create",
            json={
                "folder": str(self.tmp / "p"),
                "name": "QC Demo",
                "code": "QC1",
                "tests": ["letra"],
                "sessions": [{"name": "Kiindulas", "date": "2027-02-01"}],
            },
        )
        self.client.put(
            "/api/project/animals",
            json={
                "csv_text": (
                    "Egyed_ID;Csoport\n"
                    "A1;Ctrl\n"
                    "A2;Ctrl\n"
                    "A3;Treat\n"
                    "A4;Treat\n"
                    "A5;\n"
                )
            },
        )

    def tearDown(self) -> None:
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_quality_check_flags_and_improves(self) -> None:
        proj = self.tmp / "p"
        skey = "Kiindulas"
        # Create 5 analyzed subjects in the same session, with A4 being a sharp fault-count outlier
        # and A1 having an open event.
        for idx, (aid, faults) in enumerate([("A1", 1), ("A2", 1), ("A3", 2), ("A4", 18), ("A5", 1)]):
            d = proj / "eredmenyek" / "letra" / skey / f"Egyed_{aid}_eredmenyek"
            d.mkdir(parents=True)
            rows = ["Futas;Video_Ido_mp;Esemeny;Tipus_Kod;Letrafok_ID;Pozicio_mm;Video_Fajl", f"1;1.00;START;;;;{aid}.mp4"]
            for k in range(faults):
                rows.append(f"1;{2.0 + k * 0.2:.2f};HIBA;PAW;{k + 1};100;{aid}.mp4")
            rows.append(f"1;6.00;CEL;;;;{aid}.mp4")
            (d / f"{aid}_letra_hibak.csv").write_text("\n".join(rows), encoding="utf-8")
            if aid != "A1":
                dec = {f"1-{2.0 + k * 0.2:.2f}-PAW": "ok" for k in range(faults)}
                (d / "atnezes.json").write_text(json.dumps({"decisions": dec, "added": []}), encoding="utf-8")
            if idx == 0:
                (proj / "kalibracio").mkdir(exist_ok=True)
                (proj / "kalibracio" / "cam1.json").write_text(
                    json.dumps({"drift": {"moved": True, "max_shift_mm": 4.2}, "fit": {"ok": True, "rms_mm": 0.9}}),
                    encoding="utf-8",
                )

        # Journal jump (+40% when threshold is 15%)
        self.client.put("/api/journal/day", json={"date": "2027-01-25", "values": {"A1": {"testsuly": "20"}}})
        self.client.put("/api/journal/day", json={"date": "2027-02-01", "values": {"A1": {"testsuly": "30"}}})

        r = self.client.get("/api/stats/quality-check")
        self.assertEqual(r.status_code, 200)
        qc = r.json()
        self.assertFalse(qc["ok"])
        self.assertTrue(qc["ready"])
        by_id = {c["id"]: c for c in qc["checks"]}
        self.assertEqual(by_id["groups"]["severity"], "warn")
        self.assertIn("A5", by_id["groups"]["items"])
        self.assertEqual(by_id["completeness"]["severity"], "ok")
        self.assertEqual(by_id["review"]["severity"], "warn")
        self.assertEqual(by_id["calibration"]["severity"], "warn")
        self.assertEqual(by_id["outliers"]["severity"], "warn")
        self.assertTrue(any("A4" in it for it in by_id["outliers"]["items"]))
        self.assertEqual(by_id["journal"]["severity"], "warn")

        # Fix group, review A1, and clear moved calibration
        self.client.put(
            "/api/project/animals",
            json={"csv_text": "Egyed_ID;Csoport\nA1;Ctrl\nA2;Ctrl\nA3;Treat\nA4;Treat\nA5;Treat\n"},
        )
        self.client.put(
            "/api/review/subject",
            json={"folder": str(proj / "eredmenyek" / "letra" / skey / "Egyed_A1_eredmenyek"), "decisions": {"1-2.00-PAW": "ok"}, "added": []},
        )
        (proj / "kalibracio" / "cam1.json").write_text(
            json.dumps({"drift": {"moved": False, "max_shift_mm": 0.4}, "fit": {"ok": True, "rms_mm": 0.6}}),
            encoding="utf-8",
        )
        qc2 = self.client.get("/api/stats/quality-check").json()
        by_id2 = {c["id"]: c for c in qc2["checks"]}
        self.assertEqual(by_id2["groups"]["severity"], "ok")
        self.assertEqual(by_id2["review"]["severity"], "ok")
        self.assertEqual(by_id2["calibration"]["severity"], "ok")


class TestOriginExport(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        self.tmp = Path(tempfile.mkdtemp(prefix="mks_orig_"))
        self.env = mock.patch.dict("os.environ", {"MKS_SETTINGS_DIR": str(self.tmp / "cfg")})
        self.env.start()
        self.client = TestClient(app_mod.app)
        self.proj = self.tmp / "p"
        self.client.post(
            "/api/project/create",
            json={
                "folder": str(self.proj),
                "name": "Origin Demo",
                "code": "OR1",
                "tests": ["letra"],
                "sessions": [
                    {"name": "Kiindulas", "date": "2027-01-10"},
                    {"name": "Veg", "date": "2027-02-10"},
                ],
            },
        )
        self.client.put(
            "/api/project/animals",
            json={
                "csv_text": (
                    "Egyed_ID;Csoport\n"
                    "A1;Ctrl\nA2;Ctrl\nA3;Ctrl\n"
                    "A4;Treat\nA5;Treat\nA6;Treat\n"
                )
            },
        )

    def tearDown(self) -> None:
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_origin_plot_and_stats_export(self) -> None:
        import csv as _csv  # noqa: PLC0415

        from mousekinetics.modules.export import export as ex_mod, run_export  # noqa: PLC0415

        cleaned = ex_mod.clean_settings({
            "formats": ["origin", "figures"],
            "origin": {
                "plots": ["line_err", "bar_err", "box_jitter", "before_after", "bogus"],
                "summary": "mean_sd",
                "stat_test": "auto",
                "include_individual": True,
                "include_stats_table": True,
                "include_script": True,
            },
        })
        self.assertEqual(cleaned["origin"]["plots"], ["line_err", "bar_err", "box_jitter", "before_after"])
        self.assertEqual(cleaned["origin"]["summary"], "mean_sd")
        self.assertNotIn("origin", ex_mod.clean_settings({"formats": ["origin"]}))

        hdr = ("Egyed_ID;Video_Fajl;Futas_Sorszam;Irany;Belepesi_Ido_mp;Kilepesi_Ido_mp;"
               "Teljes_Athaladasi_Ido_mp;Netto_Mozgasi_Ido_mp;Melynyulasok_Szama;Mancs_Labhiba_Db;"
               "Orr_Lenezes_Db;Melynyulasok_Idopontjai_mp;Megallasok_OsszIdeje_mp;Atlagsebesseg_cm_mp")
        data_by_sess = {
            "Kiindulas": {"A1": 1.2, "A2": 1.4, "A3": 1.3, "A4": 1.3, "A5": 1.5, "A6": 1.4},
            "Veg": {"A1": 1.1, "A2": 1.3, "A3": 1.2, "A4": 2.9, "A5": 3.2, "A6": 3.0},
        }
        for skey, amap in data_by_sess.items():
            for aid, t_val in amap.items():
                d = self.proj / "eredmenyek" / "letra" / skey / f"Egyed_{aid}_eredmenyek"
                d.mkdir(parents=True)
                faults = int(round(t_val * 2))
                (d / f"egyed_{aid}_meresi_adatok.csv").write_text(
                    f"{hdr}\n{aid};{aid}.mp4;1;FORWARD;0.0;{t_val:.2f};{t_val:.2f};{t_val * 0.9:.2f};0;{faults};1;;0.10;12.0\n",
                    encoding="utf-8-sig",
                )

        job_file = self.tmp / "origin_job.json"
        job_file.write_text(
            json.dumps({
                "project": str(self.proj),
                "code": "OR1",
                "sessions": [{"key": "Kiindulas", "name": "Kiindulas"}, {"key": "Veg", "name": "Veg"}],
                **cleaned,
            }),
            encoding="utf-8",
        )
        with mock.patch.object(sys, "argv", ["run_export.py", str(job_file)]):
            self.assertEqual(run_export.main(), 0)

        orig = self.proj / "export" / "origin"
        base = "letra_Teljes_Athaladasi_Ido_mp"
        for fname in (
            f"{base}.csv",
            f"{base}_bar_err.csv",
            f"{base}_box_jitter.csv",
            f"{base}_before_after.csv",
            f"{base}_raw.csv",
            "_origin_leiro_statisztika.csv",
            "_origin_statisztika.csv",
            "_origin_mancs_bontas.csv",
            "origin_grafikonok.ogs",
        ):
            self.assertTrue((orig / fname).is_file(), fname)

        # line_err CSV has 3 header lines + 2 session rows with Mean, SD, N, p/q/Significance
        with (orig / f"{base}.csv").open(encoding="utf-8") as fh:
            rows = list(_csv.reader(fh))
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[2][0], "X")
        self.assertIn("Ctrl_SD", rows[0])
        self.assertIn("p_between", rows[0])
        self.assertIn("Significance", rows[0])

        # _origin_statisztika.csv contains FDR q and significance stars
        with (orig / "_origin_statisztika.csv").open(encoding="utf-8") as fh:
            srows = list(_csv.reader(fh))
        self.assertGreater(len(srows), 4)
        self.assertIn("q_FDR", srows[0])
        self.assertIn("Significance", srows[0])

        # LabTalk script references CSVs & statistics sheet
        ogs_txt = (orig / "origin_grafikonok.ogs").read_text(encoding="utf-8")
        self.assertIn("[Main]", ogs_txt)
        self.assertIn(f"{base}.csv", ogs_txt)
        self.assertIn("_origin_statisztika.csv", ogs_txt)

        # Export file endpoint serves .ogs cleanly
        r_ogs = self.client.get("/api/export/file", params={"name": "origin/origin_grafikonok.ogs"})
        self.assertEqual(r_ogs.status_code, 200)
        self.assertIn("text/plain", r_ogs.headers.get("content-type", ""))


class TestRungAndHighAcc(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        self.tmp = Path(tempfile.mkdtemp(prefix="mks_rh_"))
        self.env = mock.patch.dict("os.environ", {"MKS_SETTINGS_DIR": str(self.tmp / "cfg")})
        self.env.start()
        self.client = TestClient(app_mod.app)
        self.proj = self.tmp / "p"
        self.client.post(
            "/api/project/create",
            json={
                "folder": str(self.proj),
                "name": "Rung Heatmap Demo",
                "code": "RH1",
                "tests": ["letra"],
                "sessions": [
                    {"name": "Kiindulas", "date": "2027-01-10"},
                    {"name": "Veg", "date": "2027-02-10"},
                ],
            },
        )
        self.client.put(
            "/api/project/animals",
            json={"csv_text": "Egyed_ID;Csoport\nA1;Ctrl\nA2;Treat\n"},
        )

    def tearDown(self) -> None:
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_rung_heatmap_and_paw_breakdown(self) -> None:
        import csv as _csv  # noqa: PLC0415

        for skey, aid, events_rows, dec in [
            (
                "Kiindulas",
                "A1",
                [
                    "1;1.00;START;;;;A1.mp4",
                    "1;2.00;HIBA;FOREPAW;12;240;A1.mp4",
                    "1;2.50;HIBA;PAW;12;240;A1.mp4",
                    "1;3.00;HIBA;NOSE;12;240;A1.mp4",
                    "1;4.00;CEL;;;;A1.mp4",
                ],
                {"decisions": {"1-2.50-PAW": "no"}, "added": [], "types": {}},
            ),
            (
                "Veg",
                "A2",
                [
                    "1;1.00;START;;;;A2.mp4",
                    "1;2.00;HIBA;HINDPAW;12;240;A2.mp4",
                    "1;2.40;HIBA;PAW;15;300;A2.mp4",
                    "1;3.50;CEL;;;;A2.mp4",
                ],
                {"decisions": {}, "added": [], "types": {"1-2.40-PAW": "HINDPAW"}},
            ),
        ]:
            d = self.proj / "eredmenyek" / "letra" / skey / f"Egyed_{aid}_eredmenyek"
            d.mkdir(parents=True)
            (d / f"{aid}_letra_hibak.csv").write_text(
                "\n".join(["Futas;Video_Ido_mp;Esemeny;Tipus_Kod;Letrafok_ID;Pozicio_mm;Video_Fajl", *events_rows]),
                encoding="utf-8",
            )
            (d / "atnezes.json").write_text(json.dumps(dec), encoding="utf-8")

        rp = self.client.get("/api/stats/rung-profile", params={"use_review": True})
        self.assertEqual(rp.status_code, 200)
        d = rp.json()
        self.assertTrue(d["ready"])
        self.assertTrue(d["has_rungs"])
        self.assertEqual(d["hotspots"][0]["rung"], 12)
        self.assertEqual(d["hotspots"][0]["count"], 2)  # 1 FOREPAW (A1) + 1 HINDPAW (A2), rejected PAW excluded, NOSE excluded
        self.assertEqual(d["totals"]["forepaw"], 1)
        self.assertEqual(d["totals"]["hindpaw"], 2)
        self.assertEqual(d["totals"]["nose"], 1)

        by_gs = {(r["group"], r["session"]): r for r in d["paw_breakdown"]}
        self.assertEqual(by_gs[("Ctrl", "Kiindulas")]["fore_pct"], 100.0)
        self.assertEqual(by_gs[("Treat", "Veg")]["hind_pct"], 100.0)

        # Raw (use_review=false) includes the rejected PAW on rung 12 and treats 2.40 as general PAW
        rp_raw = self.client.get("/api/stats/rung-profile", params={"use_review": False}).json()
        self.assertEqual(rp_raw["totals"]["general_paw"], 2)
        self.assertEqual(rp_raw["hotspots"][0]["count"], 3)

        csv_r = self.client.get("/api/stats/rung-profile.csv", params={"use_review": True})
        self.assertEqual(csv_r.status_code, 200)
        csv_rows = list(_csv.reader(csv_r.text.splitlines()))
        self.assertGreater(len(csv_rows), 5)
        self.assertEqual(csv_rows[0][0], "Rung_ID")
        self.assertEqual(csv_rows[2][0], "X")

    def test_high_accuracy_pose_helpers(self) -> None:
        from mousekinetics.modules.review import pose, pose_track  # noqa: PLC0415

        # 1. _merge_flip_kpts horizontal reflection + pair swap + confidence fusion
        sub_w = 100
        k1 = np.full((8, 3), np.nan, dtype=np.float64)
        k2_flip = np.full((8, 3), np.nan, dtype=np.float64)
        k1[0] = [20.0, 30.0, 0.8]
        k2_flip[0] = [79.0, 30.0, 0.8]  # reflected back in 100px width -> 99 - 79 = 20.0
        # Hotpad ear pair swap (1 <-> 2): k1 left ear at x=40, flipped right ear at x=59 -> unflipped 40.0
        k1[1] = [40.0, 22.0, 0.6]
        k2_flip[2] = [59.0, 24.0, 0.9]
        merged = pose_track._merge_flip_kpts(k1, k2_flip, sub_w, (10, 10, 80, 60), flip_pairs=pose_track.HOTPAD_FLIP_PAIRS)
        self.assertAlmostEqual(float(merged[0, 0]), 20.0, places=3)
        self.assertAlmostEqual(float(merged[1, 1]), (0.6 * 22.0 + 0.9 * 24.0) / 1.5, places=3)

        # 2. pure_ai disables silhouette anatomical fallback
        anat = {"nose_pt": (50, 50), "fore_paw_pt": (45, 70)}
        fk = np.full((9, 3), np.nan, dtype=np.float64)
        fk[0] = [52.0, 51.0, 0.8]
        res_hybrid = pose_track._hybrid_ladder_kpts(anat, fk, (20, 20, 80, 60), None, 0, 0, 200, 120, 0.18, pure_ai=False)
        res_pure = pose_track._hybrid_ladder_kpts(anat, fk, (20, 20, 80, 60), None, 0, 0, 200, 120, 0.18, pure_ai=True)
        self.assertTrue(np.isfinite(res_hybrid[3, 0]))
        self.assertTrue(np.isnan(res_pure[3, 0]))

        # 3. _postprocess_tracks high_accuracy filters 1-frame per-keypoint spikes & far anatomical outliers
        arr = np.full((8, 9, 3), np.nan, dtype=np.float64)
        for fi in range(8):
            x = 60.0 + fi * 4.0
            arr[fi, 0] = [x + 40.0, 50.0, 0.9]
            arr[fi, 2] = [x + 20.0, 52.0, 0.9]
            arr[fi, 3] = [x + 18.0, 72.0, 0.85]
            arr[fi, 4] = [x, 50.0, 0.9]
            arr[fi, 5] = [x - 20.0, 52.0, 0.9]
            arr[fi, 6] = [x - 22.0, 72.0, 0.85]
            arr[fi, 7] = [x - 40.0, 54.0, 0.9]  # body_scale ~ 80 px
        arr[4, 3] = [x + 18.0, 175.0, 0.5]  # isolated single-paw 1-frame spike -> rejected & bridged
        cleaned = pose_track._postprocess_tracks(arr, smooth=False, high_accuracy=True)
        self.assertAlmostEqual(float(cleaned[4, 3, 1]), 72.0, delta=1.0)

        # 4. PoseRunner._build_cmd includes --high-accuracy when enabled
        eng_dir = self.tmp / "fake_eng"
        (eng_dir / "assets").mkdir(parents=True)
        (eng_dir / "assets" / "mouse_pose_ai.pt").write_bytes(b"w")
        subj = self.proj / "eredmenyek" / "letra" / "Kiindulas" / "Egyed_A1_eredmenyek"
        subj.mkdir(parents=True)
        vid = self.tmp / "dummy.mp4"
        vid.write_bytes(b"x")
        _, cmd = pose.PoseRunner()._build_cmd("python", eng_dir, subj, vid, high_accuracy=True)
        self.assertIn("--high-accuracy", cmd)


def _write_synth_beep_wav(
    path: Path,
    duration_s: float = 14.0,
    sr: int = 16000,
    beeps: tuple[tuple[float, float, float], ...] = ((1.50, 0.18, 2500.0), (9.25, 0.18, 2500.0)),
    with_distractors: bool = True,
) -> None:
    import wave  # noqa: PLC0415

    rng = np.random.default_rng(42)
    n = int(round(duration_s * sr))
    sig = rng.normal(0.0, 0.005, size=n).astype(np.float64)
    t = np.arange(n, dtype=np.float64) / float(sr)
    if with_distractors:
        # Broadband click burst at t=4.0s (80 ms)
        m_click = (t >= 4.0) & (t < 4.08)
        sig[m_click] += rng.normal(0.0, 0.12, size=int(np.sum(m_click)))
        # Swept frequency chirp 1000 -> 3500 Hz at t=6.0s (300 ms)
        m_chirp = (t >= 6.0) & (t < 6.30)
        tau = t[m_chirp] - 6.0
        phase = 2.0 * np.pi * (1000.0 * tau + 0.5 * ((3500.0 - 1000.0) / 0.30) * tau * tau)
        sig[m_chirp] += 0.25 * np.sin(phase)
    for t0, dur, freq in beeps:
        m = (t >= t0) & (t < (t0 + dur))
        sig[m] += 0.45 * np.sin(2.0 * np.pi * freq * (t[m] - t0))
    pcm = np.clip(np.round(sig * 32767.0), -32767, 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


class TestHotpadBeep(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        self.tmp = Path(tempfile.mkdtemp(prefix="mks_beep_"))
        self.env = mock.patch.dict("os.environ", {"MKS_SETTINGS_DIR": str(self.tmp / "cfg")})
        self.env.start()
        self.client = TestClient(app_mod.app)
        self.proj = self.tmp / "p"
        self.client.post(
            "/api/project/create",
            json={
                "folder": str(self.proj),
                "name": "Hotpad Beep Demo",
                "code": "HPB",
                "tests": ["hotpad"],
                "sessions": [{"name": "Kiindulas", "date": "2027-01-15"}],
            },
        )
        self.client.put(
            "/api/project/animals",
            json={"csv_text": "Egyed_ID;Csoport\nA1;Ctrl\nM01;Treat\n"},
        )

    def tearDown(self) -> None:
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_detect_beeps_and_pair_accuracy(self) -> None:
        from mousekinetics.modules.analysis import hotpad_beep  # noqa: PLC0415

        wav = self.tmp / "synth_two_beeps.wav"
        _write_synth_beep_wav(wav, duration_s=14.0, beeps=((1.50, 0.18, 2500.0), (9.25, 0.18, 2500.0)), with_distractors=True)
        res = hotpad_beep.detect_video_beeps(wav, cutoff_s=30.0)
        beeps = res["beeps"]
        self.assertEqual(len(beeps), 2, beeps)
        self.assertAlmostEqual(beeps[0]["t_start"], 1.50, delta=0.05)
        self.assertAlmostEqual(beeps[1]["t_start"], 9.25, delta=0.05)
        self.assertAlmostEqual(beeps[0]["freq_hz"], 2500.0, delta=40.0)
        self.assertAlmostEqual(beeps[1]["freq_hz"], 2500.0, delta=40.0)

        sug = res["suggestion"]
        self.assertEqual(sug["status"], "pair")
        self.assertFalse(sug["censored"])
        self.assertAlmostEqual(sug["latency_s"], 7.75, delta=0.06)
        self.assertGreater(len(res["envelope"]), 10)

    def test_cutoff_censoring_and_single_beep(self) -> None:
        from mousekinetics.modules.analysis import hotpad_beep  # noqa: PLC0415

        beeps_far = [
            {"t_start": 1.0, "t_end": 1.2, "duration_ms": 200.0, "freq_hz": 2400.0, "snr_db": 25.0},
            {"t_start": 35.0, "t_end": 35.2, "duration_ms": 200.0, "freq_hz": 2400.0, "snr_db": 25.0},
        ]
        sug = hotpad_beep.pair_start_stop_beeps(beeps_far, cutoff_s=30.0)
        self.assertEqual(sug["status"], "pair")
        self.assertTrue(sug["censored"])
        self.assertEqual(sug["latency_s"], 30.0)
        self.assertEqual(sug["raw_latency_s"], 34.0)

        sug_one = hotpad_beep.pair_start_stop_beeps(beeps_far[:1], cutoff_s=30.0)
        self.assertEqual(sug_one["status"], "single")
        self.assertIsNone(sug_one["latency_s"])

    def test_batch_cli_and_jobs_command(self) -> None:
        import csv as _csv  # noqa: PLC0415

        from mousekinetics.modules.analysis import engine as ana_engine, hotpad_beep, jobs  # noqa: PLC0415

        staged = self.tmp / "staged"
        out = self.proj / "eredmenyek" / "hotpad" / "Kiindulas"
        wav = staged / "M01.wav"
        _write_synth_beep_wav(wav, duration_s=13.0, beeps=((1.50, 0.18, 2500.0), (9.25, 0.18, 2500.0)))

        hotpad_beep.analyze_folder(staged, out, only=["M01.wav"], cutoff_s=30.0)
        subj = out / "Egyed_M01_hotpad"
        self.assertTrue((subj / "egyed_M01_hotpad_osszesito.csv").is_file())
        self.assertTrue((subj / "egyed_M01_hotpad_esemenyek.csv").is_file())
        self.assertTrue((subj / "egyed_M01_hang_csippanas.json").is_file())
        master = out / "Hotpad_Osszesito.csv"
        self.assertTrue(master.is_file())
        with master.open(encoding="utf-8-sig", newline="") as fh:
            rows = list(_csv.DictReader(fh, delimiter=";"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Allat_Ideje_Forras"], "HANG_CSIPPANAS")
        self.assertAlmostEqual(float(rows[0]["Allat_Ideje_mp"]), 7.75, delta=0.06)

        eng = ana_engine.Engine(self.tmp / "eng", sys.executable)
        job = jobs.Job(1, "hotpad-hang", "hotpad", "Kiindulas", [], out, {
            "cutoff_s": 25.0, "score_cap_s": 15.0, "beep_freq_min": 900.0, "beep_freq_max": 5000.0, "beep_min_snr": 14.0,
        })
        cmd = jobs.command(eng, job, staged, ["M01.wav"])
        self.assertIn("hotpad_beep.py", cmd[1])
        self.assertIn("--freq-min", cmd)
        self.assertIn("--min-snr", cmd)

    def test_review_beep_api_scan_and_apply(self) -> None:
        import csv as _csv  # noqa: PLC0415

        sess = self.proj / "eredmenyek" / "hotpad" / "Kiindulas"
        subj = sess / "Egyed_A1_hotpad"
        subj.mkdir(parents=True)
        (subj / "egyed_A1_hotpad_osszesito.csv").write_text(
            "Egyed_ID;Video_Fajl;Video_Hossz_mp;Kezdes_t0_mp;Veg_t_end_mp;Meresi_Idotartam_mp;Cutoff_Elerve;"
            "Allat_Ideje_mp;Allat_Ideje_Forras\n"
            "A1;A1.wav;14.00;0.40;11.00;10.60;Nem;10.60;VIDEO\n",
            encoding="utf-8",
        )
        (subj / "egyed_A1_hotpad_esemenyek.csv").write_text(
            "Egyed_ID;Video_Fajl;Esemeny_Sorszam;Tipus;Tipus_Kod;Kezdet_Rel_mp;Veg_Rel_mp;Idotartam_mp;"
            "Csucs_Rel_mp;Kezdet_Video_mp;Veg_Video_mp;Megbizhatosag;Ervenyes\n"
            "A1;A1.wav;1;Lábnyalogatás;LICKING;4.00;4.90;0.90;4.45;4.40;5.30;0.850;Igen\n",
            encoding="utf-8",
        )
        _write_synth_beep_wav(
            sess / "_bemenet" / "A1.wav",
            duration_s=14.0,
            beeps=((1.50, 0.18, 2500.0), (9.25, 0.18, 2500.0)),
            with_distractors=True,
        )

        scan_r = self.client.post("/api/review/hotpad/beeps", json={"folder": str(subj), "cutoff_s": 30.0})
        self.assertEqual(scan_r.status_code, 200, scan_r.text)
        scan = scan_r.json()
        self.assertEqual(len(scan["beeps"]), 2)
        self.assertEqual(scan["suggestion"]["status"], "pair")

        ap_r = self.client.put(
            "/api/review/hotpad/beeps/apply",
            json={"folder": str(subj), "t_start": 1.50, "t_stop": 9.25, "cutoff_s": 30.0},
        )
        self.assertEqual(ap_r.status_code, 200, ap_r.text)
        detail = ap_r.json()
        self.assertEqual(detail["beep_applied"]["source"], "HANG_CSIPPANAS")
        self.assertAlmostEqual(detail["beep_applied"]["latency_s"], 7.75, places=2)
        self.assertEqual(detail["hotpad_summary"]["source"], "HANG_CSIPPANAS")
        self.assertAlmostEqual(detail["hotpad_summary"]["animal_time_s"], 7.75, places=2)

        # Verify visual LICKING event was preserved alongside BEEP_START and BEEP_STOP.
        codes = {e["code"] for e in detail["events"]}
        self.assertEqual(codes, {"LICKING", "BEEP_START", "BEEP_STOP"})

        # Verify session master CSV was rebuilt with beep latency for Statistics/Export.
        with (sess / "Hotpad_Osszesito.csv").open(encoding="utf-8-sig", newline="") as fh:
            rows = list(_csv.DictReader(fh, delimiter=";"))
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(float(rows[0]["Allat_Ideje_mp"]), 7.75, places=2)
        self.assertEqual(rows[0]["Allat_Ideje_Forras"], "HANG_CSIPPANAS")

    def test_review_hotpad_endpoint_selection_and_cutoff(self) -> None:
        import csv as _csv  # noqa: PLC0415

        sess = self.proj / "eredmenyek" / "hotpad" / "Kiindulas"
        subj = sess / "Egyed_A1_hotpad"
        subj.mkdir(parents=True)
        (subj / "egyed_A1_hotpad_osszesito.csv").write_text(
            "Egyed_ID;Video_Fajl;Video_Hossz_mp;Kezdes_t0_mp;Veg_t_end_mp;Meresi_Idotartam_mp;Cutoff_Elerve;"
            "Elso_Nociceptiv_Rel_mp;Elso_Nociceptiv_Tipus;Allat_Ideje_mp;Allat_Ideje_Forras\n"
            "A1;A1.mp4;20.00;1.00;15.00;14.00;Nem;2.20;Ágaskodás;2.20;ELSO_ANOMALIA\n",
            encoding="utf-8",
        )
        (subj / "egyed_A1_hotpad_esemenyek.csv").write_text(
            "Egyed_ID;Video_Fajl;Esemeny_Sorszam;Tipus;Tipus_Kod;Kezdet_Rel_mp;Veg_Rel_mp;Idotartam_mp;"
            "Csucs_Rel_mp;Kezdet_Video_mp;Veg_Video_mp;Megbizhatosag;Ervenyes\n"
            "A1;A1.mp4;1;Ágaskodás;REARING;2.20;3.10;0.90;2.60;3.20;4.10;0.800;Igen\n"
            "A1;A1.mp4;2;Lábnyalogatás;LICKING;7.40;8.60;1.20;7.90;8.40;9.60;0.920;Igen\n",
            encoding="utf-8",
        )

        # Operator chooses the 2nd anomaly (LICKING at 8.40 s) as true discomfort endpoint.
        ep_ev_id = "1-8.40-LICKING"
        r1 = self.client.put(
            "/api/review/hotpad/endpoint",
            json={
                "folder": str(subj),
                "t_start": 1.00,
                "t_end": 8.40,
                "cutoff_s": 30.0,
                "censored": False,
                "event_id": ep_ev_id,
                "event_code": "LICKING",
                "event_label": "Lábnyalogatás",
                "reviewer": "TZ",
            },
        )
        self.assertEqual(r1.status_code, 200, r1.text)
        d1 = r1.json()
        self.assertAlmostEqual(d1["endpoint_applied"]["latency_s"], 7.40, places=2)
        self.assertEqual(d1["endpoint_applied"]["source"], "ATNEZES_VEGPONT")
        self.assertEqual(d1["decisions"].get(ep_ev_id), "ok")
        self.assertEqual(d1["hotpad_endpoint"]["event_id"], ep_ev_id)
        self.assertEqual(d1["hotpad_summary"]["nociceptive_type"], "Lábnyalogatás")

        with (sess / "Hotpad_Osszesito.csv").open(encoding="utf-8-sig", newline="") as fh:
            rows = list(_csv.DictReader(fh, delimiter=";"))
        self.assertAlmostEqual(float(rows[0]["Allat_Ideje_mp"]), 7.40, places=2)
        self.assertEqual(rows[0]["Allat_Ideje_Forras"], "ATNEZES_VEGPONT")
        self.assertEqual(rows[0]["Elso_Nociceptiv_Tipus"], "Lábnyalogatás")

        # Normal decision save must preserve hotpad_endpoint in atnezes.json.
        r_save = self.client.put(
            "/api/review/subject",
            json={
                "folder": str(subj),
                "decisions": {"1-3.20-REARING": "no", ep_ev_id: "ok"},
                "added": [],
                "types": {},
                "reviewer": "TZ",
            },
        )
        self.assertEqual(r_save.status_code, 200, r_save.text)
        self.assertEqual(r_save.json()["hotpad_endpoint"]["event_id"], ep_ev_id)

        # Operator marks animal as reaching Cutoff (censored).
        r2 = self.client.put(
            "/api/review/hotpad/endpoint",
            json={"folder": str(subj), "t_start": 1.00, "cutoff_s": 30.0, "censored": True, "reviewer": "TZ"},
        )
        self.assertEqual(r2.status_code, 200, r2.text)
        d2 = r2.json()
        self.assertTrue(d2["endpoint_applied"]["censored"])
        self.assertAlmostEqual(d2["hotpad_summary"]["animal_time_s"], 30.0, places=2)
        self.assertEqual(d2["hotpad_summary"]["source"], "ATNEZES_CUTOFF")
        with (sess / "Hotpad_Osszesito.csv").open(encoding="utf-8-sig", newline="") as fh:
            rows2 = list(_csv.DictReader(fh, delimiter=";"))
        self.assertEqual(rows2[0]["Cutoff_Elerve"], "Igen")
        self.assertAlmostEqual(float(rows2[0]["Allat_Ideje_mp"]), 30.0, places=2)


class TestContourAndExplorer(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        self.tmp = Path(tempfile.mkdtemp(prefix="mks_exp_"))
        self.env = mock.patch.dict("os.environ", {"MKS_SETTINGS_DIR": str(self.tmp / "cfg")})
        self.env.start()
        self.client = TestClient(app_mod.app)
        self.proj = self.tmp / "p"
        self.client.post(
            "/api/project/create",
            json={
                "folder": str(self.proj),
                "name": "Explorer Demo",
                "code": "EX1",
                "tests": ["letra", "hotpad"],
                "sessions": [
                    {"name": "Kiindulas", "date": "2027-01-10"},
                    {"name": "Veg", "date": "2027-02-10"},
                ],
            },
        )
        self.client.put(
            "/api/project/animals",
            json={
                "csv_text": (
                    "Egyed_ID;Csoport\n"
                    "A1;Ctrl\nA2;Ctrl\nA3;Ctrl\nA4;Ctrl\n"
                    "B1;Treat\nB2;Treat\nB3;Treat\nB4;Treat\n"
                )
            },
        )

    def tearDown(self) -> None:
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_contour_extraction_and_pose_state(self) -> None:
        from mousekinetics.modules.review import pose, pose_track  # noqa: PLC0415

        mask = np.zeros((100, 140), dtype=np.uint8)
        cv2.ellipse(mask, (70, 50), (36, 16), 0, 0, 360, 255, -1)
        poly = pose_track._extract_mask_contour(mask, ox=10.0, oy=20.0, max_pts=24)
        self.assertIsNotNone(poly)
        assert poly is not None
        self.assertGreaterEqual(len(poly), 4)
        self.assertLessEqual(len(poly), 24)
        xs = [p[0] for p in poly]
        ys = [p[1] for p in poly]
        self.assertGreaterEqual(min(xs), 40.0)
        self.assertGreaterEqual(min(ys), 50.0)

        # BBox contour extraction fallback on a dark mouse over light background
        gray = np.full((120, 160), 220, dtype=np.uint8)
        cv2.ellipse(gray, (80, 60), (34, 15), 0, 0, 360, 25, -1)
        b_poly = pose_track._extract_bbox_contour(gray, (42, 42, 76, 36), max_pts=24)
        self.assertIsNotNone(b_poly)

        subj = self.proj / "eredmenyek" / "letra" / "Kiindulas" / "Egyed_A1_eredmenyek"
        subj.mkdir(parents=True)
        pts_hdr = ";".join(f"{name}_{k}" for name in pose.POINTS for k in ("x", "y", "c"))
        csv_lines = [
            f"Kepkocka;Ido_mp;{pts_hdr}",
            f"#;fps=30.0;meret=160x120;mod=static;pontok={','.join(pose.POINTS)}",
            "0;0.00;" + ";".join(["80.0;60.0;0.9"] * len(pose.POINTS)),
            "1;0.03;" + ";".join(["82.0;60.0;0.9"] * len(pose.POINTS)),
        ]
        (subj / "testhelyzet.csv").write_text("\n".join(csv_lines), encoding="utf-8")
        pose_track._write_contour_sidecar(str(subj / "testhelyzet.csv"), 0, [b_poly, None])

        st = pose.state(subj)
        self.assertIsNotNone(st["contours"])
        self.assertEqual(len(st["contours"]), 2)
        self.assertIsNotNone(st["contours"][0])
        self.assertIsNone(st["contours"][1])

    def test_stats_explorer_all_data_change_and_pvalues(self) -> None:
        import csv as _csv  # noqa: PLC0415

        ctrl = ["A1", "A2", "A3", "A4"]
        treat = ["B1", "B2", "B3", "B4"]
        # Seed Ladder, Hotpad, and Journal across Kiindulas -> Veg
        for s_idx, (sess, dt_str) in enumerate([("Kiindulas", "2027-01-10"), ("Veg", "2027-02-10")]):
            hp_rows = ["Egyed_ID;Video_Fajl;Kezdes_t0_mp;Veg_t_end_mp;Allat_Ideje_mp;Allat_Ideje_Forras"]
            for i, aid in enumerate(ctrl + treat):
                is_treat = aid in treat
                ld = self.proj / "eredmenyek" / "letra" / sess / f"Egyed_{aid}_eredmenyek"
                ld.mkdir(parents=True)
                faults = (4.0 + i * 0.2) if s_idx == 0 else ((4.2 + i * 0.2) if not is_treat else (1.1 + i * 0.15))
                speed = 18.0 + i * 0.3 if (s_idx == 0 or not is_treat) else (24.0 + i * 0.4)
                dur = 3.2 + (i % 4) * 0.15 + (0.05 if not is_treat else -0.4 * s_idx)
                (ld / f"egyed_{aid}_meresi_adatok.csv").write_text(
                    "Egyed_ID;Futas_Sorszam;Teljes_Athaladasi_Ido_mp;Netto_Mozgasi_Ido_mp;"
                    "Megallasok_OsszIdeje_mp;Mancs_Labhiba_Db;Orr_Lenezes_Db;Atlagsebesseg_cm_mp\n"
                    f"{aid};1;{dur:.2f};{dur - 0.3:.2f};0.3;{faults:.2f};1.0;{speed:.2f}\n",
                    encoding="utf-8",
                )
                lat = (8.0 + i * 0.4) if (s_idx == 0 or not is_treat) else (16.5 + i * 0.5)
                hp_rows.append(f"{aid};{aid}.mp4;1.0;{1.0 + lat:.2f};{lat:.2f};VIDEO")
            hd = self.proj / "eredmenyek" / "hotpad" / sess
            hd.mkdir(parents=True)
            (hd / "Hotpad_Osszesito.csv").write_text("\n".join(hp_rows), encoding="utf-8")

            # Journal body weights
            jr_r = self.client.put(
                "/api/journal/day",
                json={
                    "date": dt_str,
                    "values": {aid: {"testsuly": f"{24.0 + i * 0.4 + s_idx * (0.2 if aid in ctrl else 3.2):.2f}"}
                               for i, aid in enumerate(ctrl + treat)},
                    "recorder": "TZ",
                },
            )
            self.assertEqual(jr_r.status_code, 200, jr_r.text)

        r = self.client.get(
            "/api/stats/explore",
            params={"use_review": 1, "group_col": "Csoport", "stat_test": "parametric"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertTrue(d["ready"])
        self.assertEqual(d["baseline"], "Kiindulas")
        self.assertEqual(d["compare"], "Veg")
        by_id = {m["id"]: m for m in d["measures"]}
        self.assertIn("Mancs_Labhiba_Db", by_id)
        self.assertIn("Allat_Ideje_mp", by_id)
        self.assertIn("naplo_testsuly", by_id)

        hp_m = by_id["Allat_Ideje_mp"]
        self.assertLess(hp_m["change_tests"]["Treat"]["p_value"], 0.01)
        self.assertLess(hp_m["delta_between_test"]["p_value"], 0.01)
        self.assertLess(hp_m["between_tests"]["Veg"]["p_value"], 0.01)

        csv_r = self.client.get("/api/stats/explore.csv", params={"stat_test": "parametric"})
        self.assertEqual(csv_r.status_code, 200)
        rows = list(_csv.DictReader(csv_r.text.lstrip("\ufeff").splitlines(), delimiter=";"))
        self.assertGreaterEqual(len(rows), 6)
        self.assertIn("Change_p", rows[0])
        self.assertIn("Between_Delta_p", rows[0])





class TestFrameRateIndependence(unittest.TestCase):
    """VFR check, and kinematics that give the same numbers at 30 / 60 / 120 fps."""

    def test_vfr_analysis(self):
        from mousekinetics.modules.analysis import frame_timing as ft  # noqa: PLC0415

        cfr = [i / 60.0 for i in range(240)]
        self.assertFalse(ft.analyse(cfr, 60.0)["vfr"])
        dropped = [t for i, t in enumerate(cfr) if not 60 <= i < 90]  # 0.5 s of frames missing
        info = ft.analyse(dropped, 52.5)
        self.assertTrue(info["vfr"])
        self.assertGreater(info["drift_max_ms"], 100)
        self.assertEqual(info["fps_target"], 60.0)
        self.assertEqual(ft.snap_rate(59.93), 59.94)
        self.assertEqual(ft.snap_rate(119.5), 119.88)

    def test_vfr_copy_with_ffmpeg(self):
        from mousekinetics.modules.analysis import frame_timing as ft  # noqa: PLC0415

        exe = ft.ffmpeg_exe()
        if exe is None:
            self.skipTest("no FFmpeg")
        import subprocess  # noqa: PLC0415

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        src = tmp / "src.mp4"
        vfr = tmp / "vfr.mp4"
        subprocess.run([exe, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=60:duration=2",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)], check=True)
        subprocess.run([exe, "-v", "error", "-y", "-i", str(src), "-vf", "select='not(between(n,30,59))'",
                        "-fps_mode", "passthrough", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(vfr)], check=True)
        self.assertFalse(ft.probe(src)["vfr"])
        info = ft.probe(vfr)
        self.assertTrue(info["vfr"], info)
        out = ft.cfr_copy(vfr, tmp / ft.CFR_DIR, "A1", info)
        again = ft.probe(out)
        self.assertFalse(again["vfr"], again)
        self.assertEqual(again["frames"], 120)
        msgs: list[str] = []
        self.assertEqual(ft.cfr_copy(vfr, tmp / ft.CFR_DIR, "A1", info, log=msgs.append), out)
        self.assertIn("már megvan", msgs[0])

    @staticmethod
    def _ladder_frames(fps: float, seconds: float = 2.0, dip_at: float = 1.0, dip_len: float = 0.1, depth: float = 12.0):
        """Mouse walking at 100 mm/s; paws step 40 mm every 0.4 s; fore paw dips 12 mm for ``dip_len`` s."""
        frames = []
        n = int(round(seconds * fps))
        for i in range(n):
            t = i / fps
            row = [t]
            for k in range(9):
                x = 100.0 * t + 10.0 * k
                y = -20.0 if k not in (3, 6) else 0.0
                if k in (3, 6):
                    phase = (t + (0.2 if k == 6 else 0.0)) % 0.4
                    base = 40.0 * math.floor((t + (0.2 if k == 6 else 0.0)) / 0.4)
                    x = base + (0.0 if phase < 0.2 else 40.0 * (phase - 0.2) / 0.2)
                if k == 3 and dip_at <= t < dip_at + dip_len:
                    y = depth
                row += [x, y, 0.9]
            frames.append(row)
        return frames

    def test_kinematics_same_at_any_fps(self):
        from mousekinetics.modules.review import kinematics as kin  # noqa: PLC0415

        cal = {"H_img_to_mm": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "rungs": [{"id": i, "x_mm": 20.0 * i} for i in range(30)]}
        res = {}
        for fps in (30.0, 60.0, 120.0):
            pose = {"fps": fps, "width": 640, "frames": self._ladder_frames(fps), "first_frame": 0}
            out = kin.summarize_subject(Path(tempfile.gettempdir()), pose, cal, {"runs": [], "events": []})
            res[fps] = out
            self.assertEqual([s["code"] for s in out["suspects"]], ["FOREPAW"], (fps, out["suspects"]))
        for key in ("Lepeshossz_mm", "Poz_Sebesseg_cm_mp"):
            vals = [res[f]["overall"][key] for f in res]
            self.assertTrue(all(v is not None for v in vals), (key, vals))
            self.assertLess(max(vals) - min(vals), 0.1 * max(vals), (key, vals))
        self.assertAlmostEqual(res[60.0]["overall"]["Poz_Sebesseg_cm_mp"], 10.0, delta=0.5)

        # a shallow dip of a single 60 fps frame is noise at 60 fps and stays noise at 120 fps (two frames there)
        for fps in (60.0, 120.0):
            pose = {"fps": fps, "width": 640, "frames": self._ladder_frames(fps, dip_len=1.0 / 60.0, depth=7.0),
                    "first_frame": 0}
            self.assertEqual(kin.summarize_subject(Path(tempfile.gettempdir()), pose, cal, {})["suspects"], [], fps)

    def test_interpolated_points_do_not_make_dips(self):
        from mousekinetics.modules.review import kinematics as kin  # noqa: PLC0415

        cal = {"H_img_to_mm": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "rungs": []}
        frames = self._ladder_frames(60.0)
        for f in frames:
            if 1.0 <= f[0] < 1.1:
                f[1 + 3 * 3 + 2] = kin.INTERP_CONF  # the dipping fore paw was only interpolated there
        pose = {"fps": 60.0, "width": 640, "frames": frames, "first_frame": 0}
        out = kin.summarize_subject(Path(tempfile.gettempdir()), pose, cal, {})
        self.assertEqual(out["suspects"], [])
        self.assertLess(out["overall"]["Max_Mancs_Melyseg_mm"], 1.0)
        frames[61][1 + 3 * 3 + 2] = -1.0  # set by hand counts as seen
        frames[62][1 + 3 * 3 + 2] = 0.9
        out = kin.summarize_subject(Path(tempfile.gettempdir()), pose, cal, {})
        self.assertEqual(len(out["suspects"]), 1)

    def test_pose_gap_bridging_in_time(self):
        from mousekinetics.modules.review import pose_track  # noqa: PLC0415

        def track(n, gap):
            arr = np.full((n, 9, 3), np.nan)
            for fi in range(n):
                if fi not in gap:
                    arr[fi, :] = [100.0 + fi, 200.0, 0.9]
            return arr

        # 8 missing frames: 67 ms at 120 fps is bridged, 133 ms at 60 fps is not
        gap = set(range(20, 28))
        self.assertTrue(np.isfinite(pose_track._postprocess_tracks(track(60, gap), smooth=False, fps=120.0)[24, 0, 0]))
        self.assertTrue(np.isnan(pose_track._postprocess_tracks(track(60, gap), smooth=False, fps=60.0)[24, 0, 0]))
        sm = pose_track._postprocess_tracks(track(60, set()), smooth=True, fps=120.0)
        self.assertAlmostEqual(float(sm[30, 0, 0]), 130.0, places=3)  # a straight line stays straight


class TestPoseTrainingValidation(unittest.TestCase):
    """Validation frames come from other videos (or a later block), and a new model is adopted only if not worse."""

    def test_splits(self):
        from mousekinetics.modules.review import pose_train as pt  # noqa: PLC0415

        few = [(Path("a.mp4"), i) for i in range(5)]
        self.assertEqual(pt.assign_splits(few), (["train"] * 5, "nincs"))
        many = [(Path(f"v{v}.mp4"), i) for v in range(6) for i in range(4)]
        splits, how = pt.assign_splits(many)
        self.assertEqual(how, "videó")
        by_vid = {}
        for (v, _), sp in zip(many, splits, strict=True):
            by_vid.setdefault(v, set()).add(sp)
        self.assertTrue(all(len(s) == 1 for s in by_vid.values()))  # a video is never split between train and val
        self.assertEqual(sum(1 for s in by_vid.values() if s == {"val"}), 1)
        one = [(Path("a.mp4"), i * 10) for i in range(10)]
        splits, how = pt.assign_splits(one)
        self.assertEqual(how, "időblokk")
        self.assertEqual(splits, ["train"] * 8 + ["val"] * 2)  # the last block, not every fifth frame

    def test_decision_and_eval_line(self):
        from mousekinetics.modules.review import pose_train as pt  # noqa: PLC0415

        ev = pt.parse_eval_line("eval new err=6.21 miss=0.05 n=40")
        self.assertEqual(ev, {"model": "new", "err": 6.21, "miss": 0.05, "n": 40.0})
        self.assertIsNone(pt.parse_eval_line("epoch 3/15"))
        ok, msg = pt.decide({"err": 5.0}, {"err": 7.5}, True)
        self.assertTrue(ok)
        self.assertIn("alapmodell", msg)
        ok, msg = pt.decide({"err": 9.0}, {"err": 7.5}, False)
        self.assertFalse(ok)
        self.assertIn("eddigi saját modell marad", msg)
        self.assertTrue(pt.decide(None, None, True)[0])

    def test_score(self):
        sys.path.insert(0, str(ROOT / "mousekinetics" / "modules" / "review"))
        import train_pose_cli as cli  # noqa: PLC0415

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        lbl = tmp / "a.txt"
        lbl.write_text("0 0.5 0.5 0.5 0.5 0.5 0.5 2 0.25 0.25 2 0 0 0\n", encoding="utf-8")
        items = [("a.jpg", str(lbl), 100, 100)]
        perfect = cli.score(items, lambda _p: [(50.0, 50.0), (25.0, 25.0), None])
        self.assertEqual(perfect["err"], 0.0)
        off = cli.score(items, lambda _p: [(53.0, 54.0), (25.0, 25.0), (1.0, 1.0)])  # 5 px and 0 px; invisible ignored
        self.assertAlmostEqual(off["err"], 2.5)
        miss = cli.score(items, lambda _p: None)
        self.assertEqual(miss["miss"], 1.0)
        self.assertGreater(miss["err"], 30.0)


class TestQualityAndThreshold(unittest.TestCase):
    """Per-recording reliability score, and the paw-depth threshold suggested from the review decisions."""

    def setUp(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()
        from mousekinetics.modules.review import pose  # noqa: PLC0415

        self.tmp = Path(tempfile.mkdtemp(prefix="mks_qt_"))
        app_mod._STATE["project"] = None
        self.client = TestClient(app_mod.app)
        self.client.post("/api/project/create", json={"folder": str(self.tmp / "p"), "name": "P", "code": "EXP4",
                                                      "tests": ["letra"], "sessions": [{"name": "t0"}]})
        self.subj = self.tmp / "p" / "eredmenyek" / "letra" / "t0" / "Egyed_A1_eredmenyek"
        self.subj.mkdir(parents=True)
        rows = ["Egyed_ID;Video_Fajl;Futas;Esemeny;Sorszam;Tipus_Kod;Tipus;Video_Ido_mp;Starttol_mp;Letrafok_ID;Pozicio_mm",
                "A1;A1.mp4;1;START;;;start;0.500;0;;"]
        rows += [f"A1;A1.mp4;1;HIBA;{i};FOREPAW;lábhiba;{i}.000;{i};;" for i in range(1, 13)]
        rows.append("A1;A1.mp4;1;CEL;;;cél;13.000;12.5;;")
        (self.subj / "egyed_A1_letra_hibak.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
        self.pose = pose

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_pose(self, missing_every: int = 0) -> None:
        hdr = "Kepkocka;Ido_mp;" + ";".join(f"{p}_{c}" for p in self.pose.POINTS for c in ("x", "y", "c"))
        lines = [hdr]
        for i in range(120):
            t = 1.0 + i * 0.1
            if missing_every and i % missing_every == 0:
                vals = ";".join("" for _ in range(3 * len(self.pose.POINTS)))
            else:
                vals = ";".join(f"{10 + k};{20 + k};0.90" for k in range(len(self.pose.POINTS)))
            lines.append(f"{i};{t:.3f};{vals}")
        (self.subj / self.pose.POSE_FILE).write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_quality_score_and_reasons(self) -> None:
        from mousekinetics.modules.review import quality  # noqa: PLC0415

        q = quality.compute(self.subj)
        self.assertIsNone(q["score"])  # without the body position there is no number, not an invented 85
        self.assertIn("még nincs testhelyzet-számítás", q["reasons"])
        self.assertIn("nincs markeres kalibráció (becsült kapuk és lépték)", q["reasons"])
        self._write_pose(missing_every=2)  # the mouse is missing in half of the run frames
        q = quality.subject_quality(self.subj)
        self.assertEqual(q["score"], 45)
        self.assertTrue(any("nem található" in r for r in q["reasons"]))
        (self.subj / "egyed_A1_kalibracio.json").write_text('{"check_rms_mm": 0.4}', encoding="utf-8")
        self.assertEqual(quality.subject_quality(self.subj)["score"], 60)  # the cache sees the new file
        subs = self.client.get("/api/review/subjects").json()["subjects"]
        self.assertEqual((subs[0]["quality"], len(subs[0]["quality_reasons"])), (60, 1))

    def test_threshold_rule(self) -> None:
        from mousekinetics.modules.review import thresholds  # noqa: PLC0415

        pos, neg = [6.0, 7.0, 8.0, 9.0, 10.0], [1.0, 2.0, 3.0, 4.0, 4.5]
        self.assertAlmostEqual(thresholds.best_threshold(pos, neg), 5.25)
        self.assertEqual(thresholds.rates(pos, neg, 5.25), (1.0, 1.0))
        self.assertEqual(thresholds.rates(pos, neg, 12.0), (0.0, 1.0))
        self.assertIsNone(thresholds.best_threshold(pos, []))

    def test_suggest_apply_and_reset(self) -> None:
        from mousekinetics.modules.review import kinematics, review  # noqa: PLC0415

        self._write_pose()
        ev = review.load_events(self.subj)["events"]
        decisions = {e["id"]: ("ok" if e["t"] <= 6 else "no") for e in ev}
        (self.subj / review.REVIEW_FILE).write_text(json.dumps({"decisions": decisions, "added": []}), encoding="utf-8")
        # real faults go 8 px deep, rejected flags only 3 px
        track = [(i / 10.0, 8.0 if i / 10.0 <= 6.2 else 3.0) for i in range(0, 140)]
        with mock.patch.object(kinematics, "depth_track", return_value=("px", track)):
            s = self.client.get("/api/review/threshold").json()
        row = s["units"]["px"]
        self.assertEqual((row["real"], row["rejected"], row["in_use"]), (6, 6, 12.0))
        self.assertEqual(row["suggested"], 5.5)
        self.assertEqual(row["suggested_rates"], {"sensitivity": 1.0, "specificity": 1.0})
        self.assertEqual(row["in_use_rates"]["sensitivity"], 0.0)  # the default 12 px misses every real one here

        self.assertEqual(kinematics.depth_thresholds(self.subj, "px"), (12.0, 22.0))
        r = self.client.put("/api/review/threshold", json={"depth_px": 5.5, "who": "QA"})
        self.assertEqual(r.status_code, 200)
        thr, deep = kinematics.depth_thresholds(self.subj, "px")
        self.assertEqual(thr, 5.5)
        self.assertAlmostEqual(deep, 5.5 * 22.0 / 12.0)
        self.assertEqual(kinematics.depth_thresholds(self.subj, "mm"), (5.0, 9.0))  # the other unit is untouched
        log = self.client.get("/api/audit").json()
        self.assertIn("küszöb: 5,5 px", [e["text"] for e in log["events"] if e["action"] == "kuszob"])
        self.assertEqual(self.client.put("/api/review/threshold", json={"depth_px": -1}).status_code, 400)
        self.client.put("/api/review/threshold", json={"depth_px": None, "depth_mm": None})
        self.assertFalse((self.tmp / "p" / kinematics.THRESHOLD_FILE).exists())
        self.assertEqual(kinematics.depth_thresholds(self.subj, "px"), (12.0, 22.0))


class TestLensDistortion(unittest.TestCase):
    """One-time lens calibration from a ChArUco video; marker corners and tracked points are straightened before
    the homography."""

    @classmethod
    def setUpClass(cls) -> None:
        sys.path.insert(0, str(ROOT / "tests"))
        import synthetic  # noqa: PLC0415

        from mousekinetics.modules.calib import calibrate as C  # noqa: PLC0415

        cls.syn, cls.C = synthetic, C
        cls.tmp = Path(tempfile.mkdtemp(prefix="mks_lens_"))
        cls.board_video = cls.tmp / "tabla.avi"
        synthetic.make_lens_video(str(cls.board_video))
        model = json.loads((ROOT / "mousekinetics" / "assets" / "ladder_model_default.json").read_text(encoding="utf-8"))
        cls.setup_ = C.LadderSetup.default(C.validate_model(model))
        ladder = cls.tmp / "letra.avi"
        synthetic.make_video(str(ladder), cls.setup_)
        frame, _ = C.read_frame(ladder, 1.5)
        cls.bent = synthetic.bend_image(cv2.resize(frame, synthetic.LENS_SIZE, interpolation=cv2.INTER_AREA))
        cls.true_lens = {"width": 640, "height": 480, "K": synthetic.LENS_K.tolist(), "dist": synthetic.LENS_DIST.tolist()}

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_calibrate_from_board_video(self) -> None:
        from mousekinetics.modules.calib import lens  # noqa: PLC0415

        prof = lens.calibrate_video(self.board_video)
        self.assertEqual((prof["width"], prof["height"]), (640, 480))
        self.assertGreaterEqual(prof["frames"], lens.MIN_FRAMES)
        self.assertLess(prof["rms_px"], 0.6)
        self.assertAlmostEqual(prof["dist"][0], self.syn.LENS_DIST[0], delta=0.04)
        self.assertGreater(prof["max_correction_px"], 30.0)
        # straightening, then bending again, gives back the picture point
        pts = np.array([[20.0, 15.0], [600.0, 460.0], [320.0, 240.0]])
        back = lens.distort_px(lens.undistort_px(pts, prof), prof)
        self.assertLess(float(np.max(np.abs(back - pts))), 0.05)
        # a blank video is refused with a clear reason
        blank = self.tmp / "ures.avi"
        w = cv2.VideoWriter(str(blank), cv2.VideoWriter_fourcc(*"MJPG"), 8, (320, 240))
        for _ in range(10):
            w.write(np.full((240, 320, 3), 200, np.uint8))
        w.release()
        with self.assertRaises(ValueError):
            lens.calibrate_video(blank)

    def test_fit_and_points_use_the_lens(self) -> None:
        import dataclasses  # noqa: PLC0415

        from mousekinetics.modules.analysis import ladder_calibrated as lc  # noqa: PLC0415
        from mousekinetics.modules.calib import lens  # noqa: PLC0415
        from mousekinetics.modules.review import kinematics  # noqa: PLC0415

        C = self.C
        plain = C.fit_frame(self.bent, self.setup_)
        self.assertIsNone(plain.lens)
        self.assertGreater(plain.rms_mm, 5.0)  # a straight-line model cannot follow the bent picture
        setup = dataclasses.replace(self.setup_, lenses=[self.true_lens])
        fit = C.fit_frame(self.bent, setup)
        self.assertTrue(fit.ok, fit.message)
        self.assertLess(fit.rms_mm, 1.0)
        self.assertEqual(fit.summary()["lens"]["dist"], self.true_lens["dist"])
        self.assertEqual(C.draw_overlay(self.bent, fit, setup).shape, self.bent.shape)
        # another frame size does not use this profile
        self.assertIsNone(setup.lens_for(np.zeros((720, 1280, 3), np.uint8)))
        # a picture point of the rung line maps to y = 0 mm in the review and in the engine-side script alike
        rung = np.array([[265.0, 0.0]])
        px = lens.distort_px(C.project(fit.H_mm_to_img, rung), fit.lens)[0]
        cal = {"H_img_to_mm": fit.H_img_to_mm.tolist(), "H_mm_to_img": fit.H_mm_to_img.tolist(), "lens": fit.lens,
               "start_gate_mm": 0.0, "end_gate_mm": 530.0}
        xm, ym = kinematics.project_point(float(px[0]), float(px[1]), 0, cal)
        self.assertAlmostEqual(xm, 265.0, delta=0.5)
        self.assertAlmostEqual(ym, 0.0, delta=0.5)
        self.assertLess(float(np.max(np.abs(lc.straighten(cal, [px]) - lens.undistort_px([px], fit.lens)))), 1e-6)
        self.assertLess(float(np.max(np.abs(lc.bend(cal, [[300.0, 200.0]]) - lens.distort_px([[300.0, 200.0]], fit.lens)))), 1e-6)

    def test_api(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        app_mod._STATE["project"] = None
        client = TestClient(app_mod.app)
        client.post("/api/project/create", json={"folder": str(self.tmp / "p"), "name": "L", "code": "EXP5",
                                                 "tests": ["letra"], "sessions": [{"name": "t0"}]})
        pdf = client.post("/api/calib/lens/board.pdf", json={})
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        r = client.post("/api/calib/lens", json={"path": str(self.board_video)})
        self.assertEqual(r.status_code, 200, r.text)
        lenses = r.json()["lenses"]
        self.assertEqual((len(lenses), lenses[0]["width"]), (1, 640))
        self.assertNotIn("K", lenses[0])
        self.assertEqual(len(app_mod._setup(app_mod._project()).lenses), 1)
        self.assertEqual(client.get("/api/calib").json()["saved"], [])  # the profile is not taken for a calibration
        log = client.get("/api/audit").json()["events"]
        self.assertTrue(any(e["action"] == "lencse" and "640x480" in e["text"] for e in log))
        r = client.delete("/api/calib/lens", params={"width": 640, "height": 480})
        self.assertEqual(r.json()["lenses"], [])
