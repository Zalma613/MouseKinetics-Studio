"""The pre-statistics check lists videos the analysis calibrated or timed with a stand-in value."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from mousekinetics.modules.stats import quality_check

CAL = """\ufeffVideo;Kalibracio_forras;Skala_forras;FPS_forras;Visszaeses
a.mp4;auto;kapu;container;nem
b.mp4;elso_video_fallback;kapu;container;igen
c.mp4;mozgo_kamera;tartalek_40;default_25;igen
"""


class TestFallbackCheck(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_fb_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _sub(self, name: str, kind: str = "letra") -> dict:
        f = self.tmp / "letra" / "t0" / f"Egyed_{name}_eredmenyek"
        f.mkdir(parents=True, exist_ok=True)
        return {"folder": str(f), "animal": name, "test": "letra", "session": "t0", "kind": kind}

    def test_flagged_videos_are_listed_with_the_reason(self) -> None:
        subs = [self._sub("A1")]
        cal = self.tmp / "letra" / "t0" / "_kalibracio"
        cal.mkdir()
        (cal / "kalibracio.csv").write_text(CAL, encoding="utf-8")
        c = quality_check._check_fallbacks(subs)
        self.assertEqual(c["severity"], "warn")
        text = " ".join(c["items"])
        self.assertIn("b.mp4", text)
        self.assertIn("első videóé", text)
        self.assertIn("c.mp4", text)
        self.assertIn("40 px/cm", text)
        self.assertNotIn("a.mp4", text)

    def test_clean_report_is_ok(self) -> None:
        subs = [self._sub("A1")]
        cal = self.tmp / "letra" / "t0" / "_kalibracio"
        cal.mkdir()
        (cal / "kalibracio.csv").write_text(CAL.splitlines()[0] + "\na.mp4;auto;kapu;container;nem\n", encoding="utf-8")
        self.assertEqual(quality_check._check_fallbacks(subs)["severity"], "ok")

    def test_hotpad_with_an_assumed_frame_rate_is_listed(self) -> None:
        s = self._sub("B1", kind="hotpad")
        (Path(s["folder"]) / "egyed_B1_hotpad_osszesito.csv").write_text(
            "\ufeffEgyed_ID;Figyelmeztetes\nB1;A videó képkockasebessége nem olvasható, 30 fps feltételezve (az idők pontatlanok lehetnek)\n",
            encoding="utf-8")
        c = quality_check._check_fallbacks([s])
        self.assertEqual(c["severity"], "warn")
        self.assertIn("B1", c["items"][0])


if __name__ == "__main__":
    unittest.main()
