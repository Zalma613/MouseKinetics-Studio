"""The analysis record says what it ran on, and the pinned environments and deterministic mode hold."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mousekinetics.modules.analysis import engine, jobs, provenance

ROOT = Path(__file__).resolve().parents[1]
LOCKS = sorted((ROOT / "requirements").glob("elemzes-*.txt"))


class TestLockFiles(unittest.TestCase):
    def test_every_platform_has_a_lock(self) -> None:
        names = {f.name for f in LOCKS}
        self.assertTrue({"elemzes-macos-arm64.txt", "elemzes-windows.txt", "elemzes-linux-cpu.txt"} <= names, names)

    def test_locks_pin_exact_versions(self) -> None:
        for f in LOCKS:
            lines = [ln for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
            self.assertTrue(lines, f.name)
            for ln in lines:
                self.assertIn("==", ln, f"{f.name}: {ln}")

    def test_same_torch_on_every_platform(self) -> None:
        found = set()
        for f in LOCKS:
            for ln in f.read_text(encoding="utf-8").splitlines():
                if ln.startswith(("torch==", "torchvision==", "ultralytics==")):
                    found.add((f.name, ln))
        for pkg in ("torch==", "torchvision==", "ultralytics=="):
            versions = {ln for _, ln in found if ln.startswith(pkg)}
            self.assertEqual(len(versions), 1, versions)

    def test_locks_are_current(self) -> None:
        r = subprocess.run([sys.executable, str(ROOT / "tools" / "lock_requirements.py"), "--check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_cpu_lock_has_no_cuda_wheels(self) -> None:
        text = (ROOT / "requirements" / "elemzes-linux-cpu.txt").read_text(encoding="utf-8")
        self.assertNotIn("nvidia-", text)
        self.assertNotIn("\ntriton", text)


class TestRuntimeRecord(unittest.TestCase):
    def test_model_hashes_match_the_files(self) -> None:
        hashes = provenance.model_hashes(engine.BUNDLED_DIR)
        self.assertIn("mouse_pose_ai.pt", hashes)
        f = engine.BUNDLED_DIR / "assets" / "ladder_model.json"
        self.assertEqual(hashes["ladder_model.json"], hashlib.sha256(f.read_bytes()).hexdigest())

    def test_wrap_puts_the_runner_between_python_and_script(self) -> None:
        self.assertEqual(provenance.wrap(["py", "a.py", "--x"])[:3], ["py", str(provenance.RUNNER), "a.py"])

    def test_probe_reports_versions_and_device(self) -> None:
        info = provenance.runtime_probe(sys.executable)
        for key in ("python", "platform", "torch", "ultralytics", "opencv", "device"):
            self.assertIn(key, info)

    def test_job_record_has_the_runtime(self) -> None:
        eng = engine.Engine(engine.BUNDLED_DIR, sys.executable, "v", True)
        with tempfile.TemporaryDirectory() as tmp:
            job = jobs.Job(id=1, kind="letra", test="letra", session="s", videos=[], out_dir=Path(tmp))
            rec = jobs.JobRunner._record(job, eng)
        rt = rec["runtime"]
        self.assertIn("models", rt)
        self.assertTrue(rt["models"])
        self.assertIn("deterministic", rt)
        json.dumps(rec)  # it is written as JSON


class TestDeterministicRunner(unittest.TestCase):
    SCRIPT = ("import random, sys\n"
              "out = [random.random()]\n"
              "try:\n    import numpy as np; out.append(float(np.random.rand()))\nexcept ImportError: pass\n"
              "print('R', out, sys.argv[1:])\n")

    def _run(self, tmp: Path) -> str:
        s = tmp / "s.py"
        s.write_text(self.SCRIPT, encoding="utf-8")
        r = subprocess.run([sys.executable, str(provenance.RUNNER), str(s), "--a", "1"], capture_output=True, text=True,
                           cwd=tmp, env={**__import__("os").environ, **provenance.env()})
        self.assertEqual(r.returncode, 0, r.stderr)
        return [ln for ln in r.stdout.splitlines() if ln.startswith("R ")][0]

    def test_same_script_twice_gives_the_same_random_numbers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            a, b = self._run(Path(tmp)), self._run(Path(tmp))
        self.assertEqual(a, b)
        self.assertIn("['--a', '1']", a)  # arguments reach the script


if __name__ == "__main__":
    unittest.main()
