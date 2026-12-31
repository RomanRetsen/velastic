# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Colours and small widget helpers shared by the GUI. The colours are
mid-tones that read on both light and dark palettes."""
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPen, QPixmap, QPolygonF

COLORS = {
    "ok": "#3fa96b", "exported": "#3fa96b", "success": "#3fa96b",
    "warning": "#d4a017", "retrying": "#d4a017",
    "mismatch": "#9b6dd6",
    "skipped": "#4a90d9",
    "error": "#e05252", "failed": "#e05252",
    "unknown": "#8a8f98", "pending": "#8a8f98",
}


def dot_pixmap(color: str, size: int = 12) -> QPixmap:
    """A filled circle, drawn at 2x so it stays crisp on HiDPI screens."""
    ratio = 2
    pixmap = QPixmap(size * ratio, size * ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(ratio, ratio, (size - 2) * ratio, (size - 2) * ratio)
    painter.end()
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def dot_icon(color: str, size: int = 12) -> QIcon:
    return QIcon(dot_pixmap(color, size))


def _drawn_icon(draw) -> QIcon:
    """`draw(painter)` fills a 16 x 16 square; sharp up to four times that size."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(4, 4)
    painter.setPen(Qt.PenStyle.NoPen)
    draw(painter)
    painter.end()
    return QIcon(pixmap)


def person_icon() -> QIcon:
    """Head and shoulders."""
    def draw(painter):
        painter.setBrush(QColor(COLORS["skipped"]))
        painter.drawEllipse(QPointF(8, 4.5), 3.5, 3.5)
        painter.drawChord(QRectF(1.5, 9, 13, 13), 0, 180 * 16)

    return _drawn_icon(draw)


def preset_icon() -> QIcon:
    """A list with a play triangle: a set that is launched together."""
    def draw(painter):
        painter.setBrush(QColor(COLORS["warning"]))
        for y, width in ((1.5, 14), (6.5, 6.5), (11.5, 6.5)):
            painter.drawRoundedRect(QRectF(1, y, width, 3), 1, 1)
        painter.setBrush(QColor(COLORS["ok"]))
        painter.drawPolygon(QPolygonF([QPointF(9, 6), QPointF(15.5, 10.5), QPointF(9, 15)]))

    return _drawn_icon(draw)


def magnifier_icon() -> QIcon:
    """A magnifying glass, for detection."""
    def draw(painter):
        painter.setPen(QPen(QColor(COLORS["warning"]), 3, cap=Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(10.5, 10.5), QPointF(14, 14))
        glass = QColor(COLORS["skipped"])
        painter.setPen(QPen(glass, 2))
        glass.setAlpha(60)
        painter.setBrush(glass)
        painter.drawEllipse(QPointF(6.5, 6.5), 5, 5)

    return _drawn_icon(draw)


def mono_font() -> QFont:
    return QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)


def bold(widget):
    font = widget.font()
    font.setBold(True)
    widget.setFont(font)
    return widget


def muted(widget):
    """Secondary text: the palette's placeholder colour."""
    palette = widget.palette()
    palette.setColor(QPalette.ColorRole.WindowText, palette.color(QPalette.ColorRole.PlaceholderText))
    widget.setPalette(palette)
    return widget


def colored(widget, kind: str):
    """Text in one of COLORS ("error", "warning", "success", ...)."""
    palette = widget.palette()
    palette.setColor(QPalette.ColorRole.WindowText, QColor(COLORS[kind]))
    widget.setPalette(palette)
    return widget
