# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The detection rules in Kibana next to the ones in detection-rules/: what
differs, and saving one or several to the repository. Reading and comparing
is the same code as --rules-list; nothing is written to Kibana."""
import time

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel,
                             QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
                             QVBoxLayout)

from gui.search import SearchBox, matches
from gui.style import COLORS, colored, dot_icon, mono_font
from gui.tasks import run_in_background
from rule_sync import DIFFERENT, KIBANA_ONLY, PROBLEM, SAME, save_rule
from rules_cli import name_filter, read_entries
from velastic_log import log

COL_RULE, COL_STATE, COL_FOLDER = range(3)
STATE_COLORS = {SAME: "ok", DIFFERENT: "warning", KIBANA_ONLY: "skipped", PROBLEM: "error"}


class RulesDialog(QDialog):
    def __init__(self, login, parent=None):
        """`login()` returns the settings with a user and password (it may ask
        for them), or None if the user gave none."""
        super().__init__(parent)
        self.setWindowTitle("Detection rules")
        self.resize(980, 640)
        self._login = login
        self.entries = []

        intro = QLabel("Compares the detection rules in Kibana with the detection-rules folder. Tick the rules to "
                       "save as their folder's rule.ndjson. Nothing is changed in Kibana.")
        intro.setWordWrap(True)
        self.search = SearchBox("Search by name, state or folder")
        self.search.textChanged.connect(self._filter)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Rule", "State", "Folder"])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(COL_RULE, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(COL_STATE, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(COL_FOLDER, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.currentCellChanged.connect(lambda *_args: self._show_details())
        self.table.itemChanged.connect(lambda _item: self._update_buttons())
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setFont(mono_font())
        self.details.setPlaceholderText("Select a rule to see what differs")
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self.table)
        splitter.addWidget(self.details)
        splitter.setSizes([420, 160])
        self.status = QLabel()
        self.error = colored(QLabel(), "error")
        for label in (self.status, self.error):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
        self.error.hide()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh)
        self.all_button = QPushButton("Select all")
        self.all_button.setToolTip("Tick every rule in the list that can be saved, or untick them all")
        self.all_button.clicked.connect(self._toggle_all)
        self.save_button = QPushButton()
        self.save_button.clicked.connect(self.save)
        row = QHBoxLayout()
        for button in (self.refresh_button, self.all_button, self.save_button):
            button.setAutoDefault(False)
            row.addWidget(button)
        row.addStretch(1)
        row.addWidget(buttons)
        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.search)
        layout.addWidget(splitter, 1)
        layout.addWidget(self.status)
        layout.addWidget(self.error)
        layout.addLayout(row)
        self._update_buttons()

    # ---- reading --------------------------------------------------------------

    def refresh(self) -> None:
        values = self._login()
        if values is None:
            self._failed("no user and password given")
            return
        self.refresh_button.setEnabled(False)
        self.error.hide()
        self.status.setText("Reading the rules from Kibana…")
        prefix = values["rules_prefix"]
        run_in_background(read_entries, dict(values), name_filter(prefix),
                          on_done=lambda entries: self._loaded(entries, prefix), on_error=self._failed)

    def _loaded(self, entries: list, prefix: str) -> None:
        self.refresh_button.setEnabled(True)
        self.entries = entries
        self.status.setText(f"{len(entries)} rules whose name starts with {prefix!r}, read at "
                            f"{time.strftime('%H:%M:%S')}")
        self._fill()

    def _failed(self, message: str) -> None:
        self.refresh_button.setEnabled(True)
        self.status.setText("The list is from the last successful read." if self.entries else "")
        self.error.setText(f"Kibana's rules could not be read: {message}")
        self.error.show()

    # ---- the list ---------------------------------------------------------------

    def _fill(self) -> None:
        """Show the entries, none ticked."""
        self.table.blockSignals(True)  # itemChanged, for every cell
        self.table.setRowCount(len(self.entries))
        for row, entry in enumerate(self.entries):
            name = QTableWidgetItem(entry.name)
            if entry.can_save:
                name.setFlags(name.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                name.setCheckState(Qt.CheckState.Unchecked)
            state = QTableWidgetItem(dot_icon(COLORS[STATE_COLORS.get(entry.state, "unknown")]), entry.state)
            for column, item in enumerate((name, state, QTableWidgetItem(entry.where))):
                self.table.setItem(row, column, item)
        self.table.blockSignals(False)
        self._filter()
        self._show_details()

    def _box(self, row: int) -> QTableWidgetItem:
        return self.table.item(row, COL_RULE)

    def ticked(self) -> list:
        return [entry for row, entry in enumerate(self.entries)
                if self._box(row).checkState() == Qt.CheckState.Checked]

    def _filter(self, *_args) -> None:
        """Ticked rules stay visible, so nothing is saved unseen."""
        for row, entry in enumerate(self.entries):
            found = matches(self.search.text(), f"{entry.name} {entry.state} {entry.where}")
            self.table.setRowHidden(row, not found and self._box(row).checkState() != Qt.CheckState.Checked)
        self._update_buttons()

    def _selectable(self) -> list:
        """The rows on the screen that can be saved."""
        return [row for row, entry in enumerate(self.entries) if entry.can_save and not self.table.isRowHidden(row)]

    def _toggle_all(self) -> None:
        rows = self._selectable()
        every = all(self._box(row).checkState() == Qt.CheckState.Checked for row in rows)
        for row in rows:
            self._box(row).setCheckState(Qt.CheckState.Unchecked if every else Qt.CheckState.Checked)
        self._filter()

    def _show_details(self) -> None:
        row = self.table.currentRow()
        self.details.setPlainText("\n".join(self.entries[row].details) or "No differences and no warnings."
                                  if 0 <= row < len(self.entries) else "")

    def _update_buttons(self) -> None:
        count = len(self.ticked())
        rows = self._selectable()
        self.save_button.setText(f"Save {count} to repository" if count else "Save to repository")
        self.save_button.setEnabled(count > 0)
        self.all_button.setEnabled(bool(rows))
        self.all_button.setText("Select none" if rows and count >= len(rows) else "Select all")

    # ---- saving ---------------------------------------------------------------

    def save(self) -> None:
        chosen = self.ticked()
        replaced = [entry.name for entry in chosen if entry.state == DIFFERENT]
        if replaced and QMessageBox.question(
                self, "Replace files", "These rules differ. Replace the repository's version with Kibana's?\n\n"
                + "\n".join(replaced)) != QMessageBox.StandardButton.Yes:
            return
        failed = []
        for entry in chosen:
            try:
                log.info(f"saved {save_rule(entry)}")
            except OSError as exc:
                failed.append(f"{entry.name}: {exc}")
        self._fill()
        if failed:
            log.error("detection rules not saved: " + "; ".join(failed))
            QMessageBox.warning(self, "Not saved", "\n".join(failed))
