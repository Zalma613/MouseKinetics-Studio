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


def assign_splits(samples: list[tuple[Path, int]]) -> tuple[list[str], str]:
    """``train`` / ``val`` for each (video, frame) sample, so that validation frames are never neighbours of training ones.

    With two or more videos every fifth video (at least one) goes to validation as a whole: the check then shows how
    the model does on a recording it has not seen. With one video the last fifth of its corrected frames (a block in
    time, not every fifth frame) is used. Fewer than 6 samples: no validation set (the training's own is used).
    """
    n = len(samples)
    if n < 6:
        return ["train"] * n, "nincs"
    vids = sorted({str(v) for v, _ in samples})
    if len(vids) >= 2:
        n_val = max(1, len(vids) // 5)
        # spread the validation videos over the list instead of taking the last ones (often the newest session)
        step = len(vids) / n_val
        val_vids = {vids[int(i * step + step / 2) % len(vids)] for i in range(n_val)}
        out = ["val" if str(v) in val_vids else "train" for v, _ in samples]
        if "train" in out and "val" in out:
            return out, "videó"
    order = sorted(range(n), key=lambda i: (str(samples[i][0]), samples[i][1]))
    n_val = max(1, n // 5)
    val_idx = set(order[-n_val:])
    return ["val" if i in val_idx else "train" for i in range(n)], "időblokk"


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

    splits, split_how = assign_splits([(vid, fi) for _, vid, fi, _ in samples])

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

                split = splits[s_idx]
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

    n_val = sum(1 for _ in (ds_dir / "images" / "val").iterdir())
    # Ensure val directory is non-empty for ultralytics validation (then the comparison of the models is skipped)
    if not n_val:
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
    return {"dataset": str(ds_dir), "yaml": str(yaml_path), "samples": written, "kind": kind,
            "val_samples": n_val, "split": split_how if n_val else "nincs"}


def parse_eval_line(line: str) -> Optional[dict[str, Any]]:
    """``eval new err=6.21 miss=0.05 n=40`` -> {"model": "new", "err": 6.21, "miss": 0.05, "n": 40}."""
    parts = line.split()
    if len(parts) < 3 or parts[0] != "eval":
        return None
    out: dict[str, Any] = {"model": parts[1]}
    for kv in parts[2:]:
        k, _, v = kv.partition("=")
        try:
            out[k] = float(v)
        except ValueError:
            continue
    return out if "err" in out else None


def _px(v: float) -> str:
    return f"{v:.1f}".replace(".", ",")


def decide(new: Optional[dict[str, Any]], current: Optional[dict[str, Any]], current_is_base: bool) -> tuple[bool, str]:
    """Adopt the new model only if, on frames it was not trained on, it is at least as good as the one in use.

    The score is the mean keypoint error (px) with a missed detection counted as a large error (see the CLI).
    Without a validation set the new model is adopted, as before, and the message says it was not checked.
    """
    which = "az alapmodell" if current_is_base else "az eddigi saját modell"
    if not new or not current:
        return True, "Ellenőrző képkockák nélkül nem volt összevetés; az új modell használatban."
    if new["err"] <= current["err"]:
        return True, (f"Az új modell átlagos hibája {_px(new['err'])} px a tanításból kihagyott képkockákon "
                      f"({which}: {_px(current['err'])} px), ezért használatba vettem.")
    return False, (f"Az új modell nem lett jobb a tanításból kihagyott képkockákon ({_px(new['err'])} px, "
                   f"{which}: {_px(current['err'])} px), ezért {which} marad használatban.")


def remove_custom_model(project_root: Path, kind: str) -> None:
    d = project_root / TRAIN_DIR / kind
    for fname in ("best.pt", "meta.json", "candidate.pt"):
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
        current = out_pt if out_pt.is_file() else base  # the model the new one has to beat
        cand_pt = out_pt.with_name("candidate.pt")
        cmd = [
            python, str(TRAIN_SCRIPT),
            "--base", str(base),
            "--data", ds["yaml"],
            "--out", str(cand_pt),
            "--epochs", str(int(epochs)),
            "--imgsz", "320",
        ]
        if ds.get("val_samples"):
            cmd += ["--compare", str(current), "--val-dir", str(Path(ds["dataset"]) / "images" / "val")]
        with self.lock:
            self.job = {"state": "fut", "kind": kind, "epoch": 0, "epochs": int(epochs), "message": "Tanítás indul…"}

        def work() -> None:
            env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", YOLO_OFFLINE="true")
            env.setdefault("YOLO_CONFIG_DIR", os.path.join(tempfile.gettempdir(), "mks_ultralytics"))
            tail: list[str] = []
            evals: dict[str, dict[str, float]] = {}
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
                        elif line.startswith("eval "):
                            ev = parse_eval_line(line)
                            if ev:
                                evals[ev.pop("model")] = ev
                        elif line:
                            tail = (tail + [line])[-6:]
                    rc = proc.wait()
                if rc == 0 and cand_pt.is_file():
                    adopt, msg = decide(evals.get("new"), evals.get("current"), current == base)
                    meta_prev = _read_meta(p.folder, kind) if current == out_pt else None
                    if adopt:
                        os.replace(cand_pt, out_pt)
                    else:
                        cand_pt.unlink(missing_ok=True)
                    meta = meta_prev or {}
                    if adopt:
                        meta = {
                            "kind": kind,
                            "samples": ds["samples"],
                            "val_samples": ds.get("val_samples", 0),
                            "split": ds.get("split", ""),
                            "epochs": int(epochs),
                            "updated": dt.datetime.now().isoformat(timespec="seconds"),
                            "eval": evals,
                        }
                    meta["last_training"] = {"adopted": adopt, "eval": evals, "message": msg,
                                             "time": dt.datetime.now().isoformat(timespec="seconds")}
                    if out_pt.is_file():
                        (out_pt.parent / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
                    with self.lock:
                        self.job = {"state": "kész", "kind": kind, "epoch": int(epochs), "epochs": int(epochs),
                                    "adopted": adopt, "eval": evals,
                                    "message": f"Kész ({ds['samples']} képkocka). {msg}"}
                else:
                    with self.lock:
                        self.job = {"state": "hiba", "kind": kind, "epoch": 0, "epochs": int(epochs),
                                    "message": f"A tanítás hibával állt le: {' '.join(tail[-2:])}"[:400]}
            except OSError as exc:
                with self.lock:
                    self.job = {"state": "hiba", "kind": kind, "epoch": 0, "epochs": int(epochs),
                                "message": f"Nem indult el: {exc}"}

        threading.Thread(target=work, daemon=True).start()
