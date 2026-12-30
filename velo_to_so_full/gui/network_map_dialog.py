# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The network map window: subnets as hubs with their hosts around them. What
is where comes from network_map.py; this file only draws it."""
from dataclasses import dataclass

from PyQt6.QtCore import QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPalette, QPen
from PyQt6.QtSvg import QSvgGenerator
from PyQt6.QtWidgets import (QDialog, QFileDialog, QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QMessageBox,
                             QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout)

import network_map
from gui.search import SearchBox, matches
from gui.style import COLORS, mono_font
from gui.tasks import run_in_background

OS_COLORS = {"windows": "#4a90d9", "linux": "#d4a017", "darwin": "#9b6dd6"}
OTHER_OS = COLORS["unknown"]
LEGEND = " &nbsp; ".join(
    f'<span style="color:{color}">●</span> {label}' for label, color in
    [("Windows", OS_COLORS["windows"]), ("Linux", OS_COLORS["linux"]), ("macOS", OS_COLORS["darwin"]),
     ("other", OTHER_OS)]) + " &nbsp; ○ offline"
HOST_RADIUS = 13
NAME_LENGTH = 16
DIMMED = 0.15
NODE = 0  # item data key: ("hub", subnet) or ("host", client ID)
SEARCH_DELAY_MS = 250
MAX_PNG_SIDE = 10_000
FONT = "sans-serif"  # named, or an SVG opened elsewhere falls back to a serif font


@dataclass(frozen=True)
class Theme:
    background: QColor
    text: QColor

    def mix(self, color: str, amount: float) -> QColor:
        """`color` over the background; opaque, so links don't show through."""
        top, base = QColor(color), self.background
        return QColor(*(round(t * amount + b * (1 - amount)) for t, b in
                        zip(top.getRgb()[:3], base.getRgb()[:3])))


LIGHT = Theme(QColor("#ffffff"), QColor("#202329"))  # for exported files


def _caption(host) -> str:
    """The second line of a host's label."""
    drawn = [a.ip for a in host.addresses if a.subnet]
    if not drawn:
        return host.last_ip or host.unknown_reason
    return drawn[0] if len(drawn) == 1 else f"{len(drawn)} addresses"


def build_scene(network, layout, theme: Theme, lit=None) -> QGraphicsScene:
    """`lit` is (subnets, client IDs) to stand out, or None for all."""
    scene = QGraphicsScene()
    scene.setBackgroundBrush(theme.background)
    muted = theme.mix(theme.text.name(), 0.6)

    def opacity(kind: int, key: str) -> float:
        return 1.0 if lit is None or key in lit[kind] else DIMMED

    def text(value, x, y, size, color, node=None, bold=False, strength=1.0, plate=False):
        font = QFont(FONT)
        font.setPixelSize(size)
        font.setBold(bold)
        item = scene.addSimpleText(value, font)
        item.setBrush(color)
        item.setPos(x - item.boundingRect().width() / 2, y)
        item.setZValue(2)
        item.setOpacity(strength)
        item.setData(NODE, node)
        if plate:  # links to hosts further out may pass behind the text
            back = scene.addRect(item.sceneBoundingRect(), QPen(Qt.PenStyle.NoPen), theme.background)
            back.setZValue(1.5)
            back.setOpacity(strength)
            back.setData(NODE, node)
        return item

    for subnet, spot in layout.hubs.items():
        strength, node = opacity(0, subnet), ("hub", subnet)
        members = network.subnets[subnet]
        r = network_map.HUB_RADIUS
        hub = scene.addEllipse(spot.x - r, spot.y - r, 2 * r, 2 * r, QPen(QColor(COLORS["ok"]), 2.5),
                               theme.mix(COLORS["ok"], 0.25))
        hub.setZValue(1)
        hub.setOpacity(strength)
        hub.setData(NODE, node)
        hub.setToolTip("Click to show or hide the hosts")
        hidden = sum(client_id not in layout.hosts for client_id in members)
        count = f"{len(members):,} host{'' if len(members) == 1 else 's'}{' ▸' if hidden else ''}"
        text(subnet, spot.x, spot.y - 16, 12, theme.text, node, bold=True, strength=strength)
        text(count, spot.x, spot.y + 2, 11, muted, node, strength=strength)

    for client_id, spot in layout.hosts.items():
        host = network.hosts[client_id]
        strength, node = opacity(1, client_id), ("host", client_id)
        several = len(host.subnets) > 1
        for subnet in host.subnets:
            hub = layout.hubs[subnet]
            pen = QPen(theme.mix(theme.text.name(), 0.7 if several else 0.3), 2.4 if several else 1.3)
            line = scene.addLine(spot.x, spot.y, hub.x, hub.y, pen)
            line.setOpacity(strength)
        color = QColor(OS_COLORS.get(host.os, OTHER_OS))
        r = HOST_RADIUS
        dot = scene.addEllipse(spot.x - r, spot.y - r, 2 * r, 2 * r, QPen(color, 2.5),
                               color if host.online else theme.background)
        dot.setZValue(1)
        dot.setOpacity(strength)
        dot.setData(NODE, node)
        dot.setToolTip(host.name)
        name = host.name if len(host.name) <= NAME_LENGTH else host.name[:NAME_LENGTH - 1] + "…"
        y = spot.y - r - 32 if spot.label_above else spot.y + r + 3
        text(name, spot.x, y, 12, theme.text, node, strength=strength, plate=True)
        text(_caption(host), spot.x, y + 15, 10, muted, node, strength=strength, plate=True)

    if layout.unknown_title:
        title = text("Subnet unknown", 0, layout.unknown_title.y, 14, theme.text, bold=True)
        title.setX(-HOST_RADIUS)
    scene.setSceneRect(scene.itemsBoundingRect().adjusted(-40, -40, 40, 40))
    return scene


class MapView(QGraphicsView):
    """Wheel zooms, dragging pans, and a click without a drag picks a node."""
    node_clicked = pyqtSignal(str, str)  # "hub" or "host", and its key

    def __init__(self):
        super().__init__()
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self._pressed = None

    def fit(self) -> None:
        if self.scene():
            self.fitInView(self.scene().sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
            if self.transform().m11() > 1.5:  # a few hosts shouldn't fill the window
                self.resetTransform()
                self.scale(1.5, 1.5)

    def wheelEvent(self, event) -> None:
        factor = 1.15 ** (event.angleDelta().y() / 120)
        if 0.02 < self.transform().m11() * factor < 5:
            self.scale(factor, factor)
        event.accept()

    def mousePressEvent(self, event) -> None:
        self._pressed = event.position().toPoint() if event.button() == Qt.MouseButton.LeftButton else None
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        pressed, self._pressed = self._pressed, None
        if pressed is None or (event.position().toPoint() - pressed).manhattanLength() > 4:
            return
        item = self.itemAt(pressed)
        node = item.data(NODE) if item else None
        if node:
            self.node_clicked.emit(*node)


class NetworkMapDialog(QDialog):
    collect_requested = pyqtSignal()

    def __init__(self, load, parent=None):
        """`load` returns a NetworkMap; it is called on a background thread."""
        super().__init__(parent)
        self.setWindowTitle("Network map")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.resize(1100, 750)
        self._load = load
        self._loading = False
        self.network = None
        self.layout_ = None
        self.expanded = set()

        self.search = SearchBox("Hostname, IP or subnet")
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_DELAY_MS)
        self._search_timer.timeout.connect(self._search)
        self.search.textChanged.connect(lambda _text: self._search_timer.start())
        self.refresh_button = QPushButton("Refresh")
        self.fit_button = QPushButton("Fit")
        self.collect_button = QPushButton("Collect interfaces…")
        self.collect_button.setToolTip("Launch a hunt that asks clients for their addresses")
        self.export_button = QPushButton("Export…")
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        for button in (self.refresh_button, self.fit_button, self.collect_button, self.export_button):
            button.setAutoDefault(False)
            top.addWidget(button)

        self.view = MapView()
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setFont(mono_font())
        self.details.setPlaceholderText("Click a host to see its details.")
        splitter = QSplitter()
        splitter.addWidget(self.view)
        splitter.addWidget(self.details)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([820, 280])

        self.status = QLabel()
        self.status.setWordWrap(True)
        bottom = QHBoxLayout()
        bottom.addWidget(self.status, 1)
        bottom.addWidget(QLabel(LEGEND))

        box = QVBoxLayout(self)
        box.addLayout(top)
        box.addWidget(splitter, 1)
        box.addLayout(bottom)

        self.refresh_button.clicked.connect(lambda: self.refresh())
        self.fit_button.clicked.connect(lambda: self.view.fit())
        self.collect_button.clicked.connect(lambda: self.collect_requested.emit())
        self.export_button.clicked.connect(lambda: self._export())
        self.view.node_clicked.connect(self._clicked)
        self.export_button.setEnabled(False)

    # ---- loading ---------------------------------------------------------------

    def refresh(self) -> None:
        if self._loading:
            return
        self._loading = True
        self.refresh_button.setEnabled(False)
        self.status.setText("Loading from Velociraptor…")
        run_in_background(self._load, on_done=self._loaded, on_error=self._failed)

    def _loaded(self, network) -> None:
        self._finished()
        first, known = self.network is None, set(self.network.subnets) if self.network else set()
        # Keep what the user opened or closed; only subnets new to the map get the default.
        self.expanded = ({s for s in self.expanded if s in network.subnets}
                         | {s for s in network_map.default_expanded(network) if s not in known})
        self.network = network
        self.export_button.setEnabled(bool(network.hosts))
        self.status.setText(network_map.summary(network))
        self.details.clear()
        self._draw()
        if first:
            self.view.fit()

    def _failed(self, message: str) -> None:
        self._finished()
        self.status.setText(f"Could not load the map: {message}")

    def _finished(self) -> None:
        self._loading = False
        self.refresh_button.setEnabled(True)

    # ---- drawing ---------------------------------------------------------------

    def _lit(self):
        """(subnets, client IDs) that match the search, or None without one."""
        query = self.search.text().strip()
        if not query:
            return None
        hosts = {c for c, host in self.network.hosts.items() if matches(query, network_map.search_text(host))}
        return {s for c in hosts for s in self.network.hosts[c].subnets}, hosts

    def _draw(self) -> None:
        lit = self._lit()
        self.layout_ = network_map.layout(self.network, self.expanded | (lit[0] if lit else set()))
        palette = self.palette()
        theme = Theme(palette.color(QPalette.ColorRole.Base), palette.color(QPalette.ColorRole.Text))
        scene = build_scene(self.network, self.layout_, theme, lit)
        scene.setParent(self.view)  # the view doesn't own its scene
        old = self.view.scene()
        self.view.setScene(scene)
        if old:
            old.deleteLater()

    def _search(self) -> None:
        if self.network is None:
            return
        self._draw()
        lit = self._lit()
        if lit and lit[1]:
            spot = self.layout_.hosts[next(c for c in self.network.hosts if c in lit[1])]
            self.view.centerOn(spot.x, spot.y)

    def _clicked(self, kind: str, key: str) -> None:
        if kind == "host":
            self.details.setPlainText(network_map.details(self.network.hosts[key]))
            return
        self.expanded ^= {key}
        self._draw()
        self.view.centerOn(self.layout_.hubs[key].x, self.layout_.hubs[key].y)

    # ---- export ----------------------------------------------------------------

    def _export(self) -> None:
        path, chosen = QFileDialog.getSaveFileName(
            self, "Export the map (it contains hostnames and internal IP addresses)", "network-map.svg",
            "SVG (*.svg);;PNG (*.png)")
        if not path:
            return
        if not path.lower().endswith((".svg", ".png")):
            path += ".png" if "png" in chosen else ".svg"
        try:
            self.export_to(path)
        except OSError as exc:
            QMessageBox.warning(self, "Map not exported", str(exc))
        else:
            self.status.setText(f"Exported to {path}")

    def export_to(self, path: str) -> None:
        """The map as shown (open subnets, search), on a light background."""
        scene = build_scene(self.network, self.layout_, LIGHT, self._lit())
        area = scene.sceneRect()
        legend = scene.addText("")
        legend.setFont(QFont(FONT))
        legend.setDefaultTextColor(LIGHT.text)
        legend.setHtml(LEGEND)
        legend.setPos(area.left() + 40, area.top() - 10)
        area.setTop(area.top() - 30)
        if path.lower().endswith(".svg"):
            target = QSvgGenerator()
            target.setFileName(path)
            target.setSize(area.size().toSize())
            target.setViewBox(QRectF(0, 0, area.width(), area.height()))
            target.setTitle("Network map")
        else:
            scale = min(2.0, MAX_PNG_SIDE / max(area.width(), area.height()))
            target = QImage(QSize(round(area.width() * scale), round(area.height() * scale)),
                            QImage.Format.Format_RGB32)
            target.fill(LIGHT.background)
        painter = QPainter()
        if not painter.begin(target):
            raise OSError(f"cannot write {path}")
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        scene.render(painter, QRectF(painter.viewport()) if isinstance(target, QImage)
                     else QRectF(0, 0, area.width(), area.height()), area)
        painter.end()
        if isinstance(target, QImage) and not target.save(path):
            raise OSError(f"cannot write {path}")
