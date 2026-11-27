"""The app and tray icons, drawn in code: sound bars turning into lines of text."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QLinearGradient, QPainter, QPixmap

RESOURCES = Path(__file__).resolve().parents[1] / "resources"
_BARS = (0.30, 0.62, 0.44, 0.80, 0.52)  # waveform bar heights, as a share of the glyph height


def _draw_glyph(p: QPainter, box: QRectF, colour: QColor, text_colour: QColor) -> None:
    """Five waveform bars on the left, three transcript lines on the right."""
    w, h = box.width(), box.height()
    bar_w = w * 0.075
    gap = w * 0.045
    x = box.left()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(colour)
    for share in _BARS:
        bh = h * share
        p.drawRoundedRect(QRectF(x, box.center().y() - bh / 2, bar_w, bh), bar_w / 2, bar_w / 2)
        x += bar_w + gap
    p.setBrush(text_colour)
    line_h = h * 0.11
    lx = x + gap * 0.6
    widths = (box.right() - lx, (box.right() - lx) * 0.75, (box.right() - lx) * 0.9)
    for i, lw in enumerate(widths):
        y = box.center().y() - line_h * 2.2 + i * line_h * 1.75
        p.drawRoundedRect(QRectF(lx, y, lw, line_h), line_h / 2, line_h / 2)


def render_app_icon(size: int) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    margin = size * 0.08  # macOS icon grid leaves a margin around the tile
    tile = QRectF(margin, margin, size - 2 * margin, size - 2 * margin)
    gradient = QLinearGradient(tile.topLeft(), tile.bottomRight())
    gradient.setColorAt(0, QColor("#2563EB"))
    gradient.setColorAt(1, QColor("#0F3A8A"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(gradient)
    radius = tile.width() * 0.225
    p.drawRoundedRect(tile, radius, radius)
    inner = tile.adjusted(tile.width() * 0.18, tile.height() * 0.22, -tile.width() * 0.16, -tile.height() * 0.22)
    _draw_glyph(p, inner, QColor("white"), QColor(255, 255, 255, 200))
    p.end()
    return image


def app_icon() -> QIcon:
    png = RESOURCES / "icon.png"
    if png.exists():
        return QIcon(str(png))
    return QIcon(QPixmap.fromImage(render_app_icon(256)))


def tray_icon(running: bool) -> QIcon:
    """macOS: a black template image the menu bar tints. Windows: the colour icon,
    with a green dot while running."""
    if sys.platform == "darwin":
        icon = QIcon()
        for size in (18, 36):
            image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            p = QPainter(image)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            black = QColor(0, 0, 0, 255 if running else 150)
            _draw_glyph(p, QRectF(size * 0.06, size * 0.12, size * 0.88, size * 0.76), black, black)
            p.end()
            icon.addPixmap(QPixmap.fromImage(image))
        icon.setIsMask(True)
        return icon
    image = render_app_icon(64)
    if running:
        p = QPainter(image)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QColor("white"))
        p.setBrush(QColor("#22C55E"))
        p.drawEllipse(QRectF(36, 36, 26, 26))
        p.end()
    return QIcon(QPixmap.fromImage(image))
