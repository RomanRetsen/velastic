# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The symbols on the network map, as outlines around (0, 0)."""
from PyQt6.QtCore import QPointF, QRectF
from PyQt6.QtGui import QPainterPath


def _lines(size: float, *lines) -> QPainterPath:
    """Each line is a list of points; a size of 1 reaches the edge."""
    path = QPainterPath()
    for first, *rest in lines:
        path.moveTo(first[0] * size, first[1] * size)
        for x, y in rest:
            path.lineTo(x * size, y * size)
    return path


def _router(size: float) -> QPainterPath:
    """Arrows in all four directions."""
    a, b = 1.0, 0.65
    return _lines(size, [(-a, 0), (a, 0)], [(0, -a), (0, a)],
                  [(b, -0.35), (a, 0), (b, 0.35)], [(-b, -0.35), (-a, 0), (-b, 0.35)],
                  [(-0.35, b), (0, a), (0.35, b)], [(-0.35, -b), (0, -a), (0.35, -b)])


def _switch(size: float) -> QPainterPath:
    """One arrow each way."""
    return _lines(size, [(-0.9, -0.4), (0.9, -0.4)], [(0.5, -0.8), (0.9, -0.4), (0.5, 0)],
                  [(0.9, 0.5), (-0.9, 0.5)], [(-0.5, 0.1), (-0.9, 0.5), (-0.5, 0.9)])


def _firewall(size: float) -> QPainterPath:
    """A brick wall."""
    path = _lines(size, [(-0.9, -0.27), (0.9, -0.27)], [(-0.9, 0.27), (0.9, 0.27)], [(0, -0.8), (0, -0.27)],
                  [(-0.45, -0.27), (-0.45, 0.27)], [(0.45, -0.27), (0.45, 0.27)], [(0, 0.27), (0, 0.8)])
    path.addRect(QRectF(-0.9 * size, -0.8 * size, 1.8 * size, 1.6 * size))
    return path


def _internet(size: float) -> QPainterPath:
    """A cloud."""
    path = QPainterPath()
    for x, y, r in ((-0.5, 0.2, 0.42), (0.55, 0.22, 0.4), (0, -0.15, 0.55), (0, 0.3, 0.32)):
        part = QPainterPath()
        part.addEllipse(QPointF(x * size, y * size), r * size, r * size)
        path = path.united(part)
    return path


SYMBOL_PATHS = {"router": _router, "switch": _switch, "firewall": _firewall, "internet": _internet}
