# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Edits ecs_hints.yaml, as a table or as raw text. The text is what gets
saved: the table is written into it when the tab is left or on Save, and only
if something in the table changed, so raw edits keep their comments."""
from pathlib import Path

from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel,
                             QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
                             QTabWidget, QVBoxLayout, QWidget)

from ecs_hints import DEFAULT_HEADER, Hint, HintsError, hints_to_yaml, parse_hints, save_text
from gui.style import colored, mono_font, muted
from mappings import VALID_TYPES, inner_comments, leading_comments
from velastic_log import log

COL_FIELD, COL_ARTIFACT, COL_TARGET, COL_TYPE = range(4)
TABLE_TAB, RAW_TAB = 0, 1


class EcsHintsDialog(QDialog):
    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("ECS hints")
        self.setMinimumSize(860, 600)
        self.path = path
        self._table_dirty = False
        self._comments_lost = False

        intro = muted(QLabel("Which ECS field the mapping editor suggests for a Velociraptor field. Case, spaces, _ "
                             "and - in a field name don't matter. The artifact is an optional wildcard such as "
                             "*Pslist*; a hint that has one beats one without."))
        intro.setWordWrap(True)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search field, artifact or target…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Velociraptor field", "Artifact", "ECS target", "Type"])
        header = self.table.horizontalHeader()
        for column in (COL_FIELD, COL_ARTIFACT, COL_TARGET):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(COL_TYPE, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.itemChanged.connect(self._table_changed)
        add_button = QPushButton("Add hint")
        add_button.clicked.connect(self.add_hint)
        remove_button = QPushButton("Remove selected")
        remove_button.clicked.connect(self._remove_selected)
        for button in (add_button, remove_button):
            button.setAutoDefault(False)
        table_buttons = QHBoxLayout()
        table_buttons.addWidget(add_button)
        table_buttons.addWidget(remove_button)
        table_buttons.addStretch(1)
        table_page = QWidget()
        table_layout = QVBoxLayout(table_page)
        table_layout.addWidget(self.search)
        table_layout.addWidget(self.table, 1)
        table_layout.addLayout(table_buttons)

        self.raw = QPlainTextEdit()
        self.raw.setFont(mono_font())
        self.raw.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.tabs = QTabWidget()
        self.tabs.addTab(table_page, "Table")
        self.tabs.addTab(self.raw, "Raw YAML")

        self.message = QLabel()
        self.message.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Close)
        self.save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        self.save_button.clicked.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.tabs, 1)
        layout.addWidget(self.message)
        layout.addWidget(buttons)

        read_error = None
        try:
            text = Path(path).read_text(encoding="utf-8")
        except FileNotFoundError:
            text = DEFAULT_HEADER + "hints:\n"
        except (OSError, UnicodeDecodeError) as exc:
            text, read_error = "", str(exc)
        self._saved_text = text
        self.raw.setPlainText(text)
        try:
            self._fill_table(parse_hints(text))
        except HintsError:
            self.tabs.setCurrentIndex(RAW_TAB)
        self.raw.textChanged.connect(self._refresh)
        self.tabs.currentChanged.connect(self._tab_changed)
        self._refresh()
        if read_error:
            self._say(f"Could not read {path}: {read_error}", "error")

    # ---- table --------------------------------------------------------------

    def _fill_table(self, hints) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for hint in hints:
            self._insert_row(hint)
        self.table.blockSignals(False)
        self._table_dirty = False
        self._filter()

    def _insert_row(self, hint: Hint) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column, text in ((COL_FIELD, hint.field), (COL_ARTIFACT, hint.artifact), (COL_TARGET, hint.target)):
            self.table.setItem(row, column, QTableWidgetItem(text))
        combo = QComboBox()
        combo.addItems(VALID_TYPES)
        combo.setCurrentText(hint.type)
        combo.currentTextChanged.connect(self._table_changed)
        self.table.setCellWidget(row, COL_TYPE, combo)

    def add_hint(self) -> None:
        self.search.clear()  # a filter would hide the new row
        self.table.blockSignals(True)
        self._insert_row(Hint("", "", "keyword"))
        self.table.blockSignals(False)
        row = self.table.rowCount() - 1
        self._table_changed()
        self.table.setCurrentCell(row, COL_FIELD)
        self.table.scrollToBottom()
        if self.isVisible():
            self.table.editItem(self.table.item(row, COL_FIELD))

    def _remove_selected(self) -> None:
        # Rows hidden by the search are never removed, even if still selected.
        rows = {index.row() for index in self.table.selectedIndexes() if not self.table.isRowHidden(index.row())}
        for row in sorted(rows, reverse=True):
            self.table.removeRow(row)
        if rows:
            self._table_changed()

    def _filter(self, *_args) -> None:
        needle = self.search.text().strip().lower()
        for row in range(self.table.rowCount()):
            texts = (self.table.item(row, column).text() for column in (COL_FIELD, COL_ARTIFACT, COL_TARGET))
            self.table.setRowHidden(row, needle not in " ".join(texts).lower())

    def _table_hints(self) -> list:
        def text(row, column):
            return self.table.item(row, column).text().strip()
        return [Hint(text(row, COL_FIELD), text(row, COL_TARGET), self.table.cellWidget(row, COL_TYPE).currentText(),
                     text(row, COL_ARTIFACT)) for row in range(self.table.rowCount())]

    def _table_changed(self, *_args) -> None:
        self._table_dirty = True
        self._refresh()

    # ---- both views -----------------------------------------------------------

    def _table_text(self) -> str:
        """The text with the table's entries in it."""
        return hints_to_yaml(self._table_hints(), leading_comments(self.raw.toPlainText()) or "")

    def _on_table(self) -> bool:
        return self.tabs.currentIndex() == TABLE_TAB

    def _current_text(self) -> str:
        return self._table_text() if self._on_table() and self._table_dirty else self.raw.toPlainText()

    def _table_to_text(self) -> None:
        if self._table_dirty:
            self._comments_lost = self._comments_lost or inner_comments(self.raw.toPlainText())
            text = self._table_text()
            self.raw.blockSignals(True)
            self.raw.setPlainText(text)
            self.raw.blockSignals(False)
            self._table_dirty = False

    def _tab_changed(self, index: int) -> None:
        if index == RAW_TAB:
            self._table_to_text()
        else:
            try:
                self._fill_table(parse_hints(self.raw.toPlainText()))
            except HintsError:
                self.tabs.setCurrentIndex(RAW_TAB)  # the message says what to fix
                return
        self._refresh()

    def _error(self) -> str:
        if self._on_table():
            for row, hint in enumerate(self._table_hints()):
                if not hint.field or not hint.target:
                    return f"Row {row + 1}: enter a field and a target."
        try:
            parse_hints(self._current_text())
        except HintsError as exc:
            message = str(exc)
            # Line numbers mean nothing to someone looking at the table.
            return message.split(": ", 1)[-1] if self._on_table() and message.startswith("line ") else message
        return ""

    def _dirty(self) -> bool:
        return self._current_text() != self._saved_text

    def _refresh(self) -> None:
        error, dirty = self._error(), self._dirty()
        self.save_button.setEnabled(dirty and not error)
        if error:
            self._say(error, "error")
        else:
            self._say("Unsaved changes." if dirty else "", "warning" if dirty else None)

    def _save(self) -> None:
        text = self._current_text()
        lost = self._comments_lost or (self._on_table() and self._table_dirty
                                       and inner_comments(self.raw.toPlainText()))
        if lost:
            answer = QMessageBox.question(self, "Save hints", "Comments inside the list are not kept when hints are "
                                          "edited in the table. Save anyway?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        try:
            save_text(self.path, text)
        except (HintsError, OSError) as exc:
            self._say(f"Not saved: {exc}", "error")
            return
        self._table_to_text()
        self._saved_text = self.raw.toPlainText()
        self._comments_lost = False
        log.info(f"saved ECS hints to {self.path}")
        self._refresh()
        self._say("Saved. The mapping editor uses them the next time it opens.", "success")

    def _say(self, text: str, kind) -> None:
        self.message.setText(text)
        colored(self.message, kind) if kind else muted(self.message)

    def reject(self) -> None:
        if self._dirty():
            answer = QMessageBox.question(self, "Unsaved changes", "Discard the unsaved changes to the ECS hints?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        super().reject()
