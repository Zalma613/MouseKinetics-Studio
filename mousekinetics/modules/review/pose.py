"""Frame-by-frame body position for the review page, and its hand corrections.

``testhelyzet.csv`` (in the animal's result folder) holds what the pose engine found in every frame; corrections made
on the review page go into ``testhelyzet_javitas.json`` ({frame: {point: [x, y]}}) and are applied when it is read,
so the model's own output is never overwritten. Supports all three engine modes:
- static-camera ladder (9 points, ``MouseTracker`` + Stage-2 RoI Zoom)
- moving-camera ladder (9 points, ``moving_camera_engine`` + Stage-2 RoI Zoom + ``testhelyzet_mm.json``)
- hotpad top-view (8 points, ``hotpad_engine`` + ``hotpad_pose_ai.pt``)

With a marker calibration (``*_kalibracio.json``) or moving-camera registration (``testhelyzet_mm.json``) the page
can also show the movement on the ladder in millimetres, paw-depth curve, and suspect foot faults.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Optional

from ...core import settings as user_settings
from . import kinematics
from .review import _one, load_events, subject_kind

POSE_FILE = "testhelyzet.csv"
FIX_FILE = "testhelyzet_javitas.json"
MM_FILE = "testhelyzet_mm.json"
CONTOUR_FILE = "testhelyzet_kontur.json"
MODELS_SUBDIR = "models"
SCRIPT = Path(__file__).resolve().with_name("pose_track.py")

POINTS = ["orr", "fej", "vall", "mellso_mancs", "gerinc", "csipo", "hatso_mancs", "farokto", "farokvég"]
POINT_LABELS = ["Orr", "Fej", "Váll", "Mellső mancs", "Gerinc közepe", "Csípő", "Hátsó mancs", "Faroktő", "Farok vége"]
BONES = [(0, 1), (1, 2), (2, 4), (4, 5), (5, 7), (7, 8), (2, 3), (5, 6)]

HOTPAD_POINTS = ["orr", "bal_ful", "jobb_ful", "nyak", "hat_kozep", "bal_csipo", "jobb_csipo", "farokto"]
HOTPAD_POINT_LABELS = ["Orr", "Bal fül", "Jobb fül", "Nyak", "Hát közepe", "Bal csípő", "Jobb csípő", "Faroktő"]
HOTPAD_BONES = [(0, 1), (0, 2), (1, 3), (2, 3), (0, 3), (3, 4), (4, 5), (4, 6), (4, 7), (5, 7), (6, 7)]


def schema_for(mode: str) -> tuple[list[str], list[str], list[tuple[int, int]]]:
    if mode == "hotpad":
        return HOTPAD_POINTS, HOTPAD_POINT_LABELS, HOTPAD_BONES
    return POINTS, POINT_LABELS, BONES


def project_root_of(folder: Path) -> Optional[Path]:
    for par in (folder, *folder.parents):
        if (par / "mousekinetics_project.json").is_file():
            return par
    return None


def model_path(engine_folder: Path, mode: str = "static") -> Optional[Path]:
    fname = "hotpad_pose_ai.pt" if mode == "hotpad" else "mouse_pose_ai.pt"
    for c in (engine_folder / "assets" / fname, engine_folder / fname):
        if c.is_file():
            return c
    return None


def models_dir() -> Path:
    """User folder for custom YOLO-pose weights (``~/.mousekinetics/models``)."""
    return user_settings.settings_file().parent / MODELS_SUBDIR


def custom_model_setting(kind: str) -> Optional[Path]:
    key = "pose_model_hotpad" if kind == "hotpad" else "pose_model_ladder"
    raw = str(user_settings.load().get(key) or "").strip()
    if not raw:
        return None
    p = Path(raw).expanduser()
    return p if p.is_file() else None


def save_custom_model(kind: str, path: str) -> Optional[Path]:
    if kind not in ("ladder", "hotpad"):
        raise ValueError("Ismeretlen póz-modell típus (ladder / hotpad)")
    key = "pose_model_hotpad" if kind == "hotpad" else "pose_model_ladder"
    raw = str(path or "").strip()
    if not raw:
        user_settings.save({key: ""})
        return None
    p = Path(raw).expanduser().resolve()
    if not p.is_file():
        raise ValueError(f"A modellfájl nem található: {raw}")
    if p.suffix.lower() != ".pt":
        raise ValueError("Csak Ultralytics YOLO-pose (.pt) modell választható ki közvetlenül.")
    user_settings.save({key: str(p)})
    return p


def resolve_model(engine_folder: Path, mode: str, folder: Optional[Path] = None) -> tuple[Optional[Path], bool]:
    """Prefers user-selected model, then project-local ``tanitas/<kind>/best.pt``, else bundled engine weights."""
    kind = "hotpad" if mode == "hotpad" else "ladder"
    custom_global = custom_model_setting(kind)
    if custom_global is not None:
        return custom_global, True
    if folder is not None:
        proj = project_root_of(folder)
        if proj is not None:
            custom = proj / "tanitas" / kind / "best.pt"
            if custom.is_file():
                return custom, True
    return model_path(engine_folder, mode), False


def resolve_model_info(engine_folder: Optional[Path], mode: str, folder: Optional[Path] = None) -> dict[str, Any]:
    kind = "hotpad" if mode == "hotpad" else "ladder"
    custom_global = custom_model_setting(kind)
    if custom_global is not None:
        p, src = custom_global, "selected"
    elif folder is not None and (proj := project_root_of(folder)) is not None and (proj / "tanitas" / kind / "best.pt").is_file():
        p, src = proj / "tanitas" / kind / "best.pt", "trained"
    elif engine_folder is not None and (builtin := model_path(engine_folder, mode)) is not None:
        p, src = builtin, "builtin"
    else:
        return {"kind": kind, "path": "", "name": "", "source": "missing", "size_mb": 0.0}
    try:
        size_mb = round(p.stat().st_size / 1e6, 1)
    except OSError:
        size_mb = 0.0
    return {"kind": kind, "path": str(p), "name": p.name, "source": src, "size_mb": size_mb}


def discover_pose_models(
    project_folder: Optional[Path] = None,
    engine_folder: Optional[Path] = None,
    extra_roots: Optional[list[Path]] = None,
) -> list[dict[str, Any]]:
    """Bounded scan for ``.pt`` YOLO-pose models and non-YOLO (e.g. SLEAP ``.ckpt``) folders."""
    roots: list[Path] = [models_dir()]
    if project_folder is not None:
        roots.extend([project_folder, project_folder.parent])
    if extra_roots:
        roots.extend(extra_roots)
    else:
        for name in ("Documents", "Dokumentumok", "Downloads", "Desktop"):
            roots.append(Path.home() / name)

    seen_roots: set[Path] = set()
    uniq_roots: list[Path] = []
    for r in roots:
        try:
            rr = r.resolve()
        except OSError:
            continue
        if rr.is_dir() and rr not in seen_roots:
            seen_roots.add(rr)
            uniq_roots.append(rr)

    skip_names = {".git", "node_modules", "venv", ".venv", "__pycache__", "Library", "site-packages", "dist", "build"}
    eng_resolved = engine_folder.resolve() if engine_folder is not None else None
    found: dict[Path, dict[str, Any]] = {}

    for root in uniq_roots:
        visited = 0
        for cur_str, dirnames, filenames in os.walk(root):
            visited += 1
            if visited > 400:
                dirnames[:] = []
                continue
            cur = Path(cur_str)
            try:
                rel_depth = len(cur.relative_to(root).parts)
            except ValueError:
                rel_depth = 99
            if rel_depth >= 3 or (eng_resolved is not None and eng_resolved == cur):
                dirnames[:] = []
            else:
                dirnames[:] = [
                    d for d in dirnames
                    if d not in skip_names and (not d.startswith(".") or d == ".mousekinetics")
                ]

            fn_set = set(filenames)
            # Detect SLEAP-style model directories cleanly so users know why .ckpt cannot run directly
            if "best.ckpt" in fn_set and ("training_config.yaml" in fn_set or any(f.endswith(".slp") for f in filenames)):
                ckpt = cur / "best.ckpt"
                try:
                    sz = round(ckpt.stat().st_size / 1e6, 1)
                except OSError:
                    sz = 0.0
                found[cur] = {
                    "path": str(cur),
                    "name": cur.name,
                    "folder": str(cur.parent),
                    "format": "sleap",
                    "compatible": False,
                    "suggested_kind": "ladder",
                    "size_mb": sz,
                    "note": "SLEAP modell (.ckpt) — a program közvetlenül YOLO-pose (.pt) modelleket futtat",
                }
            for fname in filenames:
                if not fname.lower().endswith(".pt"):
                    continue
                fp = (cur / fname).resolve()
                try:
                    sz_bytes = fp.stat().st_size
                except OSError:
                    continue
                in_model_dir = cur.name.lower() in ("models", "assets", "tanitas", "ladder", "hotpad")
                if sz_bytes < 500_000 and not in_model_dir:
                    continue
                low = fname.lower()
                sugg = "hotpad" if "hotpad" in low else "ladder"
                found[fp] = {
                    "path": str(fp),
                    "name": fname,
                    "folder": str(cur),
                    "format": "yolo_pt",
                    "compatible": True,
                    "suggested_kind": sugg,
                    "size_mb": round(sz_bytes / 1e6, 1),
                    "note": "Ultralytics YOLO-pose (.pt) — közvetlenül használható",
                }

    def _rank(item: dict[str, Any]) -> tuple[int, int, str]:
        comp = 0 if item["compatible"] else 1
        name_low = item["name"].lower()
        prio = 0 if any(k in name_low for k in ("mouse", "pose", "hotpad", "best")) else 1
        return (comp, prio, name_low)

    return sorted(found.values(), key=_rank)[:25]


def engine_calib(folder: Path) -> dict[str, Any]:
    """The engine's per-video ROI and thresholds from ``_kalibracio/kalibracio.csv``."""
    rep = folder.parent / "_kalibracio" / "kalibracio.csv"
    stem = folder.name[len("Egyed_"):-len("_eredmenyek")] if folder.name.startswith("Egyed_") and folder.name.endswith("_eredmenyek") else folder.name
    try:
        with rep.open(encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh, delimiter=";"):
                if os.path.splitext(r.get("Video", ""))[0] == stem:
                    out: dict[str, Any] = {
                        "roi": ",".join(str(int(float(r[k]))) for k in ("ROI_x", "ROI_y", "ROI_w", "ROI_h")),
                    }
                    for csv_k, dst_k in (("Fenyesseg", "dark_t"), ("Diff", "diff_t"), ("Letra", "ladder_t"), ("Hibavonal_pct", "fault_pct")):
                        if r.get(csv_k):
                            out[dst_k] = int(float(r[csv_k]))
                    return out
    except (OSError, ValueError, KeyError):
        pass
    return {}


def engine_roi(folder: Path) -> str:
    """The ladder region the engine used for this video (from the session's ``_kalibracio/kalibracio.csv``)."""
    return str(engine_calib(folder).get("roi", ""))


def detect_mode(folder: Path, video: Optional[Path] = None) -> str:
    """Auto-detect pose mode: 'hotpad', 'moving', or 'static'."""
    if subject_kind(folder) == "hotpad":
        return "hotpad"
    if _one(folder, "_ladder_registration.json") is not None:
        return "moving"
    if not engine_roi(folder) and video is not None and video.suffix.lower() in (".mts", ".m2ts"):
        return "moving"
    return "static"


def load_fixes(folder: Path) -> dict[str, dict[str, list[float]]]:
    try:
        d = json.loads((folder / FIX_FILE).read_text(encoding="utf-8"))
        return d.get("fixes", {}) if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_fix(folder: Path, frame: int, point: str, xy: Optional[list[float]], who: str = "") -> dict[str, Any]:
    pts, _, _ = schema_for(detect_mode(folder))
    if point not in pts:
        raise ValueError(f"ismeretlen testpont: {point}")
    fixes = load_fixes(folder)
    key = str(int(frame))
    if xy is None:
        fixes.get(key, {}).pop(point, None)
        if key in fixes and not fixes[key]:
            del fixes[key]
    else:
        fixes.setdefault(key, {})[point] = [round(float(xy[0]), 1), round(float(xy[1]), 1)]
    data = {"fixes": fixes, "who": who[:80], "updated": dt.datetime.now().isoformat(timespec="seconds")}
    (folder / FIX_FILE).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return fixes


def read_pose(folder: Path) -> Optional[dict[str, Any]]:
    """Frames as ``[[t, x0, y0, c0, x1, ...], ...]`` (None for a missing point), with the corrections applied."""
    f = folder / POSE_FILE
    if not f.is_file():
        return None
    frames: list[Any] = []
    first = 0
    default_mode = detect_mode(folder)
    meta: dict[str, Any] = {"fps": 30.0, "width": 0, "height": 0, "mode": default_mode, "engine": ""}
    pts: list[str] = list(schema_for(default_mode)[0])
    with f.open(encoding="utf-8") as fh:
        rd = csv.reader(fh, delimiter=";")
        hdr = next(rd, None) or []
        if len(hdr) >= 2 + 3 * len(HOTPAD_POINTS) and len(hdr) < 2 + 3 * len(POINTS):
            pts = list(HOTPAD_POINTS)
            meta["mode"] = "hotpad"
        for row in rd:
            if not row:
                continue
            if row[0] == "#":
                for part in row[1:]:
                    k, _, v = part.partition("=")
                    if k == "fps":
                        meta["fps"] = float(v)
                    elif k == "meret":
                        meta["width"], meta["height"] = (int(x) for x in v.split("x"))
                    elif k == "mod" and v in ("static", "moving", "hotpad"):
                        meta["mode"] = v
                        pts = list(schema_for(v)[0])
                    elif k == "motor":
                        meta["engine"] = v
                    elif k == "pontok" and v:
                        pts = [p.strip() for p in v.split(",") if p.strip()]
                continue
            if not frames:
                first = int(row[0])
            vals: list[Any] = [float(row[1])]
            for k in range(len(pts)):
                base = 2 + 3 * k
                if base + 2 < len(row):
                    x, y, c = row[base: base + 3]
                    vals += [float(x), float(y), float(c)] if x else [None, None, None]
                else:
                    vals += [None, None, None]
            frames.append(vals)
    fixes = load_fixes(folder)
    for key, fpts in fixes.items():
        i = int(key) - first
        if 0 <= i < len(frames):
            for name, (x, y) in fpts.items():
                if name in pts:
                    k = pts.index(name)
                    frames[i][1 + 3 * k: 4 + 3 * k] = [x, y, -1.0]  # -1 = set by hand
    return {**meta, "first_frame": first, "frames": frames, "fixed": len(fixes)}


def calibration(folder: Path) -> Optional[dict[str, Any]]:
    c = _one(folder, "_kalibracio.json")
    if c:
        try:
            d = json.loads(c.read_text(encoding="utf-8"))
            return {k: d.get(k) for k in ("H_img_to_mm", "segments", "lens", "start_gate_mm", "end_gate_mm", "rungs", "source", "rms_mm")}
        except (OSError, ValueError):
            pass
    mm_file = folder / MM_FILE
    if mm_file.is_file():
        try:
            d = json.loads(mm_file.read_text(encoding="utf-8"))
            return {k: d.get(k) for k in ("frame_mm", "first_frame", "width", "start_gate_mm", "end_gate_mm", "rungs", "source")}
        except (OSError, ValueError):
            pass
    return None


def read_contours(folder: Path, first_frame: int, n_frames: int) -> Optional[list[Optional[list[list[float]]]]]:
    """Read mouse contour polygons saved in ``testhelyzet_kontur.json`` aligned with pose frames."""
    cf = folder / CONTOUR_FILE
    if not cf.is_file() or n_frames <= 0:
        return None
    try:
        d = json.loads(cf.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    raw = d.get("contours")
    if not isinstance(raw, list) or not raw:
        return None
    c_first = int(d.get("first_frame") or first_frame)
    out: list[Optional[list[list[float]]]] = [None] * n_frames
    offset = int(first_frame) - c_first
    for i in range(n_frames):
        j = i + offset
        if 0 <= j < len(raw) and isinstance(raw[j], list) and len(raw[j]) >= 4:
            out[i] = raw[j]
    return out if any(x is not None for x in out) else None


def state(folder: Path) -> dict[str, Any]:
    pose_data = read_pose(folder)
    mode = (pose_data or {}).get("mode") or detect_mode(folder)
    pts, labels, bones = schema_for(mode)
    cal = None if mode == "hotpad" else calibration(folder)
    contours: Optional[list[Optional[list[list[float]]]]] = None
    analysis = None
    if pose_data and pose_data.get("frames"):
        ev = load_events(folder)
        analysis = kinematics.summarize_subject(folder, pose_data, cal, ev)
        contours = read_contours(folder, int(pose_data.get("first_frame") or 0), len(pose_data["frames"]))
    proj = project_root_of(folder)
    kind = "hotpad" if mode == "hotpad" else "ladder"
    custom_model = bool(proj and (proj / "tanitas" / kind / "best.pt").is_file())
    return {
        "mode": mode,
        "points": pts,
        "labels": labels,
        "bones": bones,
        "pose": pose_data,
        "contours": contours,
        "calibration": cal,
        "analysis": analysis,
        "custom_model": custom_model,
    }


class PoseRunner:
    """Single-subject and sequential batch pose runner (the model is heavy)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.on_done: Optional[Callable[[], None]] = None
        self.jobs: dict[str, dict[str, Any]] = {}
        self.batch: dict[str, Any] = {"state": "", "done": 0, "total": 0, "current": "", "message": "", "errors": []}
        self._proc: Optional[subprocess.Popen[str]] = None
        self._cancel_batch = False

    def status(self, folder: str) -> dict[str, Any]:
        with self.lock:
            return dict(self.jobs.get(folder, {"state": ""}))

    def batch_status(self) -> dict[str, Any]:
        with self.lock:
            return {**self.batch, "errors": list(self.batch.get("errors") or [])}

    def busy(self) -> bool:
        with self.lock:
            return self.batch.get("state") == "fut" or any(j["state"] == "fut" for j in self.jobs.values())

    def cancel(self) -> None:
        with self.lock:
            self._cancel_batch = True
            proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    def _build_cmd(
        self,
        python: str,
        engine_folder: Path,
        folder: Path,
        video: Path,
        start: float = 0.0,
        end: float = 0.0,
        mode: Optional[str] = None,
        runs_only: bool = False,
        high_accuracy: bool = False,
    ) -> tuple[str, list[str]]:
        eff_mode = mode or detect_mode(folder, video)
        model, _ = resolve_model(engine_folder, eff_mode, folder)
        if model is None:
            fname = "hotpad_pose_ai.pt" if eff_mode == "hotpad" else "mouse_pose_ai.pt"
            raise ValueError(f"a testhelyzet-modell ({fname}) nincs az elemző motor mellett")
        calib = engine_calib(folder) if eff_mode == "static" else {}
        roi_str = str(calib.get("roi", "")) if eff_mode == "static" else ""
        cmd = [
            python, str(SCRIPT),
            "--video", str(video),
            "--model", str(model),
            "--out", str(folder / POSE_FILE),
            "--roi", roi_str,
            "--start", str(start),
            "--end", str(end),
            "--engine", str(engine_folder),
            "--mode", eff_mode,
        ]
        thresh_keys = {k: calib[k] for k in ("dark_t", "diff_t", "ladder_t", "fault_pct") if k in calib}
        if thresh_keys:
            cmd += ["--calib-params", json.dumps(thresh_keys)]
        if runs_only:
            runs = load_events(folder).get("runs") or []
            ivs = [[round(max(0.0, float(r["start"]) - 0.5), 3), round(float(r["end"]) + 0.5, 3)]
                   for r in runs if float(r["end"]) > float(r["start"])]
            if ivs:
                cmd += ["--intervals", json.dumps(ivs)]
        if eff_mode == "moving":
            reg = _one(folder, "_ladder_registration.json")
            ev_csv = _one(folder, "_letra_hibak.csv")
            if reg:
                cmd += ["--reg", str(reg)]
            if ev_csv:
                cmd += ["--events", str(ev_csv)]
        if high_accuracy:
            cmd.append("--high-accuracy")
        if user_settings.load().get("pose_cross_check", True) is False:
            cmd.append("--no-cross-check")
        return eff_mode, cmd

    def _run_one_sync(self, engine_folder: Path, key: str, cmd: list[str]) -> tuple[int, list[str]]:
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", YOLO_OFFLINE="true")
        env.setdefault("YOLO_CONFIG_DIR", os.path.join(tempfile.gettempdir(), "mks_ultralytics"))
        tail: list[str] = []
        with subprocess.Popen(
            cmd, cwd=str(engine_folder), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1, env=env,
        ) as proc:
            with self.lock:
                self._proc = proc
            for line in proc.stdout:  # type: ignore[union-attr]
                line = line.strip()
                if line.startswith("progress "):
                    a, _, b = line[len("progress "):].partition("/")
                    with self.lock:
                        self.jobs[key].update(done=int(a), total=int(b), message=f"{a} / {b} képkocka")
                elif line:
                    tail = (tail + [line])[-6:]
            rc = proc.wait()
        with self.lock:
            self._proc = None
        return rc, tail

    def start(
        self,
        python: str,
        engine_folder: Path,
        folder: Path,
        video: Path,
        start: float = 0.0,
        end: float = 0.0,
        mode: Optional[str] = None,
        runs_only: bool = False,
        high_accuracy: bool = False,
    ) -> None:
        if self.busy():
            raise ValueError("egy testhelyzet-számítás már fut; várd meg")
        _, cmd = self._build_cmd(python, engine_folder, folder, video, start, end, mode, runs_only, high_accuracy)
        key = str(folder)
        with self.lock:
            self.jobs[key] = {"state": "fut", "done": 0, "total": 0, "message": "Indul…"}

        def work() -> None:
            try:
                rc, tail = self._run_one_sync(engine_folder, key, cmd)
                with self.lock:
                    self.jobs[key] = ({"state": "kész", "message": "Kész."} if rc == 0 else
                                      {"state": "hiba", "message": f"A számítás hibával állt le: {' '.join(tail[-2:])}"[:400]})
                if self.on_done is not None:
                    self.on_done()
            except OSError as exc:
                with self.lock:
                    self.jobs[key] = {"state": "hiba", "message": f"Nem indult el: {exc}"}

        threading.Thread(target=work, daemon=True).start()

    def start_batch(
        self,
        python: str,
        engine_folder: Path,
        items: list[tuple[Path, Path, str]],
        runs_only: bool = False,
        high_accuracy: bool = False,
    ) -> None:
        if self.busy():
            raise ValueError("egy testhelyzet-számítás már fut; várd meg")
        if not items:
            raise ValueError("Nincs feldolgozható állat (hiányzó videó, vagy mindegyik kész).")
        cmds: list[tuple[Path, str, list[str]]] = []
        for folder, video, label in items:
            _, cmd = self._build_cmd(python, engine_folder, folder, video, runs_only=runs_only,
                                     high_accuracy=high_accuracy)
            cmds.append((folder, label, cmd))
        with self.lock:
            self._cancel_batch = False
            self.batch = {
                "state": "fut",
                "done": 0,
                "total": len(cmds),
                "current": cmds[0][1],
                "message": f"0 / {len(cmds)} állat",
                "errors": [],
            }

        def work() -> None:
            errs: list[str] = []
            done = 0
            cancelled = False
            for folder, label, cmd in cmds:
                with self.lock:
                    if self._cancel_batch:
                        cancelled = True
                        break
                    self.batch.update(current=label, message=f"{label} ({done + 1}/{len(cmds)})…")
                    key = str(folder)
                    self.jobs[key] = {"state": "fut", "done": 0, "total": 0, "message": "Indul…"}
                try:
                    rc, tail = self._run_one_sync(engine_folder, key, cmd)
                    if rc == 0:
                        with self.lock:
                            self.jobs[key] = {"state": "kész", "message": "Kész."}
                    else:
                        msg = f"{label}: {' '.join(tail[-2:])}"[:240]
                        errs.append(msg)
                        with self.lock:
                            self.jobs[key] = {"state": "hiba", "message": msg}
                except OSError as exc:
                    errs.append(f"{label}: {exc}")
                    with self.lock:
                        self.jobs[key] = {"state": "hiba", "message": str(exc)}
                done += 1
                with self.lock:
                    self.batch.update(done=done, errors=list(errs))
                if self.on_done is not None:
                    self.on_done()
            with self.lock:
                if cancelled or self._cancel_batch:
                    self.batch.update(state="leállítva", current="", message=f"Leállítva ({done}/{len(cmds)} kész).")
                elif errs:
                    self.batch.update(state="hiba" if len(errs) == len(cmds) else "kész", current="",
                                      message=f"Kész: {done - len(errs)}/{len(cmds)} ({len(errs)} hiba).")
                else:
                    self.batch.update(state="kész", current="", message=f"Kész: {done}/{len(cmds)} állat.")

        threading.Thread(target=work, daemon=True).start()
