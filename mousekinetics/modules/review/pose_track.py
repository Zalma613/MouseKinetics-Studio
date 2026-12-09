#!/usr/bin/env python3
"""Body position of the mouse in every frame (run with the analysis engine's Python, which has the pose model).

Writes one row per frame: time and nine body points (x, y in pixels of the original video, and the model's
confidence). The pose model is the engine's own ``mouse_pose_ai.pt`` (YOLO pose, nine points). The frame is cut
to the ladder region first (``--roi``), as the engine does, so the mouse is large enough for the model.

This file must stay independent of the studio package: it is run by the engine's Python, which may be another one.
"""

from __future__ import annotations

import argparse
import csv
import os
import sys

import cv2
import numpy as np

POINTS = ["orr", "fej", "vall", "mellso_mancs", "gerinc", "csipo", "hatso_mancs", "farokto", "farokvég"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--roi", default="", help="x,y,w,h of the ladder region (empty = whole frame)")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float, default=0.0, help="0 = to the end")
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--min-conf", type=float, default=0.25)
    args = ap.parse_args()

    from ultralytics import YOLO  # noqa: PLC0415

    model = YOLO(args.model)
    cap = cv2.VideoCapture(args.video)
    if not cap.isOpened():
        sys.exit("A videó nem nyitható meg.")
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0) or 30.0
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    W, H = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if args.roi:
        x, y, w, h = (int(float(v)) for v in args.roi.split(","))
        # the mouse walks above the rungs: give room above and a little below the engine's region
        y0 = max(0, y - h // 2)
        y1 = min(H, y + h + h // 4)
        x0, x1 = max(0, x - 20), min(W, x + w + 20)
    else:
        x0, y0, x1, y1 = 0, 0, W, H
    first = int(args.start * fps)
    last = int(args.end * fps) if args.end > 0 else (n - 1 if n > 0 else 10 ** 9)
    if first > 0:
        cap.set(cv2.CAP_PROP_POS_FRAMES, first)
    device = None
    try:
        import torch  # noqa: PLC0415

        device = "mps" if torch.backends.mps.is_available() else ("cuda:0" if torch.cuda.is_available() else "cpu")
    except Exception:  # noqa: BLE001
        device = "cpu"
    tmp = args.out + ".tmp"
    total = max(1, last - first + 1)
    done = 0
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        wr = csv.writer(fh, delimiter=";")
        wr.writerow(["Kepkocka", "Ido_mp"] + [f"{p}_{k}" for p in POINTS for k in ("x", "y", "c")])
        wr.writerow(["#", f"fps={fps:.4f}", f"meret={W}x{H}", f"kivagas={x0},{y0},{x1 - x0},{y1 - y0}"])
        idx = first
        while idx <= last:
            batch, ids = [], []
            while len(batch) < args.batch and idx <= last:
                ok, frame = cap.read()
                if not ok:
                    last = idx - 1
                    break
                batch.append(frame[y0:y1, x0:x1])
                ids.append(idx)
                idx += 1
            if not batch:
                break
            results = model.predict(batch, verbose=False, device=device, conf=0.15)
            for fi, res in zip(ids, results, strict=True):
                row = [fi, f"{fi / fps:.4f}"]
                kp = getattr(res, "keypoints", None)
                if kp is not None and kp.xy is not None and len(kp.xy) and res.boxes is not None and len(res.boxes):
                    best = int(np.argmax(res.boxes.conf.cpu().numpy()))
                    xy = kp.xy[best].cpu().numpy()
                    cf = kp.conf[best].cpu().numpy() if getattr(kp, "conf", None) is not None else np.ones(len(xy))
                    for k in range(len(POINTS)):
                        if k < len(xy) and float(cf[k]) >= args.min_conf and xy[k][0] > 0 and xy[k][1] > 0:
                            row += [f"{xy[k][0] + x0:.1f}", f"{xy[k][1] + y0:.1f}", f"{float(cf[k]):.2f}"]
                        else:
                            row += ["", "", ""]
                else:
                    row += [""] * (3 * len(POINTS))
                wr.writerow(row)
            done += len(batch)
            print(f"progress {done}/{total}", flush=True)
    cap.release()
    os.replace(tmp, args.out)
    print(f"kész: {done} képkocka", flush=True)


if __name__ == "__main__":
    main()
