#!/usr/bin/env python3
"""Standalone YOLO-pose fine-tuning CLI (runs under the analysis engine's Python)."""

from __future__ import annotations

import argparse
import os
import shutil
import tempfile


def _detect_device() -> str:
    try:
        import torch  # noqa: PLC0415

        if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            return "mps"
        if torch.cuda.is_available():
            return "cuda:0"
    except Exception:  # noqa: BLE001
        pass
    return "cpu"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--epochs", type=int, default=15)
    ap.add_argument("--imgsz", type=int, default=320)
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
        print("kész", flush=True)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
