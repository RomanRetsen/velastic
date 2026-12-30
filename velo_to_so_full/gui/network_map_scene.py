# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Draws the network map: what is where comes from network_map.py."""
from dataclasses import dataclass

from PyQt6.QtCore import QLineF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QGraphicsScene, QGraphicsView

import network_map
from gui.style import COLORS
from map_layout import UNKNOWN, home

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
# Item data keys
NODE = 0  # ("hub", subnet), ("host", client ID) or ("device", MAC)
HOME = 1  # of a host's or device's items: the subnet that takes it along
ENDS = 2  # of a link: (kind, key, home) of the host or device, and of the subnet
CLICK_DISTANCE = 4  # pixels; further is a drag
PAN_ROOM = 100_000  # around the map, so that it can always be panned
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

    def text(value, x, y, size, color, node=None, place=None, bold=False, strength=1.0, plate=False):
        font = QFont(FONT)
        font.setPixelSize(size)
        font.setBold(bold)
        item = scene.addSimpleText(value, font)
        item.setBrush(color)
        item.setPos(x - item.boundingRect().width() / 2, y)
        item.setZValue(2)
        item.setOpacity(strength)
        item.setData(NODE, node)
        item.setData(HOME, place)
        if plate:  # links to hosts further out may pass behind the text
            back = scene.addRect(item.sceneBoundingRect(), QPen(Qt.PenStyle.NoPen), theme.background)
            back.setZValue(1.5)
            back.setOpacity(strength)
            back.setData(NODE, node)
            back.setData(HOME, place)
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
        hub.setToolTip("Click to show or hide the hosts, drag to move them all")
        hidden = any(c not in layout.hosts for c in members) or any(m not in layout.devices for m in devices)
        count = f"{len(members):,} host{'' if len(members) == 1 else 's'}{' ▸' if hidden else ''}"
        top = spot.y - (24 if devices else 16)
        text(subnet, spot.x, top, 12, theme.text, node, bold=True, strength=strength)
        text(count, spot.x, top + 18, 11, muted, node, strength=strength)
        if devices:
            text(f"{len(devices):,} no agent", spot.x, top + 33, 11, muted, node, strength=strength)

    def links(subnets, spot, node, strength) -> None:
        several = len(subnets) > 1
        for subnet in subnets:
            hub = layout.hubs[subnet]
            pen = QPen(theme.mix(theme.text.name(), 0.7 if several else 0.3), 2.4 if several else 1.3)
            line = scene.addLine(spot.x, spot.y, hub.x, hub.y, pen)
            line.setOpacity(strength)
            line.setData(ENDS, ((*node, subnets[0]), ("hub", subnet, None)))

    def labels(first, second, spot, node, place, strength) -> None:
        y = spot.y - HOST_RADIUS - 32 if spot.label_above else spot.y + HOST_RADIUS + 3
        text(_shorten(first), spot.x, y, 12, theme.text, node, place, strength=strength, plate=True)
        text(second, spot.x, y + 15, 10, muted, node, place, strength=strength, plate=True)

    for client_id, spot in layout.hosts.items():
        host = network.hosts[client_id]
        strength, node, place = opacity(1, client_id), ("host", client_id), home(network, client_id)
        links(host.subnets, spot, node, strength)
        color = QColor(OS_COLORS.get(host.os, OTHER_OS))
        r = HOST_RADIUS
        dot = scene.addEllipse(spot.x - r, spot.y - r, 2 * r, 2 * r, QPen(color, 2.5),
                               color if host.online else theme.background)
        dot.setZValue(1)
        dot.setOpacity(strength)
        dot.setData(NODE, node)
        dot.setData(HOME, place)
        dot.setToolTip(host.name)
        labels(host.name, _caption(host), spot, node, place, strength)

    for mac, spot in layout.devices.items():
        device = network.devices[mac]
        strength, node, place = opacity(1, mac), ("device", mac), home(network, mac)
        links(device.subnets, spot, node, strength)
        color = QColor(KNOWN_DEVICE if device.known else UNKNOWN_DEVICE)
        r = HOST_RADIUS - 1
        square = scene.addRect(spot.x - r, spot.y - r, 2 * r, 2 * r, QPen(color, 2.5), color)
        square.setZValue(1)
        square.setOpacity(strength)
        square.setData(NODE, node)
        square.setData(HOME, place)
        square.setToolTip(f"{device.name or 'Unknown device'}: no Velociraptor agent")
        labels(*_device_caption(device), spot, node, place, strength)

    if layout.unknown_title:
        spot = layout.unknown_title
        title = text("Subnet unknown", spot.x, spot.y, 14, theme.text, ("hub", UNKNOWN), bold=True)
        title.setX(spot.x - HOST_RADIUS)
        title.setToolTip("Drag to move these hosts")
    scene.setSceneRect(scene.itemsBoundingRect().adjusted(-40, -40, 40, 40))
    return scene


class MapView(QGraphicsView):
    """Wheel zooms, dragging the background pans, dragging a node moves it, and
    a click without a drag picks a node."""
    node_clicked = pyqtSignal(str, str)  # "hub", "host" or "device" and its key; two "" for the background
    node_moved = pyqtSignal(str, float, float)  # its key, and how far

    def __init__(self):
        super().__init__()
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        # There is room to pan around the map (PAN_ROOM), so they would say nothing.
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._pressed = None
        self._node = None      # the node under the mouse when it was pressed
        self._grabbed = None   # scene position of that press
        self._dragged = []     # [(function to move an item, its start)] during a drag
        self.dragging = False
        self.moved = False  # the user chose a position, so don't fit again unasked

    def show_scene(self, scene) -> None:
        """Replace the scene and stay at the same place."""
        x, y, old = self.horizontalScrollBar().value(), self.verticalScrollBar().value(), self.scene()
        scene.setParent(self)  # the view doesn't own its scene
        self.setScene(scene)
        self.setSceneRect(scene.sceneRect().adjusted(-PAN_ROOM, -PAN_ROOM, PAN_ROOM, PAN_ROOM))
        self.horizontalScrollBar().setValue(x)
        self.verticalScrollBar().setValue(y)
        if old:
            old.deleteLater()

    def follow(self, dx: float, dy: float) -> None:
        """Scroll by a distance on the map, to keep something that jumped in place."""
        scale = self.transform().m11()
        self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + round(dx * scale))
        self.verticalScrollBar().setValue(self.verticalScrollBar().value() + round(dy * scale))

    def fit(self) -> None:
        self.moved = False
        if self.scene():
            self.fitInView(self.scene().sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
            if self.transform().m11() > 1.5:  # a few hosts shouldn't fill the window
                self.resetTransform()
                self.scale(1.5, 1.5)
                self.centerOn(self.scene().sceneRect().center())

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
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        self._pressed = event.position().toPoint()
        self._grabbed = self.mapToScene(self._pressed)
        item = self.itemAt(self._pressed)
        self._node = item.data(NODE) if item else None
        if self._node is None:
            super().mousePressEvent(event)  # pans

    def mouseMoveEvent(self, event) -> None:
        if self._node is None:
            super().mouseMoveEvent(event)
        elif self._pressed is not None:
            self._drag_to(event.position().toPoint())

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._pressed is None:
            super().mouseReleaseEvent(event)
            return
        position, node = event.position().toPoint(), self._node
        if node is None:
            super().mouseReleaseEvent(event)
            if (position - self._pressed).manhattanLength() > CLICK_DISTANCE:
                self.moved = True
            else:
                self.node_clicked.emit("", "")
        else:
            self._drag_to(position)
        dragged, self.dragging = self.dragging, False
        self._pressed, self._node, self._dragged = None, None, []
        if dragged:
            self.moved = True
            way = self.mapToScene(position) - self._grabbed
            self.node_moved.emit(node[1], way.x(), way.y())
        elif node:
            self.node_clicked.emit(*node)

    def _drag_to(self, position) -> None:
        if not self.dragging:
            if (position - self._pressed).manhattanLength() <= CLICK_DISTANCE:
                return
            self.dragging, self._dragged = True, self._movers(*self._node)
        way = self.mapToScene(position) - self._grabbed
        for move, start in self._dragged:
            move(start, way)

    def _movers(self, kind: str, key: str) -> list:
        """What moves with a node: its items, a subnet's hosts, and the links' ends."""
        def goes(node) -> bool:
            return node[1] == key or (kind == "hub" and node[2] == key)

        def shift(item):
            return lambda start, way: item.setPos(start + way)

        def stretch(item, first, second):
            return lambda line, way: item.setLine(QLineF(line.p1() + way if first else line.p1(),
                                                         line.p2() + way if second else line.p2()))
        movers = []
        for item in self.scene().items():
            ends, node = item.data(ENDS), item.data(NODE)
            if ends:
                first, second = goes(ends[0]), goes(ends[1])
                if first or second:
                    movers.append((stretch(item, first, second), item.line()))
            elif node and goes((*node, item.data(HOME))):
                movers.append((shift(item), item.pos()))
        return movers
