# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The detection rules in Kibana next to the ones in detection-rules/: what
differs, and copying one or several in either direction. Same code as
--rules-list, --rules-export and --rules-import."""
import time

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel,
                             QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
                             QVBoxLayout)

from gui.search import SearchBox, matches
from gui.style import COLORS, colored, dot_icon, mono_font
from gui.tasks import run_in_background
from rule_sync import DIFFERENT, KIBANA_ONLY, NOT_READY, PROBLEM, REPOSITORY_ONLY, SAME, save_rule
from rules_cli import name_filter, read_entries, send_entries, send_question
from velastic_log import log

COL_RULE, COL_STATE, COL_FOLDER = range(3)
STATE_COLORS = {SAME: "ok", DIFFERENT: "warning", KIBANA_ONLY: "skipped", REPOSITORY_ONLY: "mismatch",
                PROBLEM: "error"}
NOTES = {SAME: "No differences.",
         KIBANA_ONLY: "Not in the repository yet. Saving writes its rule.ndjson.",
         REPOSITORY_ONLY: "Not in Kibana yet. Sending creates it, switched off.",
         NOT_READY: "It has only a README: no rule.ndjson yet, and no such rule in Kibana."}
NO_FOLDER = "Not in the repository. To save it, first create a folder with a README that has this rule name."


class RulesDialog(QDialog):
    def __init__(self, login, parent=None):
        """`login()` returns the settings with a user and password (it may ask
        for them), or None if the user gave none."""
        super().__init__(parent)
        self.setWindowTitle("Detection rules")
        self.resize(980, 640)
        self._login = login
        self.entries = []
        self._busy = False  # reading or sending

        intro = QLabel("Compares the detection rules in Kibana with the detection-rules folder. Tick the rules to "
                       "copy, then save them as their folder's rule.ndjson or send them to Kibana, where new rules "
                       "arrive switched off.")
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
        self.all_button.setToolTip("Tick every rule in the list that can be copied, or untick them all")
        self.all_button.clicked.connect(self._toggle_all)
        self.save_button = QPushButton()
        self.save_button.clicked.connect(self.save)
        self.send_button = QPushButton()
        self.send_button.clicked.connect(self.send)
        row = QHBoxLayout()
        for button in (self.refresh_button, self.all_button, self.save_button, self.send_button):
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
        self.error.hide()
        self._set_busy("Reading the rules from Kibana…")
        prefix = values["rules_prefix"]
        run_in_background(read_entries, dict(values), name_filter(prefix),
                          on_done=lambda entries: self._loaded(entries, prefix), on_error=self._failed)

    def _set_busy(self, text: str) -> None:
        self._busy = bool(text)
        self.status.setText(text)
        self._update_buttons()

    def _loaded(self, entries: list, prefix: str) -> None:
        self._set_busy("")
        self.entries = entries
        self.status.setText(f"{len(entries)} rules whose name starts with {prefix!r}, read at "
                            f"{time.strftime('%H:%M:%S')}")
        self._fill()

    def _failed(self, message: str) -> None:
        self._set_busy("")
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
            if entry.can_save or entry.can_send:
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
        """The rows on the screen that can be copied."""
        return [row for row, entry in enumerate(self.entries)
                if (entry.can_save or entry.can_send) and not self.table.isRowHidden(row)]

    def _toggle_all(self) -> None:
        rows = self._selectable()
        every = all(self._box(row).checkState() == Qt.CheckState.Checked for row in rows)
        for row in rows:
            self._box(row).setCheckState(Qt.CheckState.Unchecked if every else Qt.CheckState.Checked)
        self._filter()

    def _show_details(self) -> None:
        row = self.table.currentRow()
        if not 0 <= row < len(self.entries):
            self.details.clear()
            return
        entry = self.entries[row]
        note = NOTES.get(entry.state) if entry.folder else NO_FOLDER
        self.details.setPlainText("\n".join(([note] if note else []) + entry.details))

    def _update_buttons(self) -> None:
        ticked, rows = self.ticked(), self._selectable()
        save = sum(entry.can_save for entry in ticked)
        send = sum(entry.can_send for entry in ticked)
        self.save_button.setText(f"Save {save} to repository" if save else "Save to repository")
        self.save_button.setEnabled(save > 0 and not self._busy)
        self.send_button.setText(f"Send {send} to Kibana…" if send else "Send to Kibana…")
        self.send_button.setEnabled(send > 0 and not self._busy)
        self.refresh_button.setEnabled(not self._busy)
        self.all_button.setEnabled(bool(rows))
        self.all_button.setText("Select none" if rows and len(ticked) >= len(rows) else "Select all")

    # ---- copying --------------------------------------------------------------

    def save(self) -> None:
        chosen = [entry for entry in self.ticked() if entry.can_save]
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

    def send(self) -> None:
        chosen = [entry for entry in self.ticked() if entry.can_send]
        names = "\n".join(f"{'change' if entry.state == DIFFERENT else 'create'}: {entry.name}" for entry in chosen)
        if QMessageBox.question(self, "Send to Kibana", f"{send_question(chosen)}\n\n{names}"
                                ) != QMessageBox.StandardButton.Yes:
            return
        values = self._login()
        if values is None:
            return
        self.error.hide()
        self._set_busy(f"Sending {len(chosen)} rule(s) to Kibana…")
        run_in_background(send_entries, dict(values), chosen, on_done=self._sent, on_error=self._send_failed)

    def _send_failed(self, message: str) -> None:
        """Before anything was sent: the login or the first read failed."""
        self._set_busy("")
        self.error.setText(f"Nothing was sent: {message}")
        self.error.show()

    def _sent(self, problems: list) -> None:
        for problem in problems:
            log.error(problem)
        if problems:
            QMessageBox.warning(self, "Not everything was sent", "\n\n".join(problems))
        self.refresh()  # shows what Kibana has now
