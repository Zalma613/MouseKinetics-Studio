"""Printable ArUco marker sheet at an exact physical size.

Markers are drawn cell by cell as vector rectangles, so the printed size is exact when the sheet is
printed at 100 % (actual size). A 50 mm scale bar on the sheet checks the print.
"""

from __future__ import annotations

import io

import cv2
import numpy as np
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from .pdfkit import BOLD, REG, register_fonts

DICTIONARIES = {
    "DICT_4X4_50": cv2.aruco.DICT_4X4_50,
    "DICT_4X4_100": cv2.aruco.DICT_4X4_100,
    "DICT_5X5_100": cv2.aruco.DICT_5X5_100,
    "DICT_6X6_250": cv2.aruco.DICT_6X6_250,
}

PRESETS = {
    "letra": {
        "label": "Létra: 6 marker (start, közép, cél – felül és alul)",
        "pdf_label": "Ladder: 6 markers (start, middle, goal – top and bottom)",
        "ids": [0, 1, 2, 3, 4, 5],
    },
    "hotpad": {
        "label": "Hotpad: 4 marker a lap sarkaihoz",
        "pdf_label": "Hot plate: 4 corner markers",
        "ids": [10, 11, 12, 13],
    },
}


def marker_bits(dictionary: str, marker_id: int) -> np.ndarray:
    """Bit matrix (1 = black) including the one-cell black border."""
    d = cv2.aruco.getPredefinedDictionary(DICTIONARIES[dictionary])
    n = d.markerSize + 2
    if not 0 <= marker_id < d.bytesList.shape[0]:
        raise ValueError(f"{dictionary}: az ID 0 és {d.bytesList.shape[0] - 1} között lehet")
    img = cv2.aruco.generateImageMarker(d, int(marker_id), n)
    return (img < 128).astype(np.uint8)


def marker_image(dictionary: str, marker_id: int, px_per_cell: int = 20, quiet_cells: int = 2) -> np.ndarray:
    """Raster preview / test image of one marker with a white quiet zone."""
    bits = marker_bits(dictionary, marker_id)
    img = np.where(bits == 1, 0, 255).astype(np.uint8)
    img = np.kron(img, np.ones((px_per_cell, px_per_cell), np.uint8))
    q = quiet_cells * px_per_cell
    return cv2.copyMakeBorder(img, q, q, q, q, cv2.BORDER_CONSTANT, value=255)


def aruco_sheet_pdf(ids: list[int], dictionary: str = "DICT_4X4_50", size_mm: float = 25.0, quiet_mm: float = 5.0,
                    title: str = "ArUco markers", with_position_table: bool = True) -> bytes:
    if dictionary not in DICTIONARIES:
        raise ValueError(f"ismeretlen szótár: {dictionary}")
    if not ids:
        raise ValueError("nincs marker-ID")
    if not 10.0 <= size_mm <= 150.0:
        raise ValueError("a marker mérete 10 és 150 mm között lehet")
    bits = [marker_bits(dictionary, i) for i in ids]
    register_fonts()
    buf = io.BytesIO()
    cv = canvas.Canvas(buf, pagesize=A4)
    cv.setTitle(title)
    pw, ph = A4
    margin = 15 * mm
    cell_w = (size_mm + 2 * quiet_mm) * mm
    cell_h = cell_w + 9 * mm
    cols = max(1, int((pw - 2 * margin) // (cell_w + 4 * mm)))
    gap = ((pw - 2 * margin) - cols * cell_w) / max(1, cols - 1) if cols > 1 else 0

    def header() -> float:
        cv.setFont(BOLD, 14)
        cv.drawString(margin, ph - margin - 4 * mm, title)
        cv.setFont(REG, 9)
        cv.drawString(margin, ph - margin - 10 * mm,
                      f"{dictionary} · {size_mm:g} mm marker + {quiet_mm:g} mm white quiet zone · print at 100% / actual size, matte paper")
        y = ph - margin - 17 * mm
        cv.setLineWidth(0.8)
        cv.line(margin, y, margin + 50 * mm, y)
        for t in range(0, 51, 10):
            cv.line(margin + t * mm, y - 1.5 * mm, margin + t * mm, y + 1.5 * mm)
        cv.drawString(margin + 53 * mm, y - 1.2 * mm, "← must measure exactly 50 mm after printing")
        return y - 8 * mm

    top = header()
    x_i = 0
    y = top - cell_h
    for marker_id, b in zip(ids, bits, strict=True):
        if y < margin + (32 * mm if with_position_table else 0):
            cv.showPage()
            top = header()
            y = top - cell_h
            x_i = 0
        x = margin + x_i * (cell_w + gap)
        cv.setDash(3, 3)
        cv.setLineWidth(0.4)
        cv.setStrokeColorRGB(0.6, 0.6, 0.6)
        cv.rect(x, y + 9 * mm, cell_w, cell_w, stroke=1, fill=0)
        cv.setDash()
        n = b.shape[0]
        cs = size_mm * mm / n
        ox, oy = x + quiet_mm * mm, y + 9 * mm + quiet_mm * mm
        cv.setFillColorRGB(0, 0, 0)
        for r in range(n):
            for c in range(n):
                if b[r, c]:
                    cv.rect(ox + c * cs, oy + (n - 1 - r) * cs, cs, cs, stroke=0, fill=1)
        cv.setFont(BOLD, 10)
        cv.drawString(x, y + 4 * mm, f"ID {marker_id}")
        cv.setFont(REG, 7.5)
        cv.drawString(x + 14 * mm, y + 4 * mm, f"{size_mm:g} mm")
        x_i += 1
        if x_i >= cols:
            x_i = 0
            y -= cell_h + 3 * mm

    if with_position_table:
        cv.setFont(BOLD, 10)
        ty = margin + 24 * mm
        cv.drawString(margin, ty, "Calibration: marker center from ladder 0 point (mm) – measure once")
        cv.setFont(REG, 9)
        row_y = ty - 7 * mm
        cw = (pw - 2 * margin) / max(1, len(ids))
        for k, marker_id in enumerate(ids):
            cx = margin + k * cw
            cv.drawString(cx + 2, row_y, f"ID {marker_id}:")
            cv.line(cx + 15 * mm, row_y - 1, cx + cw - 4 * mm, row_y - 1)
    cv.showPage()
    cv.save()
    return buf.getvalue()


def marker_svg(dictionary: str, marker_id: int, quiet_cells: int = 1) -> str:
    bits = marker_bits(dictionary, marker_id)
    n = bits.shape[0]
    size = n + 2 * quiet_cells
    rects = "".join(
        f'<rect x="{c + quiet_cells}" y="{r + quiet_cells}" width="1.02" height="1.02"/>'
        for r in range(n) for c in range(n) if bits[r, c]
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" shape-rendering="crispEdges" role="img" '
        f'aria-label="ArUco marker {marker_id}"><rect width="{size}" height="{size}" fill="#fff"/><g fill="#000">{rects}</g></svg>'
    )
