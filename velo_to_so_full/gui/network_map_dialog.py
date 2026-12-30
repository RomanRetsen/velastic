# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The network map window: subnets as hubs with their hosts, and the devices
without an agent, around them, or all of it as a table (network_map_table.py).
What is where comes from network_map.py; this file draws it, and searches for
such devices when it opens."""
import time
from dataclasses import dataclass

from PyQt6.QtCore import QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPalette, QPen
from PyQt6.QtSvg import QSvgGenerator
from PyQt6.QtWidgets import (QButtonGroup, QDialog, QFileDialog, QGraphicsScene, QGraphicsView, QHBoxLayout,
                             QInputDialog, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QSplitter,
                             QStackedWidget, QVBoxLayout, QWidget)

import network_map
from gui.network_map_table import MapTable, write_csv
from gui.search import SearchBox, matches
from gui.style import COLORS, bold, colored, mono_font
from gui.tasks import run_in_background
from known_devices import KnownDevicesError, load_known, set_known
from velastic_log import log

OS_COLORS = {"windows": "#4a90d9", "linux": "#d4a017", "darwin": "#9b6dd6"}
OTHER_OS = COLORS["unknown"]
UNKNOWN_DEVICE, KNOWN_DEVICE = COLORS["error"], COLORS["unknown"]
LEGEND = " &nbsp; ".join(
    f'<span style="color:{color}">●</span> {label}' for label, color in
    [("Windows", OS_COLORS["windows"]), ("Linux", OS_COLORS["linux"]), ("macOS", OS_COLORS["darwin"]),
     ("other", OTHER_OS)]) + " &nbsp; ○ offline &nbsp; " + " &nbsp; ".join(
    f'<span style="color:{color}">■</span> {label}' for label, color in
    [("no agent", UNKNOWN_DEVICE), ("no agent, known", KNOWN_DEVICE)])
HOST_RADIUS = 13
NAME_LENGTH = 16
DIMMED = 0.15
NODE = 0  # item data key: ("hub", subnet), ("host", client ID) or ("device", MAC)
SEARCH_DELAY_MS = 250
MAX_PNG_SIDE = 10_000
SCAN_POLL_MS = 3000
SCAN_WAIT = 120  # seconds; clients that answer later show up after Refresh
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


def _device_caption(device) -> tuple:
    ip = device.ips[0] + (f" +{len(device.ips) - 1}" if len(device.ips) > 1 else "")
    return (device.name, ip) if device.known else (ip, device.mac)


def _shorten(name: str) -> str:
    return name if len(name) <= NAME_LENGTH else name[:NAME_LENGTH - 1] + "…"


def build_scene(network, layout, theme: Theme, lit=None) -> QGraphicsScene:
    """`lit` is (subnets, client IDs and MACs) to stand out, or None for all."""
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
        members, devices = network.subnets[subnet], network.devices_in(subnet)
        r = network_map.HUB_RADIUS
        hub = scene.addEllipse(spot.x - r, spot.y - r, 2 * r, 2 * r, QPen(QColor(COLORS["ok"]), 2.5),
                               theme.mix(COLORS["ok"], 0.25))
        hub.setZValue(1)
        hub.setOpacity(strength)
        hub.setData(NODE, node)
        hub.setToolTip("Click to show or hide the hosts")
        hidden = any(c not in layout.hosts for c in members) or any(m not in layout.devices for m in devices)
        count = f"{len(members):,} host{'' if len(members) == 1 else 's'}{' ▸' if hidden else ''}"
        top = spot.y - (24 if devices else 16)
        text(subnet, spot.x, top, 12, theme.text, node, bold=True, strength=strength)
        text(count, spot.x, top + 18, 11, muted, node, strength=strength)
        if devices:
            text(f"{len(devices):,} no agent", spot.x, top + 33, 11, muted, node, strength=strength)

    def links(subnets, spot, strength) -> None:
        several = len(subnets) > 1
        for subnet in subnets:
            hub = layout.hubs[subnet]
            pen = QPen(theme.mix(theme.text.name(), 0.7 if several else 0.3), 2.4 if several else 1.3)
            line = scene.addLine(spot.x, spot.y, hub.x, hub.y, pen)
            line.setOpacity(strength)

    def labels(first, second, spot, node, strength) -> None:
        y = spot.y - HOST_RADIUS - 32 if spot.label_above else spot.y + HOST_RADIUS + 3
        text(_shorten(first), spot.x, y, 12, theme.text, node, strength=strength, plate=True)
        text(second, spot.x, y + 15, 10, muted, node, strength=strength, plate=True)

    for client_id, spot in layout.hosts.items():
        host = network.hosts[client_id]
        strength, node = opacity(1, client_id), ("host", client_id)
        links(host.subnets, spot, strength)
        color = QColor(OS_COLORS.get(host.os, OTHER_OS))
        r = HOST_RADIUS
        dot = scene.addEllipse(spot.x - r, spot.y - r, 2 * r, 2 * r, QPen(color, 2.5),
                               color if host.online else theme.background)
        dot.setZValue(1)
        dot.setOpacity(strength)
        dot.setData(NODE, node)
        dot.setToolTip(host.name)
        labels(host.name, _caption(host), spot, node, strength)

    for mac, spot in layout.devices.items():
        device = network.devices[mac]
        strength, node = opacity(1, mac), ("device", mac)
        links(device.subnets, spot, strength)
        color = QColor(KNOWN_DEVICE if device.known else UNKNOWN_DEVICE)
        r = HOST_RADIUS - 1
        square = scene.addRect(spot.x - r, spot.y - r, 2 * r, 2 * r, QPen(color, 2.5), color)
        square.setZValue(1)
        square.setOpacity(strength)
        square.setData(NODE, node)
        square.setToolTip(f"{device.name or 'Unknown device'}: no Velociraptor agent")
        labels(*_device_caption(device), spot, node, strength)

    if layout.unknown_title:
        title = text("Subnet unknown", 0, layout.unknown_title.y, 14, theme.text, bold=True)
        title.setX(-HOST_RADIUS)
    scene.setSceneRect(scene.itemsBoundingRect().adjusted(-40, -40, 40, 40))
    return scene


class MapView(QGraphicsView):
    """Wheel zooms, dragging pans, and a click without a drag picks a node."""
    node_clicked = pyqtSignal(str, str)  # "hub", "host" or "device" and its key; two "" for the background

    def __init__(self):
        super().__init__()
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self._pressed = None
        self.moved = False  # the user chose a position, so don't fit again unasked

    def fit(self) -> None:
        self.moved = False
        if self.scene():
            self.fitInView(self.scene().sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
            if self.transform().m11() > 1.5:  # a few hosts shouldn't fill the window
                self.resetTransform()
                self.scale(1.5, 1.5)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not self.moved:  # also when the red line above the map comes and goes
            self.fit()

    def wheelEvent(self, event) -> None:
        factor = 1.15 ** (event.angleDelta().y() / 120)
        if 0.02 < self.transform().m11() * factor < 5:
            self.scale(factor, factor)
            self.moved = True
        event.accept()

    def mousePressEvent(self, event) -> None:
        self._pressed = event.position().toPoint() if event.button() == Qt.MouseButton.LeftButton else None
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        pressed, self._pressed = self._pressed, None
        if pressed is None:
            return
        if (event.position().toPoint() - pressed).manhattanLength() > 4:
            self.moved = True
            return
        item = self.itemAt(pressed)
        node = item.data(NODE) if item else None
        self.node_clicked.emit(*(node or ("", "")))


class NetworkMapDialog(QDialog):
    def __init__(self, lookups, known_path: str, parent=None):
        """`lookups` returns the current VeloLookups; its methods are called on
        background threads. `known_path`: the devices the user recognised."""
        super().__init__(parent)
        self.setWindowTitle("Network map")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.resize(1100, 750)
        self._lookups = lookups
        self._known_path = known_path
        self._loading = self._reload = False
        self._selected = ("", "")
        self._scanning = False
        self._scan_hunt = None
        self._scan_started = 0.0
        self._scan_note = ""
        self._scan_timer = QTimer(self)
        self._scan_timer.setSingleShot(True)  # started again by each answer, so checks never pile up
        self._scan_timer.setInterval(SCAN_POLL_MS)
        self._scan_timer.timeout.connect(self._check_scan)
        self.network = None
        self._read_at = 0.0  # when, for the last-seen times
        self.layout_ = None
        self.expanded = set()

        self.search = SearchBox("Hostname, IP, MAC, subnet or: no agent")
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_DELAY_MS)
        self._search_timer.timeout.connect(self._search)
        self.search.textChanged.connect(lambda _text: self._search_timer.start())
        self.map_button, self.table_button = QPushButton("Map"), QPushButton("Table")
        views = QButtonGroup(self)  # one of them is always on
        for button in (self.map_button, self.table_button):
            button.setCheckable(True)
            views.addButton(button)
        self.map_button.setChecked(True)
        self.refresh_button = QPushButton("Refresh")
        self.fit_button = QPushButton("Fit")
        self.scan_button = QPushButton("Search again")
        self.scan_button.setToolTip("Launch a new hunt that asks all clients for their addresses and ARP caches")
        self.export_button = QPushButton("Export…")
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        for button in (self.map_button, self.table_button, self.refresh_button, self.fit_button, self.scan_button,
                       self.export_button):
            button.setAutoDefault(False)
            top.addWidget(button)

        self.notice = bold(colored(QLabel(), "error"))
        self.notice.hide()

        self.view = MapView()
        self.table = MapTable()
        self.pages = QStackedWidget()
        self.pages.addWidget(self.view)
        self.pages.addWidget(self.table)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setFont(mono_font())
        self.details.setPlaceholderText("Click a host or device to see its details.")
        self.known_button = QPushButton()
        self.known_button.setAutoDefault(False)
        self.known_button.hide()
        side = QWidget()
        side_box = QVBoxLayout(side)
        side_box.setContentsMargins(0, 0, 0, 0)
        side_box.addWidget(self.details)
        side_box.addWidget(self.known_button)
        splitter = QSplitter()
        splitter.addWidget(self.pages)
        splitter.addWidget(side)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([820, 280])

        self.status = QLabel()
        self.status.setWordWrap(True)
        bottom = QHBoxLayout()
        bottom.addWidget(self.status, 1)
        self.legend = QLabel(LEGEND)
        bottom.addWidget(self.legend)

        box = QVBoxLayout(self)
        box.addLayout(top)
        box.addWidget(self.notice)
        box.addWidget(splitter, 1)
        box.addLayout(bottom)

        self.table_button.toggled.connect(self._show_table)
        self.refresh_button.clicked.connect(lambda: self.refresh())
        self.fit_button.clicked.connect(lambda: self.view.fit())
        self.scan_button.clicked.connect(lambda: self._start_scan(reuse=False))
        self.scan_button.setEnabled(False)
        self.known_button.clicked.connect(lambda: self._toggle_known())
        self.export_button.clicked.connect(lambda: self._export())
        self.view.node_clicked.connect(self._clicked)
        self.table.node_picked.connect(self._clicked)
        self.export_button.setEnabled(False)

    # ---- loading ---------------------------------------------------------------

    def refresh(self) -> None:
        if self._loading:
            return
        self._loading, self._reload = True, False
        self.refresh_button.setEnabled(False)
        self.status.setText("Loading from Velociraptor…")
        run_in_background(self._lookups().network_map, on_done=self._loaded, on_error=self._failed)

    def _loaded(self, network) -> None:
        self._finished()
        first, known = self.network is None, set(self.network.subnets) if self.network else set()
        # Keep what the user opened or closed; only subnets new to the map get the default.
        self.expanded = ({s for s in self.expanded if s in network.subnets}
                         | {s for s in network_map.default_expanded(network) if s not in known})
        problem = ""
        try:
            network = network_map.with_names(network, load_known(self._known_path))
        except KnownDevicesError as exc:
            problem = f" Known devices: {exc}"
        self.network, self._read_at = network, time.time()
        self.export_button.setEnabled(bool(network.hosts))
        self.status.setText(network_map.summary(network) + self._scan_note + problem)
        self._draw()
        self._show_details()
        if not self.view.moved:
            self.view.fit()
        if first:
            self._start_scan(reuse=True)
        elif self._reload:
            self.refresh()

    def _failed(self, message: str) -> None:
        self._finished()
        self.status.setText(f"Could not load the map: {message}")
        self._reload = False

    def _finished(self) -> None:
        self._loading = False
        self.refresh_button.setEnabled(True)

    # ---- searching for devices ---------------------------------------------------

    def _start_scan(self, reuse: bool) -> None:
        """Launch the hunt, or with `reuse` join one that is still running.
        The map stays usable, and is loaded again when the clients have answered."""
        if self._scanning or self.network is None:
            return
        self._scan_note = ""
        if not any(host.online for host in self.network.hosts.values()):
            self._scan_note = " No client is online to search for hidden endpoints."
            self.status.setText(network_map.summary(self.network) + self._scan_note)
            self.scan_button.setEnabled(True)
            return
        self._scanning, self._scan_started = True, time.monotonic()
        self.scan_button.setEnabled(False)
        self.notice.setText("Searching for hidden endpoints…")
        self.notice.show()
        run_in_background(self._lookups().start_scan, reuse, on_done=self._scan_launched, on_error=self._scan_failed)

    def _scan_launched(self, hunt_id: str) -> None:
        self._scan_hunt = hunt_id
        log.info(f"network map: searching for hidden endpoints with hunt {hunt_id}")
        self._scan_timer.start()

    def _check_scan(self) -> None:
        run_in_background(self._lookups().scan_progress, self._scan_hunt,
                          on_done=self._scan_answered, on_error=self._scan_failed)

    def _scan_answered(self, progress: tuple) -> None:
        finished, pending = progress
        if finished and not pending:
            self._end_scan("")
        elif time.monotonic() - self._scan_started > SCAN_WAIT:
            self._end_scan(" Some online clients haven't answered the search yet; press Refresh later.")
        else:
            if finished:
                self.notice.setText("Searching for hidden endpoints… "
                                    f"{finished} of {finished + pending} online clients have answered")
            self._scan_timer.start()

    def _scan_failed(self, message: str) -> None:
        log.error(f"network map: the search for hidden endpoints failed: {message}")
        self._end_scan(f" The search for hidden endpoints failed: {message}")

    def _end_scan(self, note: str) -> None:
        self._scanning, self._scan_hunt, self._scan_note = False, None, note
        self.notice.hide()
        self.scan_button.setEnabled(True)
        if self._loading:  # it may have read the hunt too early
            self._reload = True
        else:
            self.refresh()

    # ---- drawing ---------------------------------------------------------------

    def _lit(self):
        """(subnets, client IDs and MACs) that match the search, or None without one."""
        query = self.search.text().strip()
        if not query:
            return None
        found = {c: host for c, host in self.network.hosts.items() if matches(query, network_map.search_text(host))}
        found |= {mac: device for mac, device in self.network.devices.items()
                  if matches(query, network_map.device_search_text(device))}
        return {subnet for node in found.values() for subnet in node.subnets}, set(found)

    def _show_table(self, on: bool) -> None:
        self.pages.setCurrentWidget(self.table if on else self.view)
        self.fit_button.setEnabled(not on)
        self.legend.setVisible(not on)

    def _draw(self) -> None:
        """The map and the table: the search dims on one and hides in the other."""
        lit = self._lit()
        self.table.show_rows([row for row in network_map.table_rows(self.network, self._read_at)
                              if lit is None or row.node[1] in lit[1]])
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
            spots = {**self.layout_.hosts, **self.layout_.devices}
            spot = next(spot for key, spot in spots.items() if key in lit[1])
            self.view.centerOn(spot.x, spot.y)
            self.view.moved = True

    def _clicked(self, kind: str, key: str) -> None:
        if self.network is None:
            return
        if kind != "hub":
            self._selected = (kind, key)
            self._show_details()
            return
        self.expanded ^= {key}
        self._draw()
        self.view.centerOn(self.layout_.hubs[key].x, self.layout_.hubs[key].y)
        self.view.moved = True

    # ---- details and known devices -----------------------------------------------

    def _show_details(self) -> None:
        """Of the selected host or device; without one, the unknown devices."""
        kind, key = self._selected
        device = self.network.devices.get(key) if kind == "device" else None
        if device:
            text = network_map.device_details(device, self.network)
            self.known_button.setText("Forget this device" if device.known else "Mark as known…")
        elif kind == "host" and key in self.network.hosts:
            text = network_map.details(self.network.hosts[key])
        else:
            self._selected = ("", "")
            text = network_map.unknown_devices(self.network)
        self.known_button.setVisible(device is not None)
        self.details.setPlainText(text)

    def _toggle_known(self) -> None:
        mac = self._selected[1]
        name = None
        if not self.network.devices[mac].known:
            name, accepted = QInputDialog.getText(self, "Mark as known", f"What is {mac}?")
            name = name.strip()
            if not accepted or not name:
                return
        try:
            names = set_known(self._known_path, mac, name)
        except (KnownDevicesError, OSError) as exc:
            QMessageBox.warning(self, "Not saved", str(exc))
            return
        self.network = network_map.with_names(self.network, names)
        self.status.setText(network_map.summary(self.network) + self._scan_note)
        self._draw()
        self._show_details()

    # ---- export ----------------------------------------------------------------

    def _export(self) -> None:
        """The table as CSV or the map as a picture, whichever is shown."""
        table = self.table_button.isChecked()
        path, chosen = QFileDialog.getSaveFileName(
            self, "Export (the file contains hostnames and internal IP addresses)",
            "network-map.csv" if table else "network-map.svg",
            "CSV (*.csv)" if table else "SVG (*.svg);;PNG (*.png)")
        if not path:
            return
        if not path.lower().endswith((".csv",) if table else (".svg", ".png")):
            path += ".csv" if table else ".png" if "png" in chosen else ".svg"
        try:
            if table:
                write_csv(path, self.table.shown_rows())
            else:
                self.export_to(path)
        except OSError as exc:
            QMessageBox.warning(self, "Not exported", str(exc))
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
