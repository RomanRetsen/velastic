# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Colours and small widget helpers shared by the GUI. The colours are
mid-tones that read on both light and dark palettes."""
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPixmap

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
