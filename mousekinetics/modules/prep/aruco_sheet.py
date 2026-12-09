"""Printable ArUco marker sheet at an exact physical size.

Markers are drawn cell by cell as vector rectangles, so the printed size is exact when the sheet is
printed at 100 % (actual size). A 50 mm scale bar on the sheet checks the print.
"""

from __future__ import annotations

import io
import math

import cv2
import numpy as np
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from .pdfkit import BOLD, REG, fit_font_size, register_fonts

DICTIONARIES = {
    "DICT_4X4_50": cv2.aruco.DICT_4X4_50,
    "DICT_4X4_100": cv2.aruco.DICT_4X4_100,
    "DICT_5X5_100": cv2.aruco.DICT_5X5_100,
    "DICT_6X6_250": cv2.aruco.DICT_6X6_250,
}

PRESETS = {
    "letra": {
        "label": "Létra: 6 marker (start, közép, cél – felül és alul)",
        "pdf_label": "Ladder (6 markers)",
        "ids": [0, 1, 2, 3, 4, 5],
    },
    "hotpad": {
        "label": "Hotpad: 4 marker a lap sarkaihoz",
        "pdf_label": "Hot plate (4 markers)",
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
    max_w = pw - 2 * margin
    cell_w = (size_mm + 2 * quiet_mm) * mm
    cell_h = cell_w + 9 * mm
    cols = max(1, int(max_w // (cell_w + 4 * mm)))
    gap = (max_w - cols * cell_w) / max(1, cols - 1) if cols > 1 else 0

    tcols = 3 if len(ids) in (5, 6) else max(1, min(4, len(ids)))
    trows = math.ceil(len(ids) / tcols) if with_position_table else 0
    table_h = (12 + trows * 7.5) * mm if with_position_table else 0

    def header() -> float:
        t_fs = fit_font_size(title, BOLD, max_w, 13.0)
        cv.setFont(BOLD, t_fs)
        cv.setFillColorRGB(0, 0, 0)
        cv.drawString(margin, ph - margin - 4 * mm, title)
        sub = f"{dictionary} · {size_mm:g} mm (+{quiet_mm:g} mm border) · Print 100%, matte paper"
        s_fs = fit_font_size(sub, REG, max_w, 8.8)
        cv.setFont(REG, s_fs)
        cv.drawString(margin, ph - margin - 10 * mm, sub)
        y = ph - margin - 16.5 * mm
        cv.setLineWidth(0.8)
        cv.line(margin, y, margin + 50 * mm, y)
        for t in range(0, 51, 10):
            cv.line(margin + t * mm, y - 1.5 * mm, margin + t * mm, y + 1.5 * mm)
        cv.drawString(margin + 53 * mm, y - 1.2 * mm, "← 50 mm check")
        return y - 8 * mm

    top = header()
    x_i = 0
    y = top - cell_h
    for marker_id, b in zip(ids, bits, strict=True):
        if y < margin + table_h:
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
        lbl = f"ID {marker_id} · {size_mm:g} mm"
        cv.setFont(BOLD, fit_font_size(lbl, BOLD, cell_w, 9.0))
        cv.drawString(x, y + 4 * mm, lbl)
        x_i += 1
        if x_i >= cols:
            x_i = 0
            y -= cell_h + 3 * mm

    if with_position_table:
        heading = "Marker centers (mm):"
        cv.setFillColorRGB(0, 0, 0)
        cv.setFont(BOLD, fit_font_size(heading, BOLD, max_w, 9.5))
        ty = margin + trows * 7.5 * mm + 3 * mm
        cv.drawString(margin, ty, heading)
        cv.setFont(REG, 8.5)
        cw = max_w / tcols
        for k, marker_id in enumerate(ids):
            r_idx, c_idx = divmod(k, tcols)
            cx = margin + c_idx * cw
            row_y = ty - (r_idx + 1) * 7.0 * mm
            id_txt = f"ID {marker_id}:"
            cv.drawString(cx + 2, row_y, id_txt)
            line_x0 = cx + 2 + cv.stringWidth(id_txt, REG, 8.5) + 4
            line_x1 = cx + cw - 4 * mm
            if line_x1 - line_x0 > 6:
                cv.setStrokeColorRGB(0.4, 0.4, 0.4)
                cv.line(line_x0, row_y - 1, line_x1, row_y - 1)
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
