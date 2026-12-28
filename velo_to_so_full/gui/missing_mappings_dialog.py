# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Asks what to do with results that have no mapping: create one, or skip
them for this hunt. Not modal: polls and exports go on behind it. It only
keeps the list and the decisions; the main window opens the mapping editor,
saves skips and exports (see the signals)."""
from dataclasses import dataclass

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel,
                             QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from exporter import MissingMappings, mapped_names

COL_HUNT, COL_DESCRIPTION, COL_ARTIFACT, COL_ROWS, COL_ACTIONS = range(5)


@dataclass
class _Entry:
    description: str
    rows: dict          # {mapping name: rows or None} still undecided
    exportable: bool    # something in the hunt is mapped
    exported: bool


class MissingMappingsDialog(QDialog):
    create_requested = pyqtSignal(str, str)            # mapping name, hunt ID to sample
    skip_requested = pyqtSignal(str, str, list, bool)  # hunt ID, description, names, nothing left to export
    resolved = pyqtSignal(str, bool)                   # hunt ID, only if not exported meanwhile
    count_changed = pyqtSignal(int)                    # undecided results

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Missing mappings")
        self.setMinimumSize(820, 320)
        self._entries = {}     # hunt ID -> _Entry
        self._seen = set()     # (hunt ID, name) asked about this session
        self._skipped = set()  # (hunt ID, name) skipped this session: a running poll may still report it

        intro = QLabel("These finished hunts have results that no mapping covers, so they are not exported yet. "
                       "Create a mapping, or skip the results for that hunt. A hunt is exported once everything "
                       "in it is decided; closing this window decides nothing.")
        intro.setWordWrap(True)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Hunt", "Description", "Artifact", "Rows", ""])
        header = self.table.horizontalHeader()
        for column in range(5):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(COL_ARTIFACT, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.skip_all_button = buttons.addButton("Skip all", QDialogButtonBox.ButtonRole.ActionRole)
        self.skip_all_button.clicked.connect(self.skip_all)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.table, 1)
        layout.addWidget(buttons)

    def pairs(self) -> list:
        return [(hunt_id, name) for hunt_id, entry in self._entries.items() for name in entry.rows]

    def count(self) -> int:
        return len(self.pairs())

    def add(self, missing: MissingMappings) -> bool:
        """Take over a hunt's undecided results; True if one wasn't asked about before."""
        rows = {name: n for name, n in missing.rows.items() if (missing.hunt_id, name) not in self._skipped}
        if not rows:
            return False
        self._entries[missing.hunt_id] = _Entry(missing.description, rows, missing.exportable, missing.exported)
        pairs = {(missing.hunt_id, name) for name in rows}
        new = bool(pairs - self._seen)
        self._seen |= pairs
        self._rebuild()
        return new

    def recheck(self, names) -> None:
        """`names`: the mappings that exist now. Settle what they cover."""
        names = set(names)
        for hunt_id, entry in list(self._entries.items()):
            mapped = [name for name in entry.rows if mapped_names(name, names)]
            if mapped:
                entry.exportable = True
                self._settle(hunt_id, mapped)
        self._rebuild()

    def skip(self, hunt_id: str, names: list) -> None:
        entry = self._entries.get(hunt_id)
        if entry is None:
            return
        self._skipped |= {(hunt_id, name) for name in names}
        complete = not entry.exportable and set(names) == set(entry.rows)
        self.skip_requested.emit(hunt_id, entry.description, list(names), complete)
        self._settle(hunt_id, names)
        self._rebuild()

    def skip_all(self) -> None:
        for hunt_id, entry in list(self._entries.items()):
            self.skip(hunt_id, list(entry.rows))

    def remove_hunt(self, hunt_id: str) -> None:
        if self._entries.pop(hunt_id, None) is not None:
            self._rebuild()

    def forget(self, hunt_id: str) -> None:
        """The hunt's skips were undone: ask about it again."""
        self._seen = {pair for pair in self._seen if pair[0] != hunt_id}
        self._skipped = {pair for pair in self._skipped if pair[0] != hunt_id}

    def clear(self) -> None:
        self._entries, self._seen, self._skipped = {}, set(), set()
        self._rebuild()

    def _settle(self, hunt_id: str, names) -> None:
        entry = self._entries.get(hunt_id)
        if entry is None:  # settled meanwhile
            return
        for name in names:
            entry.rows.pop(name, None)
        if not entry.rows:
            del self._entries[hunt_id]
            if entry.exportable:
                self.resolved.emit(hunt_id, not entry.exported)

    def _rebuild(self) -> None:
        self.table.setRowCount(0)
        for hunt_id, entry in self._entries.items():
            for name, rows in entry.rows.items():
                row = self.table.rowCount()
                self.table.insertRow(row)
                texts = (hunt_id, entry.description, name, "unknown" if rows is None else f"{rows:,}")
                for column, text in enumerate(texts):
                    self.table.setItem(row, column, QTableWidgetItem(text))
                self.table.setCellWidget(row, COL_ACTIONS, self._buttons(hunt_id, name))
        self.table.resizeRowsToContents()
        count = self.count()
        self.skip_all_button.setEnabled(count > 0)
        self.count_changed.emit(count)
        if not count:
            self.hide()

    def _buttons(self, hunt_id: str, name: str) -> QWidget:
        create = QPushButton("Create mapping…")
        create.clicked.connect(lambda: self.create_requested.emit(name, hunt_id))
        skip = QPushButton("Skip")
        skip.setToolTip("Don't export these results of this hunt. The next hunt with this artifact asks again.")
        skip.clicked.connect(lambda: self.skip(hunt_id, [name]))
        for button in (create, skip):
            button.setAutoDefault(False)
        box = QWidget()
        layout = QHBoxLayout(box)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.addWidget(create)
        layout.addWidget(skip)
        return box
