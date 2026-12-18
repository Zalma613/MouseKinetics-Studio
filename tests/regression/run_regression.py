#!/usr/bin/env python3
"""Regression check of the bundled analysis engine on synthetic clips (needs torch + ultralytics; CPU is enough).

Runs the hot plate analysis on every clip in ``expected.json`` twice, through the same deterministic runner the studio
uses, and fails when

- a time (start, end, animal time) is off by more than the tolerance, or the event count differs,
- the two runs give different result files (the analysis must be repeatable bit for bit on the CPU).

``python tests/regression/run_regression.py [--keep <folder>]``
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ENGINE = ROOT / "mousekinetics" / "engine"
RUNNER = ROOT / "mousekinetics" / "modules" / "analysis" / "run_deterministic.py"
sys.path[:0] = [str(HERE), str(ROOT)]
import make_clips  # noqa: E402


def analyse(videos: Path, out: Path) -> None:
    from mousekinetics.modules.analysis import provenance  # noqa: PLC0415

    env = {**__import__("os").environ, **provenance.env()}
    cmd = [sys.executable, str(RUNNER), str(ENGINE / "scripts" / "analyze_hotpad_batch.py"), "--videos", str(videos),
           "--out", str(out), "--no-audit-video"]
    r = subprocess.run(cmd, cwd=ENGINE, capture_output=True, text=True, env=env)
    if r.returncode:
        raise SystemExit(f"the analysis failed ({r.returncode}):\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")


def rows(out: Path) -> dict[str, dict[str, str]]:
    with (out / "Hotpad_Osszesito.csv").open(encoding="utf-8-sig", newline="") as fh:
        return {r["Video_Fajl"]: r for r in csv.DictReader(fh, delimiter=";")}


def digests(out: Path) -> dict[str, str]:
    return {str(f.relative_to(out)): hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(out.rglob("*"))
            if f.is_file() and f.suffix.lower() in (".csv", ".json")}


def check(expected: dict, got: dict[str, dict[str, str]]) -> list[str]:
    tol = float(expected["tolerance_s"])
    bad = []
    for name, exp in expected["clips"].items():
        r = got.get(f"{name}.mp4")
        if r is None:
            bad.append(f"{name}: no result row")
            continue
        for key, col in (("t_end", "Veg_t_end_mp"), ("t0", "Kezdes_t0_mp")):
            val = float(r[col].replace(",", "."))
            if abs(val - exp[key]) > tol:
                bad.append(f"{name}: {key} {val:.2f} s, expected {exp[key]:.2f} ± {tol} s")
        n = int(r["Osszes_Esemeny_Db"])
        if n != exp["events"]:
            bad.append(f"{name}: {n} events, expected {exp['events']}")
    return bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", default="", help="keep clips and results in this folder")
    a = ap.parse_args()
    expected = json.loads((HERE / "expected.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(a.keep or tmp)
        clips = base / "clips"
        make_clips.main(clips)
        keep = {f"{n}.mp4" for n in expected["clips"]}
        for f in clips.iterdir():
            if f.name not in keep:
                f.unlink()
        out1, out2 = base / "run1", base / "run2"
        analyse(clips, out1)
        analyse(clips, out2)
        bad = check(expected, rows(out1))
        d1, d2 = digests(out1), digests(out2)
        for name in sorted(set(d1) | set(d2)):
            if d1.get(name) != d2.get(name):
                bad.append(f"not repeatable: {name} differs between two runs")
        for line in bad:
            print("FAIL", line)
        print("regression:", "FAILED" if bad else f"ok ({len(expected['clips'])} clips, 2 identical runs)")
        return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
