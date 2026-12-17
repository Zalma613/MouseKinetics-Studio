"""Regression tests: animal-table parsing, analysis status per trial, the job queue, audit log, updater, safe writes."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("MKS_BACKUP_OFF", "1")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mousekinetics.core import audit  # noqa: E402
from mousekinetics.core.animals import parse_animals  # noqa: E402
from mousekinetics.core.fsutil import atomic_write_text  # noqa: E402
from mousekinetics.core.project import create_project  # noqa: E402
from mousekinetics.core.updater import verify_digest  # noqa: E402
from mousekinetics.modules.analysis import inventory as inv  # noqa: E402
from mousekinetics.modules.analysis import jobs as jobs_mod  # noqa: E402
from mousekinetics.modules.analysis.engine import Engine  # noqa: E402


class _Tmp(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_rob_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestAnimalTable(unittest.TestCase):
    def test_extra_cells_are_ignored(self) -> None:
        cols, rows = parse_animals("Egyed_ID;Csoport\nA1;K;felesleges\nA2;D\n")
        self.assertEqual(cols, ["Egyed_ID", "Csoport"])
        self.assertEqual(rows, [{"Egyed_ID": "A1", "Csoport": "K"}, {"Egyed_ID": "A2", "Csoport": "D"}])

    def test_commas_in_notes_keep_the_semicolon_table(self) -> None:
        _, rows = parse_animals("Egyed_ID;Megjegyzes\nA1;fáradt, sovány, gyenge, lassú\n")
        self.assertEqual(rows[0]["Megjegyzes"], "fáradt, sovány, gyenge, lassú")

    def test_comma_table_bom_and_blank_lines(self) -> None:
        _, rows = parse_animals("﻿\n\nEgyed_ID,Csoport\nA1,K\n")
        self.assertEqual(rows, [{"Egyed_ID": "A1", "Csoport": "K"}])


class TestAnalysedPerTrial(_Tmp):
    def setUp(self) -> None:
        super().setUp()
        from mousekinetics.modules.analysis import clipcheck as _cc  # noqa: PLC0415

        self._cc_old, _cc.LENIENT_UNREADABLE = _cc.LENIENT_UNREADABLE, True  # placeholder bytes stand in for videos
        self.addCleanup(setattr, _cc, "LENIENT_UNREADABLE", self._cc_old)

    def test_second_trial_does_not_mark_the_first(self) -> None:
        p = create_project(self.tmp / "p", "P", "EXP1", ["letra"], [{"name": "t0"}])
        rec = p.folder / "felvetelek" / "t0"
        rec.mkdir(parents=True)
        for n in ("EXP1_letra_t0_A1_p1.mp4", "EXP1_letra_t0_A1_p2.mp4", "EXP1_letra_t0_A10_p1.mp4"):
            (rec / n).write_bytes(b"x")
        out = inv.out_dir(p, "letra", "t0")
        (out / "Egyed_A1_p2_eredmenyek").mkdir(parents=True)
        inv.write_sources(out, [{"path": str(rec / "EXP1_letra_t0_A1_p2.mp4"), "animal": "A1", "trial": 2}])
        status = {i["name"]: i["status"] for i in inv.scan(p)}
        self.assertEqual(status["EXP1_letra_t0_A1_p2.mp4"], "elemezve")
        self.assertEqual(status["EXP1_letra_t0_A1_p1.mp4"], "új")
        self.assertEqual(status["EXP1_letra_t0_A10_p1.mp4"], "új")
        (out / "Egyed_A1_eredmenyek").mkdir()
        inv.write_sources(out, [{"path": str(rec / "EXP1_letra_t0_A1_p1.mp4"), "animal": "A1", "trial": 1}])
        status = {i["name"]: i["status"] for i in inv.scan(p)}
        self.assertEqual(status["EXP1_letra_t0_A1_p1.mp4"], "elemezve")


_NO_CFR = {"cfr": False}  # no FFmpeg frame-timing probe: these tests only look at the queue


class _FakeProc:
    def __init__(self) -> None:
        self.pid = 999999
        self.stdout = _Lines(["ok\n"])

    def wait(self) -> int:
        return 0

    def poll(self) -> int:
        return 0


class _Lines(list):
    def close(self) -> None:
        pass


class TestJobQueue(_Tmp):
    def _engine(self) -> Engine:
        return Engine(folder=self.tmp, python=sys.executable, version="t")

    def _video(self) -> dict:
        v = self.tmp / "v.mp4"
        v.write_bytes(b"x")
        return {"path": str(v), "animal": "A1", "trial": 1}

    def test_unexpected_error_does_not_leave_the_queue_busy(self) -> None:
        r = jobs_mod.JobRunner()
        with mock.patch.object(jobs_mod, "stage", side_effect=KeyError("boom")):
            job = r.submit(self._engine(), "hotpad", "hotpad", "t0", [self._video()],
                           self.tmp / "p" / "eredmenyek" / "hotpad" / "t0", _NO_CFR)
            self.assertTrue(r.wait(10))
        self.assertEqual(job.state, "hiba")
        self.assertIn("boom", job.message)
        self.assertFalse(r.busy())
        # the queue still works afterwards
        with mock.patch.object(jobs_mod.subprocess, "Popen", return_value=_FakeProc()):
            job2 = r.submit(self._engine(), "hotpad", "hotpad", "t0", [self._video()],
                            self.tmp / "p" / "eredmenyek" / "hotpad" / "t0", _NO_CFR)
            self.assertTrue(r.wait(10))
        self.assertEqual(job2.state, "kész")

    def test_job_queued_while_another_one_is_finishing_still_runs(self) -> None:
        r = jobs_mod.JobRunner()
        out = self.tmp / "p" / "eredmenyek" / "hotpad" / "t0"
        with mock.patch.object(jobs_mod.subprocess, "Popen", side_effect=lambda *a, **k: _FakeProc()):
            j1 = r.submit(self._engine(), "hotpad", "hotpad", "t0", [self._video()], out, _NO_CFR)
            j2 = r.submit(self._engine(), "hotpad", "hotpad", "t0", [self._video()], out, _NO_CFR)
            self.assertTrue(r.wait(10))
        self.assertEqual((j1.state, j2.state), ("kész", "kész"))

    def _gated_runner(self, gate: threading.Event, started: list) -> jobs_mod.JobRunner:
        r = jobs_mod.JobRunner()

        def run(job):
            started.append(job.id)
            gate.wait(5)
            r._end(job, "kész", "")

        r._run = run  # type: ignore[method-assign]
        return r

    def _wait_started(self, started: list, n: int) -> None:
        for _ in range(200):
            if len(started) >= n:
                return
            time.sleep(0.01)

    def test_engine_jobs_run_one_at_a_time_by_default_but_beep_job_has_its_own_lane(self) -> None:
        gate, started = threading.Event(), []
        r = self._gated_runner(gate, started)
        base = self.tmp / "p" / "eredmenyek"
        e = self._engine()
        j1 = r.submit(e, "hotpad", "hotpad", "t0", [self._video()], base / "a", _NO_CFR)
        j2 = r.submit(e, "hotpad", "hotpad", "t1", [self._video()], base / "b", _NO_CFR)
        j3 = r.submit(e, "hotpad-hang", "hotpad", "t2", [self._video()], base / "c", _NO_CFR)
        self._wait_started(started, 2)
        time.sleep(0.1)
        self.assertEqual(sorted(started), [j1.id, j3.id])  # j2 waits for j1
        self.assertEqual(j2.state, "sorban")
        gate.set()
        self.assertTrue(r.wait(10))
        self.assertEqual(j2.state, "kész")

    def test_parallel_setting_and_same_result_folder_wait(self) -> None:
        gate, started = threading.Event(), []
        r = self._gated_runner(gate, started)
        r.set_parallel(2)
        base = self.tmp / "p" / "eredmenyek"
        e = self._engine()
        j1 = r.submit(e, "hotpad", "hotpad", "t0", [self._video()], base / "a", _NO_CFR)
        j2 = r.submit(e, "hotpad", "hotpad", "t1", [self._video()], base / "b", _NO_CFR)
        j3 = r.submit(e, "hotpad", "hotpad", "t0", [self._video()], base / "a", _NO_CFR)  # same folder as j1
        self._wait_started(started, 2)
        time.sleep(0.1)
        self.assertEqual(sorted(started), [j1.id, j2.id])
        self.assertEqual(j3.state, "sorban")
        gate.set()
        self.assertTrue(r.wait(10))
        self.assertEqual(j3.state, "kész")

    def test_cancel_while_looking_for_calibrations_starts_no_process(self) -> None:
        r = jobs_mod.JobRunner()

        def calibrate(job, folder, names):
            r.cancel(job.id)
            return {}

        r.calibrate = calibrate
        with mock.patch.object(jobs_mod.subprocess, "Popen") as popen:
            job = r.submit(self._engine(), "letra", "letra", "t0", [self._video()],
                           self.tmp / "p" / "eredmenyek" / "letra" / "t0", _NO_CFR)
            self.assertTrue(r.wait(10))
        popen.assert_not_called()
        self.assertEqual(job.state, "leállítva")

    def test_each_job_keeps_its_engine(self) -> None:
        r = jobs_mod.JobRunner()
        e1, e2 = self._engine(), Engine(folder=self.tmp, python="masik-python", version="2")
        seen = []
        with mock.patch.object(jobs_mod.subprocess, "Popen", side_effect=lambda cmd, **k: seen.append(cmd[0]) or _FakeProc()):
            out = self.tmp / "p" / "eredmenyek" / "hotpad" / "t0"
            r.submit(e1, "hotpad", "hotpad", "t0", [self._video()], out, _NO_CFR)  # same folder: one after the other
            r.submit(e2, "hotpad", "hotpad", "t0", [self._video()], out, _NO_CFR)
            self.assertTrue(r.wait(10))
        self.assertEqual(seen, [sys.executable, "masik-python"])


class TestAuditLog(_Tmp):
    def test_coalescing_replaces_only_the_last_line(self) -> None:
        audit.log(self.tmp, "naplo", {"n": 1})
        audit.log(self.tmp, "naplo", {"n": 2}, key="2027-01-01")
        audit.log(self.tmp, "naplo", {"n": 3}, key="2027-01-01")
        big = "x" * 20000  # longer than one read block
        audit.log(self.tmp, "atnezes", {"n": 4}, key=big)
        audit.log(self.tmp, "atnezes", {"n": 5}, key=big)
        ev = audit.read(self.tmp)
        self.assertEqual([e["details"]["n"] for e in ev], [1, 3, 5])
        self.assertIn("first_time", ev[1])
        self.assertTrue((self.tmp / audit.LOG_FILE).read_text(encoding="utf-8").endswith("}\n"))

    def test_new_actions_have_labels(self) -> None:
        for a in ("import_eredmeny", "hotpad_csippanas", "hotpad_vegpont"):
            self.assertIn(a, audit.ACTIONS)


class TestRepoHygiene(unittest.TestCase):
    def test_gitignore_covers_project_data(self) -> None:
        text = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        for pat in ("Teszt2/", "**/jegyzokonyv.jsonl", "**/elemzes.json", "**/felvetelek/", "**/eredmenyek/"):
            self.assertIn(pat, text)


class TestSmallHelpers(_Tmp):
    def test_digest(self) -> None:
        f = self.tmp / "u.bin"
        f.write_bytes(b"frissites")
        good = "sha256:" + hashlib.sha256(b"frissites").hexdigest()
        verify_digest(f, good)
        verify_digest(f, "")  # no digest: nothing to check
        with self.assertRaises(RuntimeError):
            verify_digest(f, "sha256:" + "0" * 64)
        self.assertFalse(f.exists())  # a bad download is not kept

    def test_missing_digest_is_refused_when_required(self) -> None:
        from mousekinetics.core.updater import has_sha256  # noqa: PLC0415

        f = self.tmp / "u.bin"
        f.write_bytes(b"x")
        self.assertFalse(has_sha256(""))
        self.assertFalse(has_sha256("md5:abc"))
        self.assertTrue(has_sha256("sha256:" + "0" * 64))
        with self.assertRaises(RuntimeError):
            verify_digest(f, "", required=True)
        self.assertFalse(f.exists())  # nothing unverified stays on disk

    def test_atomic_write(self) -> None:
        f = self.tmp / "a.json"
        atomic_write_text(f, json.dumps({"a": 1}))
        atomic_write_text(f, json.dumps({"a": 2}))
        self.assertEqual(json.loads(f.read_text(encoding="utf-8")), {"a": 2})
        self.assertEqual([x.name for x in self.tmp.iterdir()], ["a.json"])


class TestApiErrors(_Tmp):
    def setUp(self) -> None:
        super().setUp()
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        self.app_mod = app_mod
        app_mod._STATE["project"] = None
        self.client = TestClient(app_mod.app)
        self.client.post("/api/project/create", json={"folder": str(self.tmp / "p"), "name": "P", "code": "EXP3",
                                                      "tests": ["letra"], "sessions": [{"name": "t0"}]})

    def test_pose_with_a_foreign_folder_is_a_400(self) -> None:
        r = self.client.get("/api/review/pose", params={"folder": str(self.tmp)})
        self.assertEqual(r.status_code, 400)
        r = self.client.put("/api/review/pose/fix", json={"folder": str(self.tmp), "frame": 0, "point": "nose"})
        self.assertEqual(r.status_code, 400)

    def test_animal_table_with_extra_cells(self) -> None:
        r = self.client.put("/api/project/animals", json={"csv_text": "Egyed_ID;Csoport\nA1;K;x\n"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual([a["Egyed_ID"] for a in r.json()["animals"]], ["A1"])

    def test_phone_page_and_chunked_upload(self) -> None:
        page = self.client.get("/telefon")
        self.assertEqual(page.status_code, 200)
        self.assertIn("telefon.js?v=", page.text)
        self.assertNotIn("__VERSION__", page.text)
        q = {"id": "abc123def456", "filename": "EXP3_A1_letra_t0_p1.mp4", "session": "t0", "animal": "A1", "test": "letra"}
        post = lambda n, body, last=0: self.client.post(  # noqa: E731
            "/api/record/phone-chunk", params={**q, "n": n, "last": last}, content=body)
        self.assertEqual(post(1, b"x").status_code, 409)  # the first piece has not arrived
        self.assertEqual(post(0, b"AAAA").json()["next"], 1)
        self.assertEqual(post(0, b"AAAA").json()["next"], 1)  # a repeated piece is not stored twice
        self.assertEqual(post(2, b"zz").status_code, 409)  # a piece is missing
        self.assertEqual(post(1, b"BBBB").json()["next"], 2)
        done = post(2, b"CC", last=1).json()
        self.assertTrue(done["done"])
        saved = Path(done["path"])
        self.assertEqual(saved.read_bytes(), b"AAAABBBBCC")
        self.assertFalse(list(saved.parent.glob(".*.part")))
        self.assertEqual(self.client.post("/api/record/phone-chunk", params={**q, "id": "x", "n": 0}, content=b"").status_code, 400)

    def test_phone_upload_limits_and_cleanup(self) -> None:
        from mousekinetics.api import record as rec_api
        q = {"id": "limit123456", "filename": "EXP3_A1_letra_t0_p1.mp4", "session": "t0", "animal": "A1", "test": "letra"}
        post = lambda n, body: self.client.post(  # noqa: E731
            "/api/record/phone-chunk", params={**q, "n": n}, content=body)
        with mock.patch.object(rec_api, "MAX_CHUNK_BYTES", 8):
            self.assertEqual(post(0, b"x" * 9).status_code, 413)  # one piece too big
        self.assertEqual(post(0, b"AAAA").status_code, 200)
        with mock.patch.object(rec_api, "MAX_UPLOAD_BYTES", 6):
            self.assertEqual(post(1, b"BBBB").status_code, 413)  # the video grows past the limit
        api = self.app_mod.studio.record
        self.assertNotIn("limit123456", api.phone_uploads)  # given up: entry and file are gone
        self.assertEqual(post(0, b"AAAA").status_code, 200)
        parts = list(self.tmp.rglob(".*.part"))
        self.assertEqual(len(parts), 1)
        self.assertEqual(api.cleanup_phone_uploads(), 0)  # still fresh
        self.assertEqual(api.cleanup_phone_uploads(now=time.time() + 7200), 1)
        self.assertFalse(list(self.tmp.rglob(".*.part")))
        self.assertEqual(api.phone_uploads, {})

    def test_package_check_is_cached_until_an_install(self) -> None:
        a = self.app_mod
        a._PKG_CACHE.clear()
        with mock.patch.object(a.ana_engine, "missing_packages", return_value=["torch"]) as mp:
            self.assertEqual(a._missing("py"), ["torch"])
            self.assertEqual(a._missing("py"), ["torch"])
            self.assertEqual(mp.call_count, 1)
            a._INSTALLER.generation += 1  # an install run finished
            mp.return_value = []
            self.assertEqual(a._missing("py"), [])
            self.assertEqual(mp.call_count, 2)
        with mock.patch.object(a.ana_engine, "missing_packages", return_value=["matplotlib"]):
            self.assertEqual(a._STATS_API._stats_packages(Engine(folder=self.tmp, python="py")), ["matplotlib"])


class TestPairwiseHolm(unittest.TestCase):
    def test_holm(self) -> None:
        from mousekinetics.modules.stats.explorer import _holm  # noqa: PLC0415

        rows = [{"p_value": 0.01}, {"p_value": 0.04}, {"p_value": 0.03}]
        _holm(rows)
        self.assertEqual([r["p_adj"] for r in rows], [0.03, 0.06, 0.06])
        self.assertEqual([r["sig"] for r in rows], ["*", "ns", "ns"])

    def test_three_groups_are_corrected(self) -> None:
        try:
            import scipy.stats as sc  # noqa: PLC0415
        except ImportError:
            self.skipTest("scipy missing")
        from mousekinetics.modules.stats.explorer import _between_test  # noqa: PLC0415

        vals = {"A": [1.0, 1.1, 0.9, 1.2, 1.0], "B": [1.5, 1.6, 1.4, 1.7, 1.5], "C": [1.05, 1.0, 1.1, 0.95, 1.15]}
        res = _between_test(sc, ["A", "B", "C"], vals, "parametric")
        self.assertEqual(len(res["pairwise"]), 3)
        for r in res["pairwise"]:
            self.assertGreaterEqual(r["p_adj"], r["p_value"])
            self.assertEqual(r["adjust"], "Holm")


class TestFrameRateCheck(_Tmp):
    def test_rule(self) -> None:
        from mousekinetics.modules.record.recorder import frame_rate_check  # noqa: PLC0415

        self.assertEqual(frame_rate_check(301, 0.0, 5.0, 60.0), (60.0, ""))  # 300 intervals in 5 s
        real, warn = frame_rate_check(261, 0.0, 5.0, 60.0)  # 52 fps written as 60: the clock runs 15 % fast
        self.assertEqual(real, 52.0)
        self.assertIn("52.0 fps", warn)
        self.assertIn("fájl: 60 fps", warn)
        self.assertEqual(frame_rate_check(50, 0.0, 1.0, 60.0), (0.0, ""))  # too short to judge
        self.assertEqual(frame_rate_check(0, None, None, 60.0), (0.0, ""))

    def test_recording_with_a_slower_camera_is_flagged(self) -> None:
        from mousekinetics.modules.record import recorder as rec  # noqa: PLC0415

        r = rec.Recorder(rec.RecSettings("EXP3", self.tmp), lambda s: self.tmp / "felvetelek" / s)
        r.start(rec.SyntheticSource(rate=25.0))
        try:
            for _ in range(100):  # first frame
                if r.latest is not None:
                    break
                time.sleep(0.02)
            with r.lock:  # a camera that reports 40 fps but delivers 25 (and no start-up probe to correct it)
                r._fps_probe = [0.0] * 40
                r.fps = 40.0
            r.manual_start("A1", "letra", "t0")
            time.sleep(3.0)
            r.stop_recording()
        finally:
            r.stop_camera()
        done = r.history[0]
        self.assertEqual(done.fps_file, 40.0)
        self.assertAlmostEqual(done.fps_real, 25.0, delta=5.0)
        self.assertIn("Valós képsebesség", done.quality)
        log = (self.tmp / "felvetelek.csv").read_text(encoding="utf-8-sig")
        self.assertIn("Valós képsebesség", log)



class TestTlsCert(unittest.TestCase):
    def test_self_signed_cert_per_ip(self):
        import tempfile
        from unittest import mock

        from mousekinetics.core import tlscert

        try:
            import cryptography  # noqa: F401
        except ImportError:
            self.skipTest("cryptography is not installed")
        with tempfile.TemporaryDirectory() as d, mock.patch.dict("os.environ", {"MKS_SETTINGS_DIR": d}):
            files = tlscert.ensure_cert("192.168.1.20")
            self.assertIsNotNone(files)
            self.assertTrue(files[0].exists() and files[1].exists())
            self.assertEqual(tlscert.ensure_cert("192.168.1.20"), files)  # reused
            self.assertIsNone(tlscert.ensure_cert("not-an-ip"))


class TestPhoneSource(unittest.TestCase):
    def test_frames_pushed_become_camera_frames(self):
        import cv2
        import numpy as np

        from mousekinetics.modules.record import recorder as rec

        src = rec.PhoneSource()
        self.assertFalse(src.connected)
        self.assertEqual(src.read(), (False, None))
        img = np.full((48, 64, 3), 90, np.uint8)
        ok, buf = cv2.imencode(".jpg", img)
        self.assertTrue(ok)
        self.assertFalse(src.push(b"not a jpeg"))
        base = time.monotonic()
        clock = iter([base + 0.01 * i for i in range(100)])  # 100 frames a second, whatever the OS clock
        with mock.patch.object(rec.time, "monotonic", lambda: next(clock)):
            for _ in range(12):
                self.assertTrue(src.push(buf.tobytes()))
        src.last_t = time.monotonic()
        self.assertTrue(src.connected)
        self.assertEqual((src.width, src.height), (64, 48))
        ok, frame = src.read()
        self.assertTrue(ok)
        self.assertEqual(frame.shape, (48, 64, 3))
        self.assertAlmostEqual(src.fps, 100.0, delta=1.0)
        src.new_connection()
        self.assertTrue(src.push(buf.tobytes(), 5))
        n = len(src._times)
        self.assertTrue(src.push(buf.tobytes(), 4))  # a late frame is skipped, not an error
        self.assertEqual(len(src._times), n)
        src.new_connection()
        self.assertTrue(src.push(buf.tobytes(), 0))  # a new connection counts again from the start
        self.assertEqual(len(src._times), n + 1)

    def test_phone_feed_websocket(self):
        import cv2
        import numpy as np
        from fastapi.testclient import TestClient

        from tests.appfixture import make_app_module  # noqa: PLC0415

        appmod = make_app_module()

        ok, buf = cv2.imencode(".jpg", np.full((48, 64, 3), 120, np.uint8))
        client = TestClient(appmod.app)
        with client.websocket_connect("/api/record/phone-feed") as ws:
            for _ in range(3):
                ws.send_bytes((7).to_bytes(4, "big") + buf.tobytes())
            appmod._PHONE.command({"cmd": "stop"})
            got = [ws.receive_json() for _ in range(4)]
            self.assertEqual(sum(1 for m in got if m == {"ack": 7}), 3)  # every picture is answered, the phone paces itself by it
            self.assertIn({"cmd": "stop"}, got)  # the computer's commands reach the phone
        st = client.get("/api/record/phone-status").json()
        self.assertTrue(st["connected"])
        self.assertEqual((st["width"], st["height"]), (64, 48))
        r = client.post("/api/record/camera", json={"index": 99})
        self.assertIn(r.status_code, (200, 409))  # 409 only because no project is open here


class TestPhoneLocalRecording(_Tmp):
    def test_recording_on_a_phone_source_is_a_command_not_a_file(self) -> None:
        from mousekinetics.modules.record import recorder as rec  # noqa: PLC0415

        class Phone(rec.SyntheticSource):
            local_record = True

            def __post_init__(self) -> None:
                self.cmds: list[dict] = []

            def command(self, cmd: dict) -> None:
                self.cmds.append(cmd)

        src = Phone(rate=25.0)
        src.cmds = []
        r = rec.Recorder(rec.RecSettings("EXP3", self.tmp), lambda s: self.tmp / "felvetelek" / s)
        r.start(src)
        try:
            for _ in range(100):
                if r.latest is not None:
                    break
                time.sleep(0.02)
            r.manual_start("A1", "letra", "t0")
            time.sleep(0.3)
            r.stop_recording()
        finally:
            r.stop_camera()
        self.assertEqual([c["cmd"] for c in src.cmds], ["start", "stop"])
        self.assertEqual(src.cmds[0]["animal"], "A1")
        self.assertTrue(src.cmds[0]["file"].endswith(".mp4"))
        self.assertEqual(list((self.tmp / "felvetelek").rglob("*.mp4")), [])  # the phone uploads the file later
        done = r.history[0]
        self.assertEqual(done.fps_file, 0.0)
        self.assertIn("telefon", done.quality)


if __name__ == "__main__":
    unittest.main()


class TestAppFactory(unittest.TestCase):
    def test_apps_are_independent_and_import_builds_nothing(self) -> None:
        import mousekinetics.app as app_module  # noqa: PLC0415

        self.assertFalse(hasattr(app_module, "app"))  # importing the module creates no application
        a, b = app_module.create_app(), app_module.create_app()
        self.assertIsNot(a.state.studio.ctx, b.state.studio.ctx)
        a.state.studio.ctx.state["project"] = object()
        self.assertIsNone(b.state.studio.ctx.state["project"])

    def test_shutdown_hook_reaches_the_updater(self) -> None:
        import mousekinetics.app as app_module  # noqa: PLC0415

        hook = mock.Mock()
        app = app_module.create_app(on_shutdown=hook)
        self.assertIs(app.state.studio.updater._on_shutdown, hook)
