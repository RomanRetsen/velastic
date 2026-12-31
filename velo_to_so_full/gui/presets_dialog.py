# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Presets…: named sets of artifacts, launched as one hunt on demand. Every
change is written to presets.yaml at once; entries that are invalid are kept
as they are until they are edited or deleted. Launching changes nothing in
the file."""
import datetime

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView,
                             QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QTableWidget,
                             QTableWidgetItem, QVBoxLayout)

from gui.hunt_form import HuntForm, TargetForm
from gui.parameters_box import ParametersBox
from gui.style import colored, mono_font, muted
from hunt_entries import EntriesError, format_expires
from presets import (DEFAULT_CPU_LIMIT, Preset, check_entries, parse_preset, read_entries, spec_for, target_text,
                     to_entry, write_entries)
from velociraptor import HuntSpec, describe_hunt_query


def _vql_box() -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setReadOnly(True)
    box.setFont(mono_font())
    return box


class PresetDialog(QDialog):
    """Add or edit one preset."""

    def __init__(self, entry, taken_names, mapped_artifacts, hunt_prefix: str, lookups, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit preset" if entry else "Add preset")
        self.setMinimumSize(1080, 700)
        self.taken = set(taken_names)
        self.hunt_prefix = hunt_prefix
        entry = entry if isinstance(entry, dict) else {}

        self.name = QLineEdit(str(entry.get("name") or ""))
        self.name.setPlaceholderText("e.g. Persistence")
        self.cpu_limit = QSpinBox()
        self.cpu_limit.setRange(1, 100)
        self.cpu_limit.setSuffix(" %")
        self.cpu_limit.setToolTip("Percent of all cores that the Velociraptor client may use on average, "
                                  "however many artifacts it collects")
        cpu_limit = entry.get("cpu_limit")
        self.cpu_limit.setValue(cpu_limit if isinstance(cpu_limit, int) else DEFAULT_CPU_LIMIT)
        self.hunt_form = HuntForm(mapped_artifacts, lookups, self)
        self.hunt_form.fill(entry)
        self.parameters_box = ParametersBox(self.hunt_form, lookups, "the moment of the launch", self)
        self.parameters_box.fill(entry.get("parameters"))

        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("Artifacts", self.hunt_form.artifact_box)
        self.hunt_form.add_target_rows(form)
        form.addRow("CPU limit", self.cpu_limit)
        columns = QHBoxLayout()
        columns.addLayout(form, 1)
        columns.addWidget(self.parameters_box, 1)

        self.warning = colored(QLabel(), "warning")
        self.warning.setWordWrap(True)
        self.preview = _vql_box()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(columns, 3)
        layout.addWidget(self.warning)
        layout.addWidget(QLabel("VQL if launched now"))
        layout.addWidget(self.preview, 1)
        layout.addWidget(buttons)
        for signal in (self.name.textChanged, self.cpu_limit.valueChanged, self.parameters_box.changed,
                       self.hunt_form.changed):
            signal.connect(self._refresh)
        self._refresh()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self.hunt_form.scroll_to_checked)  # once the list has its size

    def entry(self) -> dict:
        """The entry for the file; raises ValueError while it is not valid."""
        include_labels, exclude_labels = self.hunt_form.labels()
        preset = parse_preset({
            "name": self.name.text().strip(), "artifacts": self.hunt_form.checked(),
            "parameters": self.parameters_box.values(), "os": self.hunt_form.os(), "include_labels": include_labels,
            "exclude_labels": exclude_labels, "cpu_limit": self.cpu_limit.value(),
            "expires": format_expires(self.hunt_form.expires_seconds())})
        if preset.name in self.taken:
            raise ValueError("another preset has the same name")
        return to_entry(preset)

    def _refresh(self, *_args) -> None:
        warnings = []
        try:
            spec = spec_for(parse_preset(self.entry()), datetime.datetime.now(), self.hunt_prefix)
            text, ok = describe_hunt_query(spec), True
            warnings = self.parameters_box.warnings()
        except ValueError as exc:
            text, ok = f"Not ready: {exc}", False
        self.warning.setText("\n".join(warnings))
        self.preview.setPlainText(text)
        self.save_button.setEnabled(ok)


class LaunchPresetDialog(QDialog):
    """Confirm a launch, and where it runs this time."""

    def __init__(self, preset: Preset, hunt_prefix: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Launch preset {preset.name}")
        self.setMinimumSize(640, 520)
        self.preset, self.hunt_prefix = preset, hunt_prefix

        self.artifacts = QPlainTextEdit("\n".join(preset.artifacts))
        self.artifacts.setReadOnly(True)
        self.target = TargetForm(self)
        self.target.set(preset.os, preset.include_labels, preset.exclude_labels)
        form = QFormLayout()
        form.addRow("Artifacts", self.artifacts)
        self.target.add_rows(form)
        form.addRow("", muted(QLabel("Changing the target here applies to this launch only.")))
        self.preview = _vql_box()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.launch_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.launch_button.setText("Launch")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form, 1)
        layout.addWidget(QLabel("VQL that will run"))
        layout.addWidget(self.preview, 1)
        layout.addWidget(buttons)
        self.target.changed.connect(self._refresh)
        self._refresh()

    def spec(self) -> HuntSpec:
        return spec_for(self.preset, datetime.datetime.now(), self.hunt_prefix,
                        (self.target.os(), *self.target.labels()))

    def _refresh(self) -> None:
        try:
            text, ok = describe_hunt_query(self.spec()), True
        except ValueError as exc:
            text, ok = f"Not ready: {exc}", False
        self.preview.setPlainText(text)
        self.launch_button.setEnabled(ok)


class PresetsDialog(QDialog):
    """The list. After Launch it closes with the hunt to launch in `spec`."""
    NAME, ARTIFACTS, TARGET, CPU, PROBLEM = range(5)

    def __init__(self, path: str, mapped_artifacts, hunt_prefix: str, lookups, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Hunt presets")
        self.setMinimumSize(900, 420)
        self.path, self.hunt_prefix = path, hunt_prefix
        self._dialog_args = (mapped_artifacts, hunt_prefix, lookups)
        self.entries, self.checked = [], []
        self.spec = None

        intro = muted(QLabel(f"Each launch is one hunt with all of the preset's artifacts. Saved in {path}"))
        self.error = colored(QLabel(), "error")
        self.error.setWordWrap(True)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Name", "Artifacts", "Target", "CPU limit", "Problem"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(self.ARTIFACTS, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.itemDoubleClicked.connect(lambda _item: self._edit())

        self.launch_button = QPushButton("Launch…")
        self.add_button, self.edit_button = QPushButton("Add…"), QPushButton("Edit…")
        self.delete_button, close_button = QPushButton("Delete"), QPushButton("Close")
        row = QHBoxLayout()
        for button, slot in ((self.launch_button, self._launch), (self.add_button, self._add),
                             (self.edit_button, self._edit), (self.delete_button, self._delete)):
            button.clicked.connect(slot)
            button.setAutoDefault(False)
            row.addWidget(button)
        row.addStretch(1)
        close_button.clicked.connect(self.reject)
        row.addWidget(close_button)

        layout = QVBoxLayout(self)
        for widget in (intro, self.error):
            layout.addWidget(widget)
        layout.addWidget(self.table, 1)
        layout.addLayout(row)
        self._load()

    def _load(self) -> None:
        self.error.hide()
        self.readable = True
        try:
            self.entries = read_entries(self.path)
        except EntriesError as exc:  # saving now would destroy what is in the file
            self.entries, self.readable = [], False
            self.error.setText(f"{exc}\nFix the file in a text editor, then open this window again.")
            self.error.show()
        self.checked = check_entries(self.entries)
        self.table.setRowCount(len(self.checked))
        for row, (label, preset, error) in enumerate(self.checked):
            texts = {self.NAME: label, self.ARTIFACTS: ", ".join(preset.artifacts) if preset else "",
                     self.TARGET: target_text(preset) if preset else "",
                     self.CPU: f"{preset.cpu_limit} %" if preset else "", self.PROBLEM: error}
            for column, text in texts.items():
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(row, column, item)
        self._update_buttons()

    def _row(self):
        return self.table.currentRow() if self.table.selectedItems() else None

    def _update_buttons(self) -> None:
        row = self._row()
        self.add_button.setEnabled(self.readable)
        self.edit_button.setEnabled(row is not None)
        self.delete_button.setEnabled(row is not None)
        self.launch_button.setEnabled(row is not None and self.checked[row][1] is not None)

    def _save(self, entries: list) -> None:
        try:
            write_entries(self.path, entries)
        except OSError as exc:
            QMessageBox.warning(self, "Presets not saved", str(exc))
        self._load()

    def _open(self, row) -> None:
        taken = [label for i, (label, _preset, _error) in enumerate(self.checked) if i != row]
        dialog = PresetDialog(self.entries[row] if row is not None else None, taken, *self._dialog_args, self)
        entry = dialog.entry() if dialog.exec() else None
        dialog.deleteLater()
        if entry is None:
            return
        entries = list(self.entries)
        if row is None:
            entries.append(entry)
        else:
            entries[row] = entry
        self._save(entries)

    def _add(self) -> None:
        self._open(None)

    def _edit(self) -> None:
        if self._row() is not None:
            self._open(self._row())

    def _delete(self) -> None:
        row = self._row()
        name = self.checked[row][0]
        if QMessageBox.question(self, "Delete preset", f"Delete preset {name}?") == QMessageBox.StandardButton.Yes:
            self._save(self.entries[:row] + self.entries[row + 1:])

    def _launch(self) -> None:
        dialog = LaunchPresetDialog(self.checked[self._row()][1], self.hunt_prefix, self)
        if dialog.exec():
            self.spec = dialog.spec()
            self.accept()
        dialog.deleteLater()
