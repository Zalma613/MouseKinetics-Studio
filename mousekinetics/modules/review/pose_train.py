"""Active-learning YOLO-pose fine-tuning from hand/AI corrections in ``testhelyzet_javitas.json``."""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any, Optional

import cv2

from ...core.project import Project
from ..analysis.inventory import RESULTS_DIR
from . import pose, review

TRAIN_DIR = "tanitas"
MIN_SAMPLES = 4
TRAIN_SCRIPT = Path(__file__).resolve().with_name("train_pose_cli.py")


def kind_of_mode(mode: str) -> str:
    return "hotpad" if mode == "hotpad" else "ladder"


def project_model(project_root: Path, mode: str) -> Optional[Path]:
    p = project_root / TRAIN_DIR / kind_of_mode(mode) / "best.pt"
    return p if p.is_file() else None


def _read_meta(project_root: Path, kind: str) -> Optional[dict[str, Any]]:
    f = project_root / TRAIN_DIR / kind / "meta.json"
    if not f.is_file():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def count_samples(p: Project) -> dict[str, Any]:
    base = p.folder / RESULTS_DIR
    counts = {"ladder": 0, "hotpad": 0}
    if base.is_dir():
        for test_dir in base.iterdir():
            if not test_dir.is_dir():
                continue
            for sess_dir in test_dir.iterdir():
                if not sess_dir.is_dir():
                    continue
                for subj in sess_dir.iterdir():
                    if not (subj.is_dir() and subj.name.startswith("Egyed_")):
                        continue
                    fixes = pose.load_fixes(subj)
                    if not fixes:
                        continue
                    k = "hotpad" if review.subject_kind(subj) == "hotpad" else "ladder"
                    counts[k] += len(fixes)
    return {
        "samples": counts,
        "models": {
            "ladder": _read_meta(p.folder, "ladder"),
            "hotpad": _read_meta(p.folder, "hotpad"),
        },
    }


def _deinterlace_blend(bgr):
    h = bgr.shape[0]
    if h < 4:
        return bgr
    out = bgr.copy()
    avg = ((bgr[0:h - (h % 2):2].astype("uint16") + bgr[1:h - (h % 2):2].astype("uint16")) >> 1).astype("uint8")
    out[0:h - (h % 2):2] = avg
    out[1:h - (h % 2):2] = avg
    return out


def build_dataset(p: Project, kind: str) -> dict[str, Any]:
    """Exports all corrected frames of ``kind`` ('ladder' or 'hotpad') into a YOLO-pose dataset."""
    if kind not in ("ladder", "hotpad"):
        raise ValueError(f"Ismeretlen tanítási típus: {kind}")
    pts, _, _ = pose.schema_for("hotpad" if kind == "hotpad" else "static")
    n_pts = len(pts)

    base = p.folder / RESULTS_DIR
    samples: list[tuple[Path, Path, int, list[Optional[tuple[float, float]]]]] = []
    if base.is_dir():
        for test_dir in sorted(base.iterdir()):
            if not test_dir.is_dir():
                continue
            for sess_dir in sorted(test_dir.iterdir()):
                if not sess_dir.is_dir():
                    continue
                for subj in sorted(sess_dir.iterdir()):
                    if not (subj.is_dir() and subj.name.startswith("Egyed_")):
                        continue
                    skind = "hotpad" if review.subject_kind(subj) == "hotpad" else "ladder"
                    if skind != kind:
                        continue
                    fixes = pose.load_fixes(subj)
                    if not fixes:
                        continue
                    ev = review.load_events(subj)
                    vid = review.find_video(subj, ev.get("video_name", ""))
                    if not vid or not vid.is_file():
                        continue
                    pdata = pose.read_pose(subj)
                    pframes = (pdata or {}).get("frames") or []
                    pfirst = int((pdata or {}).get("first_frame", 0))
                    for fkey, fpts in sorted(fixes.items(), key=lambda kv: int(kv[0])):
                        fi = int(fkey)
                        rel = fi - pfirst
                        row = pframes[rel] if 0 <= rel < len(pframes) else None
                        merged: list[Optional[tuple[float, float]]] = []
                        n_ok = 0
                        for k, pname in enumerate(pts):
                            if pname in fpts:
                                merged.append((float(fpts[pname][0]), float(fpts[pname][1])))
                                n_ok += 1
                            elif row is not None and 2 + 3 * k < len(row) and row[1 + 3 * k] is not None:
                                merged.append((float(row[1 + 3 * k]), float(row[2 + 3 * k])))
                                n_ok += 1
                            else:
                                merged.append(None)
                        if n_ok >= 3:
                            samples.append((subj, vid, fi, merged))

    if len(samples) < MIN_SAMPLES:
        raise ValueError(
            f"Legalább {MIN_SAMPLES} javított képkocka szükséges a tanításhoz ({kind}: jelenleg {len(samples)})."
        )

    ds_dir = p.folder / TRAIN_DIR / kind / "dataset"
    if ds_dir.exists():
        shutil.rmtree(ds_dir)
    for split in ("train", "val"):
        (ds_dir / "images" / split).mkdir(parents=True, exist_ok=True)
        (ds_dir / "labels" / split).mkdir(parents=True, exist_ok=True)

    # Group reads per video to avoid reopening VideoCapture repeatedly
    by_vid: dict[Path, list[tuple[int, int, list[Optional[tuple[float, float]]]]]] = {}
    for s_idx, (_, vid, fi, merged) in enumerate(samples):
        by_vid.setdefault(vid, []).append((s_idx, fi, merged))

    written = 0
    for vid, items in by_vid.items():
        cap = cv2.VideoCapture(str(vid))
        if not cap.isOpened():
            continue
        deint = vid.suffix.lower() in (".mts", ".m2ts")
        try:
            for s_idx, fi, merged in items:
                cap.set(cv2.CAP_PROP_POS_FRAMES, fi)
                ok, raw = cap.read()
                if not ok or raw is None:
                    continue
                fr = _deinterlace_blend(raw) if deint else raw
                ih, iw = fr.shape[:2]
                valid_pts = [pt for pt in merged if pt is not None]
                xs = [pt[0] for pt in valid_pts]
                ys = [pt[1] for pt in valid_pts]
                bw = max(48.0, max(xs) - min(xs))
                bh = max(32.0, max(ys) - min(ys))
                pad_x = max(56.0, bw * 0.65)
                pad_y = max(44.0, bh * 0.75)
                cx1 = max(0, int(round(min(xs) - pad_x)))
                cy1 = max(0, int(round(min(ys) - pad_y)))
                cx2 = min(iw, int(round(max(xs) + pad_x)))
                cy2 = min(ih, int(round(max(ys) + pad_y)))
                cw, ch = cx2 - cx1, cy2 - cy1
                if cw < 48 or ch < 40:
                    continue
                crop = fr[cy1:cy2, cx1:cx2]

                split = "val" if (len(samples) >= 6 and s_idx % 5 == 0) else "train"
                stem = f"s_{s_idx:04d}_f{fi}"
                cv2.imwrite(str(ds_dir / "images" / split / f"{stem}.jpg"), crop, [int(cv2.IMWRITE_JPEG_QUALITY), 94])

                bx0 = max(0.0, min(xs) - max(10.0, bw * 0.12) - cx1)
                by0 = max(0.0, min(ys) - max(8.0, bh * 0.16) - cy1)
                bx1 = min(float(cw), max(xs) + max(10.0, bw * 0.12) - cx1)
                by1 = min(float(ch), max(ys) + max(8.0, bh * 0.16) - cy1)
                bxc = ((bx0 + bx1) * 0.5) / cw
                byc = ((by0 + by1) * 0.5) / ch
                bnw = max(0.05, (bx1 - bx0) / cw)
                bnh = max(0.05, (by1 - by0) / ch)

                parts = ["0", f"{bxc:.6f}", f"{byc:.6f}", f"{bnw:.6f}", f"{bnh:.6f}"]
                for pt in merged:
                    if pt is None:
                        parts += ["0.000000", "0.000000", "0"]
                    else:
                        kx = max(0.0, min(1.0, (pt[0] - cx1) / cw))
                        ky = max(0.0, min(1.0, (pt[1] - cy1) / ch))
                        parts += [f"{kx:.6f}", f"{ky:.6f}", "2"]
                (ds_dir / "labels" / split / f"{stem}.txt").write_text(" ".join(parts) + "\n", encoding="utf-8")
                written += 1
        finally:
            cap.release()

    if written < MIN_SAMPLES:
        raise ValueError(f"Csak {written} érvényes tanítókép készült (minimum {MIN_SAMPLES}).")

    # Ensure val directory is non-empty for ultralytics validation
    if not any((ds_dir / "images" / "val").iterdir()):
        first_img = next((ds_dir / "images" / "train").iterdir())
        first_lbl = ds_dir / "labels" / "train" / f"{first_img.stem}.txt"
        shutil.copy2(first_img, ds_dir / "images" / "val" / first_img.name)
        shutil.copy2(first_lbl, ds_dir / "labels" / "val" / first_lbl.name)

    flip_idx = list(range(n_pts))
    yaml_text = (
        f"path: {ds_dir.as_posix()}\n"
        "train: images/train\n"
        "val: images/val\n"
        f"kpt_shape: [{n_pts}, 3]\n"
        f"flip_idx: {flip_idx}\n"
        "names:\n"
        "  0: mouse\n"
    )
    yaml_path = ds_dir / "data.yaml"
    yaml_path.write_text(yaml_text, encoding="utf-8")
    return {"dataset": str(ds_dir), "yaml": str(yaml_path), "samples": written, "kind": kind}


def remove_custom_model(project_root: Path, kind: str) -> None:
    d = project_root / TRAIN_DIR / kind
    for fname in ("best.pt", "meta.json"):
        f = d / fname
        if f.is_file():
            f.unlink()


class PoseTrainRunner:
    """Runs active-learning YOLO-pose fine-tuning in the background (one job at a time)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.job: dict[str, Any] = {"state": "", "kind": "", "epoch": 0, "epochs": 0, "message": ""}

    def status(self, p: Project) -> dict[str, Any]:
        with self.lock:
            st = dict(self.job)
        return {**st, **count_samples(p)}

    def busy(self) -> bool:
        with self.lock:
            return self.job.get("state") == "fut"

    def start(self, python: str, engine_folder: Path, p: Project, kind: str, epochs: int = 15) -> None:
        if self.busy():
            raise ValueError("Már fut egy modell-továbbtanítás; várd meg, amíg befejeződik.")
        base = pose.model_path(engine_folder, "hotpad" if kind == "hotpad" else "static")
        if base is None:
            raise ValueError("Az alap testhelyzet-modell nem található az elemző motor mellett.")
        ds = build_dataset(p, kind)
        out_pt = p.folder / TRAIN_DIR / kind / "best.pt"
        out_pt.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            python, str(TRAIN_SCRIPT),
            "--base", str(base),
            "--data", ds["yaml"],
            "--out", str(out_pt),
            "--epochs", str(int(epochs)),
            "--imgsz", "320",
        ]
        with self.lock:
            self.job = {"state": "fut", "kind": kind, "epoch": 0, "epochs": int(epochs), "message": "Tanítás indul…"}

        def work() -> None:
            env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", YOLO_OFFLINE="true")
            env.setdefault("YOLO_CONFIG_DIR", os.path.join(tempfile.gettempdir(), "mks_ultralytics"))
            tail: list[str] = []
            try:
                with subprocess.Popen(
                    cmd, cwd=str(engine_folder), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace", bufsize=1, env=env,
                ) as proc:
                    for line in proc.stdout:  # type: ignore[union-attr]
                        line = line.strip()
                        if line.startswith("epoch "):
                            a, _, b = line[len("epoch "):].partition("/")
                            with self.lock:
                                self.job.update(epoch=int(a), epochs=int(b), message=f"Tanítás: {a} / {b}. korszak")
                        elif line:
                            tail = (tail + [line])[-6:]
                    rc = proc.wait()
                if rc == 0 and out_pt.is_file():
                    meta = {
                        "kind": kind,
                        "samples": ds["samples"],
                        "epochs": int(epochs),
                        "updated": dt.datetime.now().isoformat(timespec="seconds"),
                    }
                    (out_pt.parent / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
                    with self.lock:
                        self.job = {"state": "kész", "kind": kind, "epoch": int(epochs), "epochs": int(epochs),
                                    "message": f"Kész ({ds['samples']} képkocka)."}
                else:
                    with self.lock:
                        self.job = {"state": "hiba", "kind": kind, "epoch": 0, "epochs": int(epochs),
                                    "message": f"A tanítás hibával állt le: {' '.join(tail[-2:])}"[:400]}
            except OSError as exc:
                with self.lock:
                    self.job = {"state": "hiba", "kind": kind, "epoch": 0, "epochs": int(epochs),
                                "message": f"Nem indult el: {exc}"}

        threading.Thread(target=work, daemon=True).start()
