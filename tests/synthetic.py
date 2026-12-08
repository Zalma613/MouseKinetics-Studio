"""Synthetic recordings for tests: ArUco markers on a ladder side seen through a known perspective."""

from __future__ import annotations

import cv2
import numpy as np

from mousekinetics.modules.calib.calibrate import LadderSetup
from mousekinetics.modules.prep import aruco_sheet, qr_cards

SRC_MM = np.float32([[0, -40], [530, -40], [530, 70], [0, 70]])
DST_PX = np.float32([[60, 250], [1230, 230], [1250, 520], [40, 540]])


def true_homography() -> np.ndarray:
    return cv2.getPerspectiveTransform(SRC_MM, DST_PX).astype(np.float64)


def make_video(path: str, setup: LadderSetup, card: qr_cards.Card | None = None, shift_after_s: float | None = None,
               size: tuple[int, int] = (1280, 720), fps: int = 20, seconds: float = 3.0) -> None:
    ppm, x0, y0 = 4.0, -40.0, -60.0
    canvas = np.full((int(140 * ppm), int(600 * ppm)), 200, np.uint8)
    cv2.rectangle(canvas, (0, int(-y0 * ppm)), (canvas.shape[1], int((15 - y0) * ppm)), 120, -1)
    for m in setup.markers:
        s = int(setup.marker_size_mm * ppm)
        img = cv2.resize(aruco_sheet.marker_image(setup.dictionary, m.id, 20, 0), (s, s), interpolation=cv2.INTER_NEAREST)
        q = int(5 * ppm)
        cx, cy = int((m.x_mm - x0) * ppm), int((m.y_mm - y0) * ppm)
        canvas[cy - s // 2 - q: cy + s // 2 + q, cx - s // 2 - q: cx + s // 2 + q] = 255
        canvas[cy - s // 2: cy - s // 2 + s, cx - s // 2: cx - s // 2 + s] = img
    to_mm = np.array([[1 / ppm, 0, x0], [0, 1 / ppm, y0], [0, 0, 1]])
    base = true_homography() @ to_mm
    vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), fps, size)
    for k in range(int(seconds * fps)):
        M = base
        if shift_after_s is not None and k / fps >= shift_after_s:
            M = np.array([[1, 0, 15], [0, 1, 6], [0, 0, 1.0]]) @ base
        fr = cv2.cvtColor(cv2.warpPerspective(canvas, M, size, borderValue=90), cv2.COLOR_GRAY2BGR)
        if card is not None and k / fps < 1.0:
            mat = np.array(qr_cards.qr_matrix(qr_cards.card_payload(card)))
            qr = np.kron(np.where(mat, 0, 255).astype(np.uint8), np.ones((8, 8), np.uint8))
            qr = cv2.copyMakeBorder(qr, 32, 32, 32, 32, cv2.BORDER_CONSTANT, value=255)
            fr[20:20 + qr.shape[0], 20:20 + qr.shape[1]] = cv2.cvtColor(qr, cv2.COLOR_GRAY2BGR)
        vw.write(fr)
    vw.release()
