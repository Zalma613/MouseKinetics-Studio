#!/usr/bin/env python3
"""Standalone YOLO-pose fine-tuning CLI (runs under the analysis engine's Python).

With ``--compare MODEL --val-dir DIR`` the new model and the model in use are both run on the validation images
(frames left out of the training) and an ``eval <name> err=<px> miss=<share> n=<images>`` line is printed for each;
the studio adopts the new model only if its score is not worse.
"""

from __future__ import annotations

import logging

import argparse
import os
import shutil
import tempfile

log = logging.getLogger(__name__)


def _detect_device() -> str:
    try:
        import torch  # noqa: PLC0415

        if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            return "mps"
        if torch.cuda.is_available():
            return "cuda:0"
    except Exception:
        log.debug("could not query torch for an accelerator, using the CPU", exc_info=True)
    return "cpu"


MISS_PENALTY = 0.25  # a frame where the model finds no mouse counts as an error of a quarter of the image diagonal


def read_label(path: str, w: int, h: int) -> list:
    """Keypoints of a YOLO-pose label line in pixels; None for an invisible point."""
    with open(path, encoding="utf-8") as fh:
        vals = [float(v) for v in fh.read().split()]
    kp = vals[5:]
    out = []
    for i in range(0, len(kp) - 2, 3):
        out.append((kp[i] * w, kp[i + 1] * h) if kp[i + 2] > 0 else None)
    return out


def score(items: list, predict) -> dict:
    """Mean keypoint error (px) over ``items`` = [(image path, label path, w, h)].

    ``predict(image path)`` returns the keypoints [(x, y) or None] of the best detection, or None when nothing was
    found; a miss counts as MISS_PENALTY x the image diagonal.
    """
    errs = []
    misses = 0
    for img, lbl, w, h in items:
        truth = read_label(lbl, w, h)
        pred = predict(img)
        if pred is None:
            misses += 1
            errs.append(MISS_PENALTY * (w * w + h * h) ** 0.5)
            continue
        d = [((p[0] - t[0]) ** 2 + (p[1] - t[1]) ** 2) ** 0.5 for p, t in zip(pred, truth, strict=False)
             if p is not None and t is not None]
        errs.append(sum(d) / len(d) if d else MISS_PENALTY * (w * w + h * h) ** 0.5)
    n = len(items)
    return {"err": round(sum(errs) / n, 3) if n else 0.0, "miss": round(misses / n, 3) if n else 0.0, "n": n}


def evaluate(model_path: str, val_dir: str, imgsz: int, device: str) -> dict:
    import cv2  # noqa: PLC0415
    from ultralytics import YOLO  # noqa: PLC0415

    model = YOLO(model_path)
    lbl_dir = os.path.join(os.path.dirname(os.path.dirname(val_dir)), "labels", os.path.basename(val_dir))
    items = []
    for f in sorted(os.listdir(val_dir)):
        lbl = os.path.join(lbl_dir, os.path.splitext(f)[0] + ".txt")
        img = cv2.imread(os.path.join(val_dir, f))
        if img is None or not os.path.isfile(lbl):
            continue
        items.append((os.path.join(val_dir, f), lbl, img.shape[1], img.shape[0]))

    def predict(path: str):
        res = model.predict(path, imgsz=imgsz, conf=0.15, device=device, verbose=False)
        if not res or res[0].keypoints is None or res[0].boxes is None or len(res[0].boxes) == 0:
            return None
        best = int(res[0].boxes.conf.argmax())
        xy = res[0].keypoints.xy[best].cpu().numpy()
        cf = res[0].keypoints.conf[best].cpu().numpy() if res[0].keypoints.conf is not None else [1.0] * len(xy)
        return [(float(x), float(y)) if c >= 0.15 else None for (x, y), c in zip(xy, cf, strict=False)]

    return score(items, predict)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--epochs", type=int, default=15)
    ap.add_argument("--imgsz", type=int, default=320)
    ap.add_argument("--compare", default="", help="model in use; compared with the new one on --val-dir")
    ap.add_argument("--val-dir", default="", help="validation images (left out of the training)")
    args = ap.parse_args()

    from ultralytics import YOLO  # noqa: PLC0415

    device = _detect_device()
    model = YOLO(args.base)
    work_dir = tempfile.mkdtemp(prefix="mks_pose_train_")

    def _on_epoch(trainer) -> None:
        curr = int(getattr(trainer, "epoch", 0)) + 1
        tot = int(getattr(trainer, "epochs", args.epochs))
        print(f"epoch {curr}/{tot}", flush=True)

    model.add_callback("on_train_epoch_end", _on_epoch)
    try:
        model.train(
            data=args.data,
            epochs=args.epochs,
            imgsz=args.imgsz,
            batch=8,
            lr0=0.001,
            freeze=6,
            device=device,
            project=work_dir,
            name="run",
            exist_ok=True,
            plots=False,
            verbose=False,
        )
        best = os.path.join(work_dir, "run", "weights", "best.pt")
        last = os.path.join(work_dir, "run", "weights", "last.pt")
        src = best if os.path.isfile(best) else last
        if not os.path.isfile(src):
            raise RuntimeError("A betanított modellfájl nem jött létre.")
        tmp_out = args.out + ".tmp"
        shutil.copy2(src, tmp_out)
        os.replace(tmp_out, args.out)
        if args.compare and args.val_dir and os.path.isdir(args.val_dir):
            for name, path in (("current", args.compare), ("new", args.out)):
                r = evaluate(path, args.val_dir, args.imgsz, device)
                print(f"eval {name} err={r['err']} miss={r['miss']} n={r['n']}", flush=True)
        print("kész", flush=True)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
