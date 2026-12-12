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


# a camera with a clearly bent (barrel) lens, for the lens-distortion tests
LENS_SIZE = (640, 480)
LENS_K = np.array([[560.0, 0.0, 322.0], [0.0, 560.0, 238.0], [0.0, 0.0, 1.0]])
LENS_DIST = np.array([-0.28, 0.09, 0.0, 0.0, 0.0])


def bend_image(img: np.ndarray, K: np.ndarray = LENS_K, dist: np.ndarray = LENS_DIST) -> np.ndarray:
    """What the bent lens would show of a picture taken by a straight one (same camera matrix)."""
    h, w = img.shape[:2]
    grid = np.stack(np.meshgrid(np.arange(w, dtype=np.float64), np.arange(h, dtype=np.float64)), axis=-1).reshape(-1, 1, 2)
    src = cv2.undistortPoints(grid, K, dist, P=K).reshape(h, w, 2).astype(np.float32)
    return cv2.remap(img, src[..., 0], src[..., 1], cv2.INTER_LINEAR, borderValue=(90, 90, 90))


def make_lens_video(path: str, frames: int = 24, fps: int = 8) -> None:
    """The ChArUco board of lens.py in many tilted positions, seen through the bent lens."""
    from mousekinetics.modules.calib import lens  # noqa: PLC0415

    b = lens.BOARD
    w_mm, h_mm = b["squares_x"] * b["square_mm"], b["squares_y"] * b["square_mm"]
    ppm = 4.0
    board_img = lens.board().generateImage((int(w_mm * ppm), int(h_mm * ppm)), marginSize=0, borderBits=1)
    pad = 40
    board_img = cv2.copyMakeBorder(board_img, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=255)
    plane = np.array([[-pad / ppm, -pad / ppm, 0], [w_mm + pad / ppm, -pad / ppm, 0], [w_mm + pad / ppm, h_mm + pad / ppm, 0],
                      [-pad / ppm, h_mm + pad / ppm, 0]], np.float64)
    src = np.float32([[0, 0], [board_img.shape[1], 0], [board_img.shape[1], board_img.shape[0]], [0, board_img.shape[0]]])
    rng = np.random.default_rng(7)
    vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), fps, LENS_SIZE)
    for _ in range(frames):
        rvec = np.array([rng.uniform(-0.45, 0.45), rng.uniform(-0.45, 0.45), rng.uniform(-0.3, 0.3)])
        z = rng.uniform(380, 520)
        tvec = np.array([-w_mm / 2 + rng.uniform(-90, 90), -h_mm / 2 + rng.uniform(-60, 60), z])
        img_pts, _ = cv2.projectPoints(plane, rvec, tvec, LENS_K, np.zeros(5))
        M = cv2.getPerspectiveTransform(src, img_pts.reshape(-1, 2).astype(np.float32))
        straight = cv2.warpPerspective(cv2.cvtColor(board_img, cv2.COLOR_GRAY2BGR), M, LENS_SIZE, borderValue=(90, 90, 90))
        vw.write(bend_image(straight))
    vw.release()
