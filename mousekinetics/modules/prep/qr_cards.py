"""Printable ID cards with a QR code: shown to the camera for 2-3 s at the start of every recording.

The QR text is ``MKS1|<round>|<test>|<time point>|<animal ID>|<group>|<date>``; the analysis reads it
back from the video and files the recording under the right animal without relying on file names.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

import segno
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from .pdfkit import BOLD, REG, fit_font_size, register_fonts

PAYLOAD_PREFIX = "MKS1"


@dataclass(frozen=True)
class Card:
    animal: str
    group: str = ""
    test: str = ""
    time: str = ""
    round: str = ""
    date: str = ""
    time_label: str = ""  # printed name of the session (with accents); the QR carries ``time``


def card_payload(c: Card) -> str:
    parts = [PAYLOAD_PREFIX, c.round, c.test, c.time, c.animal, c.group, c.date]
    return "|".join(p.replace("|", "/") for p in parts)


def parse_card_payload(text: str) -> Card | None:
    parts = (text or "").strip().split("|")
    if len(parts) != 7 or parts[0] != PAYLOAD_PREFIX or not parts[4]:
        return None
    _, rnd, test, time, animal, group, date = parts
    return Card(animal=animal, group=group, test=test, time=time, round=rnd, date=date)


def qr_matrix(text: str) -> list[list[bool]]:
    q = segno.make(text, error="m", micro=False)
    return [[bool(v) for v in row] for row in q.matrix]


def _draw_qr(cv: canvas.Canvas, text: str, x: float, y: float, size: float) -> None:
    m = qr_matrix(text)
    n = len(m)
    quiet = 2
    cell = size / (n + 2 * quiet)
    cv.setFillColorRGB(1, 1, 1)
    cv.rect(x, y, size, size, stroke=0, fill=1)
    cv.setFillColorRGB(0, 0, 0)
    for r, row in enumerate(m):
        for c, dark in enumerate(row):
            if dark:
                cv.rect(x + (c + quiet) * cell, y + size - (r + quiet + 1) * cell, cell, cell, stroke=0, fill=1)


CARD_SIZES = {
    "compact": (60 * mm, 42 * mm, 3, 6),  # 18 per A4 sheet
    "large": (92 * mm, 62 * mm, 2, 4),    # 8 per A4 sheet
}
CARD_W, CARD_H = 60 * mm, 42 * mm
COLS, ROWS = 3, 6


def id_cards_pdf(cards: list[Card], title: str = "", size: str = "compact") -> bytes:
    """A4 sheets of cut-out QR ID cards (``compact``: 60×42 mm 3×6, ``large``: 92×62 mm 2×4)."""
    if not cards:
        raise ValueError("nincs kártya: az állattábla üres, vagy minden állat ki van zárva")
    card_w, card_h, cols, rows = CARD_SIZES.get(size, CARD_SIZES["compact"])
    is_compact = card_w < 75 * mm
    pad = (3.5 if is_compact else 5.0) * mm
    max_id_fs = 26 if is_compact else 40
    meta_fs = 8.5 if is_compact else 12.0
    line_step = 9.5 if is_compact else 12.0

    register_fonts()
    buf = io.BytesIO()
    cv = canvas.Canvas(buf, pagesize=A4)
    cv.setTitle(title or "MouseKinetics ID cards")
    pw, ph = A4
    mx = (pw - cols * card_w) / 2
    my = (ph - rows * card_h) / 2
    per_page = cols * rows
    for i, c in enumerate(cards):
        if i and i % per_page == 0:
            cv.showPage()
        k = i % per_page
        col, row = k % cols, k // cols
        x = mx + col * card_w
        y = ph - my - (row + 1) * card_h
        cv.setDash(3, 3)
        cv.setLineWidth(0.4)
        cv.setStrokeColorRGB(0.6, 0.6, 0.6)
        cv.rect(x, y, card_w, card_h, stroke=1, fill=0)
        cv.setDash()
        qr_size = card_h - 2 * pad
        _draw_qr(cv, card_payload(c), x + card_w - pad - qr_size, y + pad, qr_size)
        text_w = card_w - 3 * pad - qr_size
        cv.setFillColorRGB(0, 0, 0)
        id_fs = fit_font_size(c.animal, BOLD, text_w, max_id_fs)
        cv.setFont(BOLD, id_fs)
        cv.drawString(x + pad, y + card_h - pad - id_fs * 0.85, c.animal)
        lines = [(BOLD, c.group), (REG, " · ".join(p for p in (c.test, c.time_label or c.time) if p)), (REG, " · ".join(p for p in (c.round, c.date) if p))]
        ty = y + pad + 1.5 * mm + 2 * line_step
        for font, txt in lines:
            if txt:
                fs = fit_font_size(txt, font, text_w, meta_fs)
                cv.setFont(font, fs)
                cv.drawString(x + pad, ty, txt)
            ty -= line_step
    cv.showPage()
    cv.save()
    return buf.getvalue()


def _esc(t: str) -> str:
    return (t or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def card_svg(c: Card) -> str:
    """On-screen preview of one card (same layout and QR content as the PDF), 92 x 62 units = mm."""
    m = qr_matrix(card_payload(c))
    n = len(m)
    pad, qsize = 5.0, 52.0
    cell = qsize / (n + 4)
    qx, qy = 92 - pad - qsize, pad
    rects = "".join(
        f'<rect x="{qx + (cc + 2) * cell:.3f}" y="{qy + (r + 2) * cell:.3f}" width="{cell + 0.02:.3f}" height="{cell + 0.02:.3f}"/>'
        for r, row in enumerate(m) for cc, dark in enumerate(row) if dark
    )
    meta1 = " · ".join(p for p in (c.test, c.time_label or c.time) if p)
    meta2 = " · ".join(p for p in (c.round, c.date) if p)
    id_size = 14 if len(c.animal) <= 4 else max(7, 14 - (len(c.animal) - 4) * 1.6)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 92 62" role="img" '
        f'aria-label="ID-kártya: {_esc(c.animal)}">'
        '<rect width="92" height="62" rx="1.5" fill="#fff"/>'
        f'<g fill="#000">{rects}</g>'
        f'<text x="{pad}" y="{pad + id_size * 0.8:.2f}" font-family="IBM Plex Sans, sans-serif" font-weight="600" '
        f'font-size="{id_size:.2f}" fill="#000">{_esc(c.animal)}</text>'
        f'<text x="{pad}" y="44" font-family="IBM Plex Sans, sans-serif" font-weight="600" font-size="3.6" fill="#000">{_esc(c.group)}</text>'
        f'<text x="{pad}" y="49.5" font-family="IBM Plex Sans, sans-serif" font-size="3.4" fill="#222">{_esc(meta1)}</text>'
        f'<text x="{pad}" y="55" font-family="IBM Plex Sans, sans-serif" font-size="3.0" fill="#444">{_esc(meta2)}</text>'
        "</svg>"
    )
