"""Phone camera helpers: the check of an uploaded video, the phone's own picture check, the PWA files."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("MKS_BACKUP_OFF", "1")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from mousekinetics.modules.analysis import frame_timing  # noqa: E402
from mousekinetics.modules.record import preflight  # noqa: E402
from mousekinetics.modules.record.recorder import PhoneSource  # noqa: E402


def _video(path: Path, bright: int = 128, frames: int = 40, fps: float = 30.0) -> None:
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (320, 240))
    rng = np.random.default_rng(1)
    for _ in range(frames):
        f = np.clip(rng.normal(bright, 40, (240, 320, 3)), 0, 255).astype(np.uint8)  # noisy = sharp
        w.write(f)
    w.release()


class TestPreflight(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_pf_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_silent_video_is_flagged_for_hotpad_only(self) -> None:
        v = self.tmp / "a.mp4"
        _video(v)
        self.assertFalse(preflight.check(v, want_audio=False)["problems"])
        res = preflight.check(v, want_audio=True)
        self.assertFalse(res["audio"])
        self.assertTrue(any("hang" in p for p in res["problems"]))

    @unittest.skipUnless(frame_timing.ffmpeg_exe(), "needs FFmpeg")
    def test_video_with_sound_passes_the_audio_check(self) -> None:
        v, w = self.tmp / "a.mp4", self.tmp / "b.mp4"
        _video(v)
        exe = frame_timing.ffmpeg_exe()
        subprocess.run([exe, "-v", "error", "-y", "-i", str(v), "-f", "lavfi", "-i", "sine=frequency=2000:duration=1", "-c:v", "copy",
                        "-c:a", "aac", "-shortest", str(w)], check=True)
        res = preflight.check(w, want_audio=True)
        self.assertTrue(res["audio"])
        self.assertFalse(any("hang" in p for p in res["problems"]))

    def test_dark_and_unreadable_videos(self) -> None:
        v = self.tmp / "dark.mp4"
        _video(v, bright=10)
        self.assertIn("Túl sötét film", preflight.check(v)["problems"])
        bad = self.tmp / "bad.mp4"
        bad.write_bytes(b"not a video")
        self.assertTrue(preflight.check(bad)["problems"])


class TestPhoneView(unittest.TestCase):
    def _jpeg(self, value: int, noisy: bool = True) -> bytes:
        rng = np.random.default_rng(2)
        f = np.clip(rng.normal(value, 40 if noisy else 0, (240, 320, 3)), 0, 255).astype(np.uint8)
        return cv2.imencode(".jpg", f)[1].tobytes()

    def test_picture_check_and_reference(self) -> None:
        ph = PhoneSource()
        self.assertEqual(ph.check_view(), {})
        ph.push(self._jpeg(128))
        self.assertEqual(ph.check_view()["state"], "ok")
        ph.push(self._jpeg(10))
        keys = {c["key"]: c["state"] for c in ph.check_view()["checks"]}
        self.assertEqual(keys["light"], "bad")
        self.assertTrue(ph.save_reference())
        ph.push(self._jpeg(128, noisy=False))
        keys = {c["key"]: c["state"] for c in ph.check_view()["checks"]}
        self.assertEqual(keys["focus"], "bad")  # a flat picture is unsharp
        self.assertIn("setup", keys)


class TestPwaFiles(unittest.TestCase):
    def test_phone_manifest_and_page(self) -> None:
        static = ROOT / "mousekinetics" / "static"
        man = json.loads((static / "telefon.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual(man["start_url"], "/telefon")
        self.assertTrue(man["icons"])
        self.assertIn('rel="manifest" href="/telefon.webmanifest"', (static / "telefon.html").read_text(encoding="utf-8"))


class TestPhoneOverview(unittest.TestCase):
    def test_overview_lists_state_recordings_and_journal(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        tmp = Path(tempfile.mkdtemp(prefix="mks_ov_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        app_mod._STATE["project"] = None
        c = TestClient(app_mod.app)
        self.assertEqual(c.get("/api/phone/overview").status_code, 409)  # no project open
        c.post("/api/project/create", json={"folder": str(tmp / "p"), "name": "P", "code": "EXP9", "tests": ["hotpad"],
                                            "sessions": [{"name": "t0"}]})
        c.put("/api/project/animals", json={"csv_text": "Egyed_ID;Csoport\nA1;K\n"})
        c.put("/api/journal/quantities", json={"quantities": [{"name": "Tömeg", "unit": "g"}]})
        key = c.get("/api/journal").json()["quantities"][0]["key"]
        c.put("/api/journal/day", json={"date": "2026-01-02", "values": {"A1": {key: "20,5"}}, "recorder": "ab"})
        rec_dir = tmp / "p" / "felvetelek" / "t0"
        rec_dir.mkdir(parents=True)
        (rec_dir / "EXP9_hotpad_t0_A1_p1.mp4").write_bytes(b"x")
        r = c.get("/api/phone/overview")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["project"]["code"], "EXP9")
        self.assertEqual(body["recorder"]["state"], "off")
        self.assertEqual(body["journal"][0]["animal"], "A1")
        self.assertEqual(body["journal"][0]["value"], "20.5")
        self.assertEqual([x["name"] for x in body["recordings"]], ["EXP9_hotpad_t0_A1_p1.mp4"])


class TestPhoneUploadProgress(unittest.TestCase):
    def test_status_lists_running_upload_with_what_the_phone_still_holds(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        tmp = Path(tempfile.mkdtemp(prefix="mks_up_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        app_mod._STATE["project"] = None
        c = TestClient(app_mod.app)
        c.post("/api/project/create", json={"folder": str(tmp / "p"), "name": "P", "code": "EXP8", "tests": ["hotpad"],
                                            "sessions": [{"name": "t0"}]})
        q = {"id": "abcdef123456", "filename": "EXP8_hotpad_t0_A1_p1.mp4", "test": "hotpad", "session": "t0", "animal": "A1"}
        r = c.post("/api/record/phone-chunk", params={**q, "n": 0, "pending": 3145728}, content=b"x" * 1048576)
        self.assertEqual(r.status_code, 200, r.text)
        up = c.get("/api/record/phone-status").json()["uploads"]
        self.assertEqual(len(up), 1)
        self.assertEqual((up[0]["mb"], up[0]["pending_mb"], up[0]["pieces"]), (1.0, 3.0, 1))
        r = c.post("/api/record/phone-chunk", params={**q, "n": 1, "last": 1}, content=b"")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(c.get("/api/record/phone-status").json()["uploads"], [])


if __name__ == "__main__":
    unittest.main()
