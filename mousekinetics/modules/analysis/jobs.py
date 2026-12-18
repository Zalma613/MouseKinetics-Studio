"""Analysis jobs: one test + session per job, run one after the other (the GPU is shared).

Each job links its recordings into ``<results>/<test>/<session>/_bemenet`` under the animal's ID, starts the
engine's batch script there and keeps its output as the job's log.
"""

from __future__ import annotations

import collections
import datetime as dt
import json
import os
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from ...core import hardware
from . import frame_timing, provenance, rerun_diff, resume
from .engine import Engine
from .inventory import STAGING_DIR, staged_stem, write_sources

CALIBRATED_SCRIPT = Path(__file__).resolve().with_name("ladder_calibrated.py")
HOTPAD_LATENCY_MODE = "first_nociceptive"  # hot plate latency = the animal's first paw lick / jump, not the removal
HOTPAD_BEEP_SCRIPT = Path(__file__).resolve().with_name("hotpad_beep.py")
KIND_LABELS = {
    "letra": "Létra, álló kamera",
    "letra-mozgo": "Létra, mozgó kamera",
    "hotpad": "Hotpad, videó (vizuális)",
    "hotpad-hang": "Hotpad, csippanás (hang)",
}


@dataclass
class Job:
    id: int
    kind: str
    test: str
    session: str
    videos: list[dict[str, Any]]
    out_dir: Path
    options: dict[str, Any] = field(default_factory=dict)
    state: str = "sorban"  # sorban / fut / kész / hiba / leállítva
    started: float = 0.0
    ended: float = 0.0
    returncode: Optional[int] = None
    message: str = ""
    stamp: str = ""
    record: dict[str, Any] = field(default_factory=dict)
    timing: dict[str, Any] = field(default_factory=dict)  # staged name -> frame-timing check (VFR)
    log: collections.deque = field(default_factory=lambda: collections.deque(maxlen=400))
    before: dict = field(default_factory=dict, repr=False)  # events of the earlier results, see rerun_diff
    engine: Optional[Engine] = field(default=None, repr=False)  # the engine chosen when the job was queued

    def progress(self) -> dict[str, Any]:
        """Videos finished so far and an estimate of the time left, from the result folders created since the start.

        The engine opens one ``Egyed_<ID>…`` folder per video when it starts it, so while a job runs the last folder
        is still being written: ``done`` is the number of folders minus one. The estimate needs one finished video.
        """
        total = len(self.videos)
        if self.state == "kész":
            return {"done": total, "total": total, "eta_s": 0}
        if self.state != "fut" or not self.started:
            return {"done": 0, "total": total, "eta_s": None}
        try:
            started = sum(1 for f in self.out_dir.iterdir()
                          if f.is_dir() and f.name.startswith("Egyed_") and f.stat().st_mtime >= self.started - 1)
        except OSError:
            started = 0
        done = max(0, min(total, started - 1))
        eta = None
        if done >= 1:
            eta = round((time.time() - self.started) / done * (total - done))
        return {"done": done, "total": total, "eta_s": eta}

    def to_json(self) -> dict[str, Any]:
        now = self.ended or (time.time() if self.started else 0.0)
        return {"progress": self.progress(), "id": self.id, "kind": self.kind, "kind_label": KIND_LABELS.get(self.kind, self.kind), "test": self.test,
                "session": self.session, "videos": len(self.videos), "out_dir": str(self.out_dir), "state": self.state,
                "elapsed_s": round(now - self.started) if self.started else 0, "message": self.message,
                "returncode": self.returncode, "log": list(self.log)[-80:]}


def link_or_copy(src: Path, dst: Path) -> str:
    for how, fn in (("link", os.link), ("symlink", os.symlink)):
        try:
            fn(src, dst)
            return how
        except OSError:
            continue
    shutil.copy2(src, dst)
    return "copy"


def stage(job: Job) -> tuple[Path, list[str]]:
    """Links the job's recordings under the animals' IDs; a variable-frame-rate one is replaced by a constant-rate copy.

    The copy (``frame_timing.cfr_copy``) is kept in ``_bemenet/.cfr`` and reused while the original is unchanged.
    ``options["cfr"] = False`` turns the check off.
    """
    folder = job.out_dir / STAGING_DIR
    if folder.exists():
        for f in folder.iterdir():  # only our own links / copies live here
            if f.is_file() or f.is_symlink():
                f.unlink()
    folder.mkdir(parents=True, exist_ok=True)
    check = bool(job.options.get("cfr", True)) and frame_timing.ffmpeg_exe() is not None
    names = []
    job.timing = {}
    for v in job.videos:
        src = Path(v["path"])
        stem = staged_stem(v["animal"], int(v.get("trial", 1)))
        name = stem + src.suffix.lower()
        if any(Path(n).stem == stem for n in names):
            raise ValueError(f"Két videó ugyanarra az állatra és próbára: {name}")
        use = src
        if check:
            info = frame_timing.probe(src)
            if info.get("vfr"):
                try:
                    use = frame_timing.cfr_copy(src, folder / frame_timing.CFR_DIR, stem, info, log=job.log.append)
                    name = stem + use.suffix.lower()
                    info["cfr_copy"] = True
                except (OSError, RuntimeError) as exc:
                    info["cfr_copy"] = False
                    job.log.append(f"⚠️ {src.name}: változó képkockasebességű, de a másolat nem készült el ({exc}); "
                                   "az eredeti megy, az időpontok pontatlanok lehetnek")
            job.timing[name] = {"file": src.name, **info}
        link_or_copy(use, folder / name)
        names.append(name)
    return folder, names


def _accepts_latency_mode(script: Path) -> bool:
    try:
        return "--latency-mode" in Path(script).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def command(engine: Engine, job: Job, folder: Path, names: list[str]) -> list[str]:
    o = job.options
    if job.kind in ("letra", "letra-mozgo"):
        cmd = [engine.python, str(engine.script("batch_analyze.py")), "--videos", str(folder), "--out", str(job.out_dir),
               "--runs", str(int(o.get("runs", 3))), "--gate-cm", str(float(o.get("gate_cm", 60.0))),
               "--workers", str(int(o.get("workers") or hardware.auto_workers())), "--only", *names]
        if job.kind == "letra-mozgo":
            cmd.append("--moving-camera")
        return cmd
    if job.kind == "hotpad":
        script = engine.script("analyze_hotpad_batch.py")
        cmd = [engine.python, str(script), "--videos", str(folder), "--out", str(job.out_dir),
               "--cutoff", str(float(o.get("cutoff_s", 30.0))), "--score-cap", str(float(o.get("score_cap_s", 20.0)))]
        if _accepts_latency_mode(script):  # an older MouseAnalyzer chosen by the user has no such option
            cmd += ["--latency-mode", str(o.get("latency_mode") or HOTPAD_LATENCY_MODE)]
        return cmd + ["--only", *names] + ([] if o.get("report_video", True) else ["--no-audit-video"])
    if job.kind == "hotpad-hang":
        return [
            engine.python, str(HOTPAD_BEEP_SCRIPT),
            "--videos", str(folder), "--out", str(job.out_dir),
            "--cutoff", str(float(o.get("cutoff_s", 30.0))),
            "--score-cap", str(float(o.get("score_cap_s", 20.0))),
            "--freq-min", str(float(o.get("beep_freq_min", 800.0))),
            "--freq-max", str(float(o.get("beep_freq_max", 6000.0))),
            "--min-snr", str(float(o.get("beep_min_snr", 12.0))),
            "--only", *names,
        ]
    raise ValueError(f"Ismeretlen elemzés: {job.kind}")


class JobRunner:
    def __init__(self) -> None:
        self.on_done: Optional[Callable[[], None]] = None
        # (job, staging folder, staged names) -> {staged name: calibration}; set by the app
        self.calibrate: Optional[Callable[[Job, Path, list[str]], dict[str, Any]]] = None
        self.lock = threading.Lock()
        self.jobs: list[Job] = []
        self._next = 1
        self._procs: dict[int, subprocess.Popen] = {}  # running job id -> its engine process
        self._cancel: set[int] = set()
        self._threads: dict[int, threading.Thread] = {}  # running job id -> its worker
        self.max_parallel = 1  # engine jobs at once; the sound-only (beep) analysis always has a lane of its own
        self.engine: Optional[Engine] = None

    def submit(self, engine: Engine, kind: str, test: str, session: str, videos: list[dict[str, Any]], out_dir: Path,
               options: dict[str, Any]) -> Job:
        with self.lock:
            job = Job(self._next, kind, test, session, videos, out_dir, options, engine=engine)
            self._next += 1
            self.jobs.append(job)
            self.engine = engine
            self._start_ready()
        return job

    def set_parallel(self, n: int) -> None:
        with self.lock:
            self.max_parallel = max(1, min(4, int(n)))
            self._start_ready()

    def _start_ready(self) -> None:
        """Start the queued jobs that may run now. Called with the lock held.

        A job waits while another one writes into the same result folder, the engine jobs are limited to
        ``max_parallel`` (they share the GPU), and the beep analysis (sound only, light on the CPU) may run next to them."""
        while True:
            running = [j for j in self.jobs if j.state == "fut" or j.id in self._threads]
            engine_n = sum(1 for j in running if j.kind != "hotpad-hang")
            beep_n = len(running) - engine_n
            busy_dirs = {j.out_dir for j in running}
            job = next((j for j in self.jobs if j.state == "sorban" and j.id not in self._threads and j.out_dir not in busy_dirs
                        and ((beep_n < 1) if j.kind == "hotpad-hang" else (engine_n < self.max_parallel))), None)
            if job is None:
                return
            job.state, job.started = "fut", time.time()
            t = threading.Thread(target=self._worker, args=(job,), daemon=True)
            self._threads[job.id] = t
            t.start()

    def active_dirs(self) -> set[Path]:
        with self.lock:
            return {j.out_dir for j in self.jobs if j.state in ("sorban", "fut")}

    def cancel(self, job_id: Optional[int] = None) -> None:
        with self.lock:
            for j in self.jobs:
                if (job_id is None or j.id == job_id) and j.state in ("sorban", "fut"):
                    self._cancel.add(j.id)
                    if j.state == "sorban":
                        j.state, j.message = "leállítva", "Elindítás előtt leállítva."
            procs = [self._procs[j.id] for j in self.jobs if j.state == "fut" and j.id in self._cancel and j.id in self._procs]
        for proc in procs:
            self._kill(proc)

    @staticmethod
    def _kill(proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
            return
        try:
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGTERM)
            else:
                proc.terminate()
        except (ProcessLookupError, PermissionError):
            pass

    def busy(self) -> bool:
        with self.lock:
            return any(j.state in ("sorban", "fut") for j in self.jobs)

    def status(self) -> dict[str, Any]:
        with self.lock:
            busy = any(j.state in ("sorban", "fut") for j in self.jobs)
            parallel = self.max_parallel
            latest = list(reversed(self.jobs[-30:]))
        # the result folders are listed here, outside the lock, so a slow disk never holds up submit / cancel
        return {"busy": busy, "parallel": parallel, "jobs": [j.to_json() for j in latest]}

    def wait(self, timeout: float = 60.0) -> bool:
        deadline = time.time() + timeout
        while self.busy() and time.time() < deadline:
            with self.lock:
                threads = list(self._threads.values())
            if not threads:
                time.sleep(0.05)
                continue
            for t in threads:
                t.join(max(0.0, min(0.2, deadline - time.time())))
        return not self.busy()

    # ------------------------------------------------------------------ worker
    def _worker(self, job: Job) -> None:
        try:
            self._run(job)
        except Exception as exc:  # noqa: BLE001 - one broken job must not leave the queue "busy" for ever
            with self.lock:
                self._procs.pop(job.id, None)
                finished = job.state not in ("sorban", "fut")
            if not finished:
                self._end(job, "hiba", f"Váratlan hiba: {exc}")
        finally:
            with self.lock:
                self._threads.pop(job.id, None)
                self._start_ready()  # the next waiting job may start now

    def _cancelled(self, job: Job) -> bool:
        with self.lock:
            return job.id in self._cancel

    def _passes(self, engine: Engine, job: Job, folder: Path, names: list[str]) -> list[tuple[list[str], str]]:
        """The engine runs for this job: calibrated ladder videos first (own script), the rest as usual."""
        if job.kind != "letra" or self.calibrate is None:
            return [(command(engine, job, folder, names), "")]
        try:
            cals = self.calibrate(job, folder, names)
        except (OSError, ValueError) as exc:
            cals = {}
            job.log.append(f"⚠️ A kalibrációk nem olvashatók, automatikus kapukkal megy: {exc}")
        job.record["calibration"] = {n: {k: c.get(k) for k in ("source", "rms_mm", "px_per_mm")} for n, c in cals.items()
                                     if not n.startswith("_")}
        # where each video's scale comes from: its calibration, or the gates the engine estimates itself
        job.record["skala_forras"] = {n: ("calibration" if n in cals else "estimate") for n in names}
        done = [n for n in names if n in cals]
        rest = [n for n in names if n not in cals]
        passes: list[tuple[list[str], str]] = []
        if done:
            cfile = folder / f"_kalibraciok_{job.stamp}.json"
            cfile.write_text(json.dumps(cals, ensure_ascii=False), encoding="utf-8")
            passes.append(([engine.python, str(CALIBRATED_SCRIPT), "--engine", str(engine.folder), "--videos", str(folder),
                            "--out", str(job.out_dir), "--calib", str(cfile), "--runs", str(int(job.options.get("runs", 3))),
                            "--only", *done], f"{len(done)} kalibrált videó"))
        if rest:
            passes.append((command(engine, job, folder, rest), f"{len(rest)} videó kalibráció nélkül (becsült kapukkal)"))
        return passes

    def _run(self, job: Job) -> None:
        engine = job.engine or self.engine
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        job.stamp = stamp
        try:
            with self.lock:
                job.message = "Képkocka-időzítés ellenőrzése…"
            folder, names = stage(job)
        except (OSError, ValueError) as exc:
            self._end(job, "hiba", f"Nem indult el: {exc}")
            return
        job.record = self._record(job, engine)
        try:
            before = rerun_diff.snapshot(job.out_dir)  # earlier results of this session, for the comparison at the end
        except Exception:  # noqa: BLE001 - the comparison is a courtesy, never a reason not to analyse
            before = {}
        job.before = before
        vfr = {n: t for n, t in job.timing.items() if t.get("vfr")}
        if vfr:
            job.record["frame_timing"] = vfr
        with self.lock:
            job.message = "Kalibrációk keresése…" if job.kind == "letra" and self.calibrate else job.message
        try:
            passes = self._passes(engine, job, folder, names)
        except (OSError, ValueError) as exc:
            self._end(job, "hiba", f"Nem indult el: {exc}")
            return
        self._audit(job, "elemzes_indul", job.record)
        job.out_dir.mkdir(parents=True, exist_ok=True)
        try:
            resume.write_marker(job.out_dir, job.kind, job.test, job.session, job.options, job.videos)
        except OSError:
            pass  # only the "resume" help is lost
        log_path = job.out_dir / f"_futas_{stamp}.log"
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        det = bool((job.record.get("runtime") or {}).get("deterministic"))
        if det:
            env.update(provenance.env())
        rc = 0
        with log_path.open("w", encoding="utf-8") as fh:
            for cmd, label in passes:
                if self._cancelled(job):  # stopped while staging / looking for calibrations, or between passes
                    break
                if det:
                    cmd = provenance.wrap(cmd)  # fixed seeds, deterministic PyTorch (see run_deterministic.py)
                try:
                    proc = subprocess.Popen(cmd, cwd=str(engine.folder), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            text=True, encoding="utf-8", errors="replace", bufsize=1, env=env,
                                            start_new_session=(os.name == "posix"))
                except OSError as exc:
                    self._end(job, "hiba", f"Nem indult el: {exc}")
                    return
                with self.lock:
                    self._procs[job.id] = proc
                    job.message = f"{label or str(len(names)) + ' videó'} elemzése…"
                if self._cancelled(job):  # cancel() came between the check above and the process start
                    self._kill(proc)
                fh.write(" ".join(cmd) + "\n")
                for line in proc.stdout:  # type: ignore[union-attr]
                    line = line.rstrip()
                    fh.write(line + "\n")
                    with self.lock:
                        job.log.append(line)
                proc.stdout.close()  # type: ignore[union-attr]
                rc = proc.wait()
                with self.lock:
                    self._procs.pop(job.id, None)
                    cancelled = job.id in self._cancel
                if rc != 0 or cancelled:
                    break
        with self.lock:
            job.returncode = rc
            cancelled = job.id in self._cancel
        if cancelled:
            self._end(job, "leállítva", "Leállítva. A félkész eredmények a mappában maradtak.")
        elif rc == 0:
            ncal = len(job.record.get("calibration") or {})
            extra = f" ({ncal} kalibrálva, a hibák fokra és mm-re számolva)" if ncal else ""
            changes = self._changes(job)
            if changes:
                extra += f". Az előző futáshoz képest {len(changes)} állatnál változtak az események (lásd a naplót)"
            resume.clear_marker(job.out_dir)
            scoring = ({"cutoff_sec": float(job.options.get("cutoff_s", 30.0)), "score_cap_sec": float(job.options.get("score_cap_s", 20.0))}
                       if job.kind in ("hotpad", "hotpad-hang") else None)
            write_sources(job.out_dir, job.videos, scoring, since=job.started)
            self._end(job, "kész", f"Kész: {len(names)} videó{extra}. Eredmények: {job.out_dir.name}")
        else:
            self._end(job, "hiba", f"Az elemző hibával állt le (kód {rc}). A részletek a naplóban: {log_path.name}")

    @staticmethod
    def _changes(job: Job) -> list[dict[str, Any]]:
        if not job.before:
            return []
        try:
            diff = rerun_diff.compare(job.before, rerun_diff.snapshot(job.out_dir))
        except Exception:  # noqa: BLE001 - the comparison is a courtesy, never a reason to fail the job
            return []
        if diff:
            job.log.append("Eltérések az előző futáshoz képest:")
            job.log.extend("  " + line for line in rerun_diff.summary_lines(diff))
            job.record["changes_vs_previous"] = diff
        return diff

    def _end(self, job: Job, state: str, message: str) -> None:
        with self.lock:
            job.state, job.message, job.ended = state, message, time.time()
        if self.on_done is not None:
            self.on_done()  # e.g. back the results up at once
        if job.record:
            rec = {**job.record, "state": state, "message": message, "returncode": job.returncode,
                   "seconds": round(job.ended - job.started, 1)}
            try:  # machine-readable record next to the results
                (job.out_dir / f"_jegyzokonyv_{job.stamp}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError:
                pass
            self._audit(job, "elemzes_kesz", rec)

    @staticmethod
    def _record(job: Job, engine: Engine) -> dict[str, Any]:
        from ...core import audit  # noqa: PLC0415

        vids = []
        for v in job.videos:
            try:
                fp = audit.fingerprint(Path(v["path"]))
            except OSError:
                fp = ""
            vids.append({"file": Path(v["path"]).name, "animal": v["animal"], "trial": v.get("trial", 1), "fingerprint": fp})
        options = dict(job.options)
        if job.kind == "hotpad":
            if _accepts_latency_mode(engine.script("analyze_hotpad_batch.py")):
                options["latency_mode"] = str(options.get("latency_mode") or HOTPAD_LATENCY_MODE)  # endpoint of the latency
        return {"job": job.id, "kind": job.kind, "kind_label": KIND_LABELS.get(job.kind, job.kind), "test": job.test,
                "session": job.session, "videos": len(job.videos), "files": vids, "options": options,
                "engine": {"bundled": engine.bundled, "version": engine.version}, "environment": audit.environment(),
                "runtime": provenance.record(engine.folder, engine.python)}

    @staticmethod
    def _audit(job: Job, action: str, details: dict[str, Any]) -> None:
        from ...core import audit  # noqa: PLC0415

        try:
            audit.log(job.out_dir.parents[2], action, details)  # <project>/eredmenyek/<test>/<session>
        except (OSError, IndexError):
            pass
