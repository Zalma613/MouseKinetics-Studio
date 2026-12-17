"""Calibration with any marker layout, and videos whose container reports a wrong length."""

from __future__ import annotations

import unittest

import cv2
import numpy as np

from mousekinetics.core import videocount
from mousekinetics.modules.calib import calibrate as C
from mousekinetics.modules.prep import aruco_sheet

MODEL = {"metadata": {"length_mm": 530.0}, "rungs": [{"x_mm": 10.0}, {"x_mm": 520.0}]}
H_TRUE = cv2.getPerspectiveTransform(np.float32([[0, -200], [530, -200], [530, 100], [0, 100]]),
                                     np.float32([[60, 100], [1230, 80], [1250, 620], [40, 640]])).astype(np.float64)


def _corners(markers: list[C.MarkerPos], size: float = 25.0, noise: float = 0.0) -> dict[int, np.ndarray]:
    rng = np.random.default_rng(1)
    out = {}
    for m in markers:
        pts = C.project(H_TRUE, C.marker_plane_corners(m, size))
        out[m.id] = pts + rng.normal(0.0, noise, pts.shape)
    return out


class FakeCap:
    """A capture that claims ``reported`` frames but holds only ``real``."""

    def __init__(self, reported: int, real: int) -> None:
        self.reported, self.real, self.pos = reported, real, 0

    def get(self, prop: int) -> float:
        return float(self.reported) if prop == cv2.CAP_PROP_FRAME_COUNT else 0.0

    def set(self, prop: int, value: float) -> bool:
        self.pos = int(value)
        return True

    def read(self):
        return (self.pos < self.real), None


class TestWrongContainerLength(unittest.TestCase):
    def test_reported_count_is_kept_when_true(self) -> None:
        self.assertEqual(videocount.count_frames(FakeCap(500, 500)), 500)

    def test_wrong_count_is_found_by_bisection(self) -> None:
        for reported, real in ((3_476_856, 3479), (10, 7), (1, 1), (0, 120), (5000, 1)):
            self.assertEqual(videocount.count_frames(FakeCap(reported, real)), real, (reported, real))
        self.assertEqual(videocount.count_frames(FakeCap(100, 0)), 0)


class TestAnyLayout(unittest.TestCase):
    def test_markers_on_one_side_only(self) -> None:
        # two rows above the rung line, three columns across the ladder: no marker below the rungs
        ms = [C.MarkerPos(2 * i + j, x, y) for i, x in enumerate((12.0, 265.0, 518.0)) for j, y in enumerate((-150.0, -100.0))]
        setup = C.LadderSetup(markers=ms, model=MODEL)
        fit = C.fit_corners(_corners(ms, noise=0.2), setup)
        self.assertTrue(fit.ok, fit.message)
        self.assertLess(fit.rms_mm, 0.5)
        self.assertLess(fit.extrap_mm, C.EXTRAP_WARN_MM)
        probe = np.array([[10.0, 0.0], [265.0, 10.0], [520.0, -10.0]])
        back = C.project(fit.H_img_to_mm, C.project(H_TRUE, probe))
        self.assertLess(float(np.max(np.linalg.norm(back - probe, axis=1))), 1.5)

    def test_markers_too_close_together_are_refused(self) -> None:
        ms = [C.MarkerPos(0, 12.0, -150.0), C.MarkerPos(1, 12.0, -100.0)]
        fit = C.fit_corners(_corners(ms), C.LadderSetup(markers=ms, model=MODEL))
        self.assertFalse(fit.ok)
        self.assertGreater(fit.extrap_mm, C.EXTRAP_FAIL_MM)
        self.assertIn("elrendezése", fit.message)

    def test_turned_markers(self) -> None:
        ms = [C.MarkerPos(0, 40.0, -80.0, 90), C.MarkerPos(1, 260.0, -80.0, 180), C.MarkerPos(2, 480.0, -80.0, 270),
              C.MarkerPos(3, 150.0, -150.0, 0)]
        ppm, x0, y0 = 4.0, -20.0, -200.0
        canvas = np.full((int(320 * ppm), int(560 * ppm)), 255, np.uint8)
        for m in ms:
            s = int(25 * ppm)
            img = cv2.resize(aruco_sheet.marker_image("DICT_4X4_50", m.id, 20, 0), (s, s), interpolation=cv2.INTER_NEAREST)
            for _ in range(m.rot // 90):
                img = cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
            cx, cy = int((m.x_mm - x0) * ppm), int((m.y_mm - y0) * ppm)
            canvas[cy - s // 2: cy - s // 2 + s, cx - s // 2: cx - s // 2 + s] = img
        to_mm = np.array([[1 / ppm, 0, x0], [0, 1 / ppm, y0], [0, 0, 1]])
        frame = cv2.cvtColor(cv2.warpPerspective(canvas, H_TRUE @ to_mm, (1300, 700), borderValue=255), cv2.COLOR_GRAY2BGR)
        right = C.fit_frame(frame, C.LadderSetup(markers=ms, model=MODEL))
        self.assertEqual(right.used_ids, [0, 1, 2, 3])
        self.assertLess(right.rms_mm, 0.6, right.message)
        flat = C.fit_frame(frame, C.LadderSetup(markers=[C.MarkerPos(m.id, m.x_mm, m.y_mm) for m in ms], model=MODEL))
        self.assertGreater(flat.rms_mm, 5.0)

    def test_rotation_is_validated_and_saved(self) -> None:
        setup = C.LadderSetup(markers=[C.MarkerPos(0, 0, 0, 45), C.MarkerPos(1, 100, 0)], model=MODEL)
        with self.assertRaises(ValueError):
            C.validate_setup(setup)
        ok = C.LadderSetup(markers=[C.MarkerPos(0, 0, 0, 90), C.MarkerPos(1, 100, 0)], model=MODEL)
        back = C.LadderSetup.from_json(ok.to_json(), MODEL)
        self.assertEqual([m.rot for m in back.markers], [90, 0])
        old = C.LadderSetup.from_json({"markers": [{"id": 3, "x_mm": 1, "y_mm": 2}]}, MODEL)
        self.assertEqual(old.markers[0].rot, 0)


if __name__ == "__main__":
    unittest.main()


class TestOverlayOfBadFit(unittest.TestCase):
    def test_rungs_are_not_drawn_when_the_fit_is_wrong(self) -> None:
        ms = [C.MarkerPos(i, 12.0 + 100 * i, -50.0 - 30 * (i % 2)) for i in range(4)]
        corners = _corners(ms)
        wrong = C.LadderSetup(markers=[C.MarkerPos(m.id, m.x_mm + 60 * (m.id % 2), m.y_mm + 40 * m.id) for m in ms], model=MODEL)
        good = C.LadderSetup(markers=ms, model=MODEL)
        frame = np.zeros((720, 1280, 3), np.uint8)
        bad_fit, ok_fit = C.fit_corners(corners, wrong), C.fit_corners(corners, good)
        self.assertFalse(bad_fit.ok)
        self.assertTrue(ok_fit.ok, ok_fit.message)
        white = lambda img: int(np.sum(np.all(img == 255, axis=2)))  # noqa: E731  the rung-line colour
        self.assertEqual(white(C.draw_overlay(frame, bad_fit, wrong)), 0)
        self.assertGreater(white(C.draw_overlay(frame, ok_fit, good)), 0)


class TestLayoutFromDistances(unittest.TestCase):
    TRUE = {"S": (0.0, 0.0), "E": (530.0, 0.0), "m0": (60.0, -170.0), "m1": (60.0, -105.0), "m2": (265.0, -170.0),
            "m3": (265.0, -105.0), "m4": (470.0, -170.0), "m5": (470.0, -105.0)}

    def _image(self) -> dict[str, tuple[float, float]]:
        names = list(self.TRUE)
        px = C.project(H_TRUE, np.array([self.TRUE[k] for k in names]))
        rough = px + np.random.default_rng(2).normal(0, 6.0, px.shape)  # clicks and detections are not exact
        return {k: (float(p[0]), float(p[1])) for k, p in zip(names, rough, strict=True)}

    def test_pairs_make_it_rigid_and_places_come_back(self) -> None:
        from mousekinetics.modules.calib import layout  # noqa: PLC0415

        img = self._image()
        pairs = layout.suggest_pairs(img)
        self.assertGreaterEqual(len(pairs) + 1, 2 * len(img) - 3)  # rigid; the ladder length counts as one
        rng = np.random.default_rng(3)
        measures = [(a, b, float(np.hypot(*(np.subtract(self.TRUE[a], self.TRUE[b])))) + rng.normal(0, 0.3)) for a, b in pairs]
        measures.append(("S", "E", 530.0))
        out = layout.solve_layout(img, measures)
        self.assertTrue(out["rigid"])
        self.assertLess(out["rms_mm"], 1.0)
        for k, (x, y) in self.TRUE.items():
            self.assertAlmostEqual(out["positions"][k][0], x, delta=2.5, msg=k)
            self.assertAlmostEqual(out["positions"][k][1], y, delta=2.5, msg=k)

    def test_a_mistyped_distance_shows_in_the_residuals(self) -> None:
        from mousekinetics.modules.calib import layout  # noqa: PLC0415

        img = self._image()
        pairs = layout.suggest_pairs(img)
        measures = [(a, b, float(np.hypot(*(np.subtract(self.TRUE[a], self.TRUE[b]))))) for a, b in pairs] + [("S", "E", 530.0)]
        measures[3] = (measures[3][0], measures[3][1], measures[3][2] + 40.0)
        out = layout.solve_layout(img, measures)
        self.assertGreater(out["max_mm"], 0.3)  # exact data fits to 0; the final check is the marker fit itself

    def test_errors_and_rotation(self) -> None:
        from mousekinetics.modules.calib import layout  # noqa: PLC0415

        with self.assertRaises(ValueError):
            layout.solve_layout({"m0": (0, 0)}, [("m0", "m0", 5.0)])
        sq = [[0, 0], [10, 0], [10, 10], [0, 10]]
        self.assertEqual(layout.marker_rotation(sq, (0, 0), (100, 0)), 0)
        down = [[10, 0], [10, 10], [0, 10], [0, 0]]  # top edge points down: turned 90 clockwise
        self.assertEqual(layout.marker_rotation(down, (0, 0), (100, 0)), 90)
        self.assertEqual(layout.marker_rotation(sq, (0, 0), (0, 100)), 270)


class TestLayoutApi(unittest.TestCase):
    def test_places_from_distances_through_the_api(self) -> None:
        import tempfile  # noqa: PLC0415
        from pathlib import Path  # noqa: PLC0415

        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()
        from tests import synthetic  # noqa: PLC0415

        tmp = Path(tempfile.mkdtemp(prefix="mks_lay_"))
        model = {"metadata": {"length_mm": 530.0}, "rungs": [{"x_mm": 10.0}]}
        truth = C.LadderSetup.default(model)
        video = str(tmp / "m.avi")
        synthetic.make_video(video, truth)
        client = TestClient(app_mod.app)
        app_mod._STATE["project"] = None
        self.assertEqual(client.post("/api/project/create", json={"folder": str(tmp / "p"), "name": "L", "code": "LAY", "tests": ["letra"],
                                                                  "sessions": [{"name": "A"}]}).status_code, 200)
        px = client.post("/api/calib/markers_px", json={"path": video, "t_s": 1.0}).json()
        self.assertEqual(len(px["markers"]), 6)
        H = synthetic.true_homography()
        pts = {f"m{m['id']}": m["center"] for m in px["markers"]}
        pts["S"], pts["E"] = [float(v) for v in C.project(H, np.array([[0.0, 0.0]]))[0]], [float(v) for v in C.project(H, np.array([[530.0, 0.0]]))[0]]
        pairs = client.post("/api/calib/layout/pairs", json={"points": pts}).json()["pairs"]
        self.assertGreaterEqual(len(pairs), 6)
        mm = {f"m{m.id}": (m.x_mm, m.y_mm) for m in truth.markers} | {"S": (0.0, 0.0), "E": (530.0, 0.0)}
        measures = [{"a": a, "b": b, "mm": float(np.hypot(*(np.subtract(mm[a], mm[b]))))} for a, b in pairs]
        corners = {f"m{m['id']}": m["corners"] for m in px["markers"]}
        r = client.post("/api/calib/layout", json={"points": pts, "width": px["width"], "height": px["height"], "measures": measures,
                                                   "corners": corners})
        self.assertEqual(r.status_code, 200, r.text)
        out = r.json()
        self.assertLess(out["rms_mm"], 0.5)
        for m in out["markers"]:
            self.assertAlmostEqual(m["x_mm"], mm[f"m{m['id']}"][0], delta=3.0)
            self.assertAlmostEqual(m["y_mm"], mm[f"m{m['id']}"][1], delta=3.0)
            self.assertEqual(m["rot"], 0)
        self.assertEqual(client.post("/api/calib/layout/pairs", json={"points": {"m0": [1, 2]}}).status_code, 400)
