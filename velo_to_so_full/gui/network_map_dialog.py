# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The network map window: subnets as hubs with their hosts, and the devices
without an agent, around them, what the user drew, or the reported data as a table (network_map_table.py).
What is where comes from network_map.py, and network_map_scene.py draws it.
The window searches for such devices when it opens."""
import time
from dataclasses import replace

from PyQt6.QtCore import QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import QFont, QImage, QKeySequence, QPainter, QPalette, QShortcut
from PyQt6.QtSvg import QSvgGenerator
from PyQt6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
                             QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QStackedWidget,
                             QVBoxLayout, QWidget)

import map_layout
import network_map
from gui.network_map_scene import FONT, LIGHT, MapView, Theme, build_scene, legend
from gui.network_map_table import MapTable, write_csv
from gui.search import SearchBox, matches
from gui.style import bold, colored, mono_font
from gui.tasks import run_in_background
from known_devices import KnownDevicesError, load_known, set_known
from map_layout import KINDS, SYMBOLS, MapLayoutError, SavedLayout, load_layout, moved, place, save_layout
from velastic_log import log

SEARCH_DELAY_MS = 250
MAX_PNG_SIDE = 10_000
SCAN_POLL_MS = 3000
SCAN_WAIT = 120  # seconds; clients that answer later show up after Refresh


class NetworkMapDialog(QDialog):
    def __init__(self, lookups, known_path: str, layout_path: str, parent=None):
        """`lookups` returns the current VeloLookups; its methods are called on
        background threads. `known_path`: the devices the user recognised;
        `layout_path`: where the user put things."""
        super().__init__(parent)
        self.setWindowTitle("Self-generated network map")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.resize(1100, 750)
        self._lookups = lookups
        self._known_path = known_path
        self._layout_path = layout_path
        self._saved = SavedLayout()
        self._problem = ""  # with a file, for the status line
        self._hidden = 0    # drawn lines without both ends on the map
        self._line_from = None  # the line tool's first end
        self._late = None  # a map that arrived during a drag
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
        self.reset_button = QPushButton("Reset layout")
        self.reset_button.setToolTip("Forget where you put things and arrange the map automatically")
        self.draw_button = QPushButton("Draw")
        self.draw_button.setCheckable(True)
        self.draw_button.setToolTip("Add routers, switches, notes and lines by hand")
        self.scan_button = QPushButton("Search again")
        self.scan_button.setToolTip("Launch a new hunt that asks all clients for their addresses and ARP caches")
        self.export_button = QPushButton("Export…")
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        for button in (self.map_button, self.table_button, self.refresh_button, self.fit_button, self.reset_button,
                       self.draw_button, self.scan_button, self.export_button):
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
        self._build_draw_panel()
        splitter = QSplitter()
        splitter.addWidget(self.pages)
        splitter.addWidget(side)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([820, 280])

        self.status = QLabel()
        self.status.setWordWrap(True)
        bottom = QHBoxLayout()
        bottom.addWidget(self.status, 1)
        self.legend = QLabel(legend(self._saved))
        bottom.addWidget(self.legend)

        box = QVBoxLayout(self)
        box.addLayout(top)
        box.addWidget(self.notice)
        middle = QHBoxLayout()
        middle.addWidget(self.draw_panel)
        middle.addWidget(splitter, 1)
        box.addLayout(middle, 1)
        box.addLayout(bottom)

        self.table_button.toggled.connect(self._show_table)
        self.refresh_button.clicked.connect(lambda: self.refresh())
        self.fit_button.clicked.connect(lambda: self.view.fit())
        self.reset_button.clicked.connect(lambda: self._reset_layout())
        self.reset_button.setEnabled(False)
        self.scan_button.clicked.connect(lambda: self._start_scan(reuse=False))
        self.scan_button.setEnabled(False)
        self.known_button.clicked.connect(lambda: self._toggle_known())
        self.export_button.clicked.connect(lambda: self._export())
        self.view.node_clicked.connect(self._clicked)
        self.view.menu_wanted.connect(lambda target, position: self._show_menu(target, position))
        self.draw_button.toggled.connect(lambda _on: self._show_panel())
        self.draw_button.setEnabled(False)
        QShortcut(QKeySequence(Qt.Key.Key_Delete), self.view, self._delete_selected,
                  context=Qt.ShortcutContext.WidgetShortcut)
        self.view.node_moved.connect(self._node_moved)
        self.table.node_picked.connect(self._clicked)
        self.export_button.setEnabled(False)

    def _build_draw_panel(self) -> None:
        self.draw_panel = QWidget()
        self.draw_panel.setFixedWidth(130)
        box = QVBoxLayout(self.draw_panel)
        box.setContentsMargins(0, 0, 0, 0)
        self.item_buttons = {}
        for kind in KINDS:
            button = self.item_buttons[kind] = QPushButton(kind.capitalize())
            button.clicked.connect(lambda _on, kind=kind: self._add_item(kind))
        self.line_button = QPushButton("Line")
        self.line_button.setCheckable(True)
        self.line_button.toggled.connect(lambda _on: self._start_line(None))
        self.subnet_lines = QCheckBox("Subnet lines")
        self.subnet_lines.setChecked(True)
        self.subnet_lines.setToolTip("The automatic lines between a subnet and what is in it")
        self.subnet_lines.clicked.connect(
            lambda on: self._change(lambda drawing: replace(drawing, subnet_lines=on)))
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        for widget in (*self.item_buttons.values(), self.line_button):
            widget.setAutoDefault(False)
            box.addWidget(widget)
        box.addWidget(self.subnet_lines)
        box.addWidget(self.hint)
        box.addStretch(1)
        self.draw_panel.hide()
        self._start_line(None)

    # ---- loading ---------------------------------------------------------------

    def refresh(self) -> None:
        if self._loading:
            return
        self._loading, self._reload = True, False
        self.refresh_button.setEnabled(False)
        self.status.setText("Loading from Velociraptor…")
        run_in_background(self._lookups().network_map, on_done=self._loaded, on_error=self._failed)

    def _loaded(self, network) -> None:
        if self.view.dragging:  # drawing now would take the icon out of the user's hand
            self._late = network
            return
        self._finished()
        first, known = self.network is None, set(self.network.subnets) if self.network else set()
        # Keep what the user opened or closed; only subnets new to the map get the default.
        self.expanded = ({s for s in self.expanded if s in network.subnets}
                         | {s for s in network_map.default_expanded(network) if s not in known})
        self._problem = ""
        try:
            network = network_map.with_names(network, load_known(self._known_path))
        except KnownDevicesError as exc:
            self._problem = f" Known devices: {exc}"
        try:
            self._saved = load_layout(self._layout_path)
        except MapLayoutError as exc:
            self._saved = SavedLayout()
            self._problem += f" Saved positions: {exc}"
        self.network, self._read_at = network, time.time()
        self.export_button.setEnabled(bool(network.hosts))
        self.draw_button.setEnabled(self.map_button.isChecked())
        self._draw()
        self._show_status()
        self._show_details()
        if not self.view.moved:
            self.view.fit()
        if first:
            self._start_scan(reuse=True)
        elif self._reload:
            self.refresh()

    def _show_status(self) -> None:
        text = network_map.summary(self.network) + self._scan_note + self._problem
        if self._hidden:
            text += f" {self._hidden:,} drawn line{'' if self._hidden == 1 else 's'} hidden: an end isn't on the map."
        self.status.setText(text)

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
            self._show_status()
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
        items = {key for key, (kind, label, *_spot) in self._saved.items.items() if matches(query, f"{kind} {label}")}
        return {subnet for node in found.values() for subnet in node.subnets}, set(found) | items

    def _show_table(self, on: bool) -> None:
        self.pages.setCurrentWidget(self.table if on else self.view)
        self.fit_button.setEnabled(not on)
        self.draw_button.setEnabled(not on and self.network is not None)
        self._show_panel()
        self._enable_reset()
        self.legend.setVisible(not on)

    def _draw(self) -> None:
        """The map and the table: the search dims on one and hides in the other."""
        lit = self._lit()
        self.table.show_rows([row for row in network_map.table_rows(self.network, self._read_at)
                              if lit is None or row.node[1] in lit[1]])
        automatic = network_map.layout(self.network, self.expanded | (lit[0] if lit else set()))
        self.layout_ = place(automatic, self.network, self._saved)
        self._enable_reset()
        palette = self.palette()
        theme = Theme(palette.color(QPalette.ColorRole.Base), palette.color(QPalette.ColorRole.Text))
        self.view.show_scene(build_scene(self.network, self.layout_, theme, lit, self._saved))
        self.legend.setText(legend(self._saved))
        self.subnet_lines.setChecked(self._saved.subnet_lines)
        hidden = len(self._saved.lines) - len(map_layout.visible_lines(self._saved, self.layout_))
        if hidden != self._hidden:
            self._hidden = hidden
            self._show_status()

    # ---- moving ------------------------------------------------------------------

    def _enable_reset(self) -> None:
        self.reset_button.setEnabled(bool(self._saved.hubs) and self.map_button.isChecked())

    def _change(self, change) -> bool:
        """Save what `change` makes of the saved layout, and show it. If it can't
        be saved, everything goes back to where it was."""
        try:
            saved = change(load_layout(self._layout_path))  # a damaged file is left for the user to repair
            save_layout(self._layout_path, saved)
        except (MapLayoutError, OSError) as exc:
            QMessageBox.warning(self, "Not saved", str(exc))
            saved = None
        else:
            self._saved = saved
        self._draw()
        self._show_details()  # of a drawn item: its name and lines
        return saved is not None

    def _node_moved(self, key: str, dx: float, dy: float) -> None:
        self._change(lambda saved: moved(saved, self.layout_, self.network, key, dx, dy))
        late, self._late = self._late, None
        if late is not None:
            self._loaded(late)

    def _reset_layout(self) -> None:
        if QMessageBox.question(self, "Reset layout", "Forget where you put everything on the map? "
                                "What you drew stays.") \
                != QMessageBox.StandardButton.Yes:
            return
        if self._change(map_layout.without_positions):
            self.view.fit()

    # ---- drawing by hand ---------------------------------------------------------

    def _show_panel(self) -> None:
        self.draw_panel.setVisible(self.draw_button.isChecked() and self.map_button.isChecked())
        if self.draw_panel.isHidden():
            self.line_button.setChecked(False)

    def _name(self, key: str) -> str:
        """Of anything on the map."""
        if key in self._saved.items:
            return self._saved.items[key][1]
        if key in self.network.hosts:
            return self.network.hosts[key].name
        device = self.network.devices.get(key)
        return (device.name or device.ips[0]) if device else key

    def _ask_label(self, title: str, kind: str, label: str = "") -> str | None:
        if kind == "note":
            text, accepted = QInputDialog.getMultiLineText(self, title, "Text:", label)
        else:
            text, accepted = QInputDialog.getText(self, title, "Name:", QLineEdit.EchoMode.Normal, label)
        text = text.strip()
        if not accepted or (kind == "note" and not text):
            return None
        return text or kind.capitalize()

    def _add_item(self, kind: str) -> None:
        label = self._ask_label(f"Add: {kind}", kind)
        if label is None:
            return
        spot = self.view.mapToScene(self.view.viewport().rect().center())
        x, y, step = spot.x(), spot.y(), 60 / self.view.transform().m11()
        while any(abs(x - at[0]) < step / 2 and abs(y - at[1]) < step / 2
                  for _kind, _label, *at in self._saved.items.values()):
            x, y = x + step, y + step / 2
        self.view.moved = True
        self._change(lambda drawing: map_layout.add_item(drawing, self.layout_, kind, label, x, y))

    def _start_line(self, first: str | None) -> None:
        self._line_from = first
        if not self.line_button.isChecked():
            self.hint.setText("Drag things to move them. Right-click to change or remove them.")
        elif first is None:
            self.hint.setText("Line: click the first thing. Esc ends.")
        else:
            self.hint.setText(f"Line from {self._name(first)}: click the second thing. Esc ends.")

    def _line_clicked(self, key: str) -> None:
        first = self._line_from
        if not key or key == first:  # the background, the title of the hosts without a subnet, or the same thing
            self._start_line(None)
        elif first is None:
            self._start_line(key)
        else:
            self._start_line(None)
            self._change(lambda drawing: map_layout.connect(drawing, first, key))

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and self.line_button.isChecked():
            self.line_button.setChecked(False)
        else:
            super().keyPressEvent(event)

    def _menu_actions(self, target) -> list:
        """[(text, what to do)] for a right click."""
        kind, key = target or ("", "")
        if kind == "line":
            return [("Remove line", lambda: self._change(lambda drawing: map_layout.disconnect(drawing, key)))]
        if kind == "item":
            return [("Rename…", lambda: self._rename(key)), ("Remove", lambda: self._remove(key))]
        if kind != "device":
            return []
        current = self._saved.symbols.get(key)
        choices = [symbol for symbol in SYMBOLS if symbol != current] + ([None] if current else [])
        return [(f"Show as {symbol or 'device'}",
                 lambda symbol=symbol: self._change(lambda drawing: map_layout.show_as(drawing, key, symbol)))
                for symbol in choices]

    def _show_menu(self, target, position) -> None:
        actions = self._menu_actions(target)
        if not actions:
            return
        menu = QMenu(self)
        chosen = {menu.addAction(text): action for text, action in actions}
        action = chosen.get(menu.exec(position))
        menu.deleteLater()
        if action:
            action()

    def _rename(self, key: str) -> None:
        kind, old, *_spot = self._saved.items[key]
        label = self._ask_label("Rename", kind, old)
        if label is not None:
            self._change(lambda drawing: map_layout.rename(drawing, key, label))

    def _remove(self, key: str) -> None:
        count = sum(key in line for line in self._saved.lines)
        if count and QMessageBox.question(
                self, "Remove", f"Remove {self._name(key)} and its {count} line{'' if count == 1 else 's'}?") \
                != QMessageBox.StandardButton.Yes:
            return
        self._change(lambda drawing: map_layout.remove(drawing, key))

    def _delete_selected(self) -> None:
        kind, key = self._selected
        if kind == "item" and key in self._saved.items:
            self._remove(key)

    # ---- search and clicks -------------------------------------------------------

    def _search(self) -> None:
        if self.network is None:
            return
        if self.view.dragging:
            self._search_timer.start()
            return
        self._draw()
        lit = self._lit()
        if lit and lit[1]:
            spots = {**{key: (spot.x, spot.y) for key, spot in {**self.layout_.hosts, **self.layout_.devices}.items()},
                     **{key: (x, y) for key, (_kind, _label, x, y) in self._saved.items.items()}}
            self.view.centerOn(*next(spot for key, spot in spots.items() if key in lit[1]))
            self.view.moved = True

    def _clicked(self, kind: str, key: str) -> None:
        if self.network is None:
            return
        if self.line_button.isChecked():
            self._line_clicked(key)
            return
        if kind != "hub" or not key:  # the title of the hosts without a subnet has no key
            self._selected = (kind, key)
            self._show_details()
            return
        before = self.layout_.hubs[key]
        self.expanded ^= {key}
        self._draw()
        self.view.follow(self.layout_.hubs[key].x - before.x, self.layout_.hubs[key].y - before.y)
        self.view.moved = True

    # ---- details and known devices -----------------------------------------------

    def _show_details(self) -> None:
        """Of the selected host, device or drawn item; without one, the unknown devices."""
        kind, key = self._selected
        device = self.network.devices.get(key) if kind == "device" else None
        if device:
            text = network_map.device_details(device, self.network)
            self.known_button.setText("Forget this device" if device.known else "Mark as known…")
        elif kind == "host" and key in self.network.hosts:
            text = network_map.details(self.network.hosts[key])
        elif kind == "item" and key in self._saved.items:
            text = f"{self._name(key)}\n{self._saved.items[key][0].capitalize()}, drawn by hand"
            ends = [self._name(a if b == key else b) for a, b in self._saved.lines if key in (a, b)]
            text += "\n\nConnected to:\n" + "\n".join(f"  {name}" for name in ends) if ends else ""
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
        self._show_status()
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
        scene = build_scene(self.network, self.layout_, LIGHT, self._lit(), self._saved)
        area = scene.sceneRect()
        key = scene.addText("")
        key.setFont(QFont(FONT))
        key.setDefaultTextColor(LIGHT.text)
        key.setHtml(legend(self._saved))
        key.setPos(area.left() + 40, area.top() - 10)
        area.setTop(area.top() - 30)
        if path.lower().endswith(".svg"):
            target = QSvgGenerator()
            target.setFileName(path)
            target.setSize(area.size().toSize())
            target.setViewBox(QRectF(0, 0, area.width(), area.height()))
            target.setTitle("Self-generated network map")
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
