# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""What a hunt collects and where: artifacts, OS, labels and expiry. The
widgets shared by the Launch hunt and Edit schedule dialogs."""
from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                             QListWidgetItem, QSpinBox, QVBoxLayout, QWidget)

from gui.style import muted
from gui.tasks import run_in_background
from velociraptor import split_csv

OS_CHOICES = [("Any OS", ""), ("Windows", "windows"), ("Linux", "linux"), ("macOS", "darwin")]
EXPIRY_UNITS = [("minutes", 60), ("hours", 3600), ("days", 86400)]


class HuntForm(QObject):
    changed = pyqtSignal()

    def __init__(self, mapped_artifacts, lookups, parent):
        super().__init__(parent)
        self.lookups = lookups
        self.mapped = sorted(mapped_artifacts)
        self._lookup_id = 0

        self.artifacts = QListWidget()
        for name in self.mapped:
            self._add_artifact(name, mapped=True)
        self.show_all = QCheckBox("Show all server artifacts")
        self.show_all.toggled.connect(self._toggle_all)
        self.artifact_status = muted(QLabel(f"{len(self.mapped)} artifacts with a mapping"))
        self.artifact_box = QWidget()
        artifact_layout = QVBoxLayout(self.artifact_box)
        artifact_layout.setContentsMargins(0, 0, 0, 0)
        artifact_layout.addWidget(self.artifacts, 1)
        status_row = QHBoxLayout()
        status_row.addWidget(self.show_all)
        status_row.addStretch(1)
        status_row.addWidget(self.artifact_status)
        artifact_layout.addLayout(status_row)

        self.os_combo = QComboBox()
        for label, _value in OS_CHOICES:
            self.os_combo.addItem(label)
        self.include_labels = QLineEdit()
        self.include_labels.setPlaceholderText("comma-separated, empty = all clients")
        self.exclude_labels = QLineEdit()
        self.exclude_labels.setPlaceholderText("comma-separated")
        self.expires_value = QSpinBox()
        self.expires_value.setRange(1, 999)
        self.expires_unit = QComboBox()
        for label, _seconds in EXPIRY_UNITS:
            self.expires_unit.addItem(label)
        self.set_expires(3600)
        self.expiry_row = QWidget()
        expiry_layout = QHBoxLayout(self.expiry_row)
        expiry_layout.setContentsMargins(0, 0, 0, 0)
        expiry_layout.addWidget(self.expires_value)
        expiry_layout.addWidget(self.expires_unit)
        expiry_layout.addStretch(1)

        for signal in (self.include_labels.textChanged, self.exclude_labels.textChanged,
                       self.os_combo.currentIndexChanged, self.expires_value.valueChanged,
                       self.expires_unit.currentIndexChanged, self.artifacts.itemChanged):
            signal.connect(lambda *_args: self.changed.emit())

    def add_target_rows(self, form: QFormLayout) -> None:
        form.addRow("Target OS", self.os_combo)
        form.addRow("Include labels", self.include_labels)
        form.addRow("Exclude labels", self.exclude_labels)
        form.addRow("Expires in", self.expiry_row)

    # ---- values ---------------------------------------------------------------

    def checked(self) -> list:
        return [self.artifacts.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.artifacts.count())
                if self.artifacts.item(i).checkState() == Qt.CheckState.Checked]

    def os(self) -> str:
        return OS_CHOICES[self.os_combo.currentIndex()][1]

    def labels(self) -> tuple:
        return split_csv(self.include_labels.text()), split_csv(self.exclude_labels.text())

    def expires_seconds(self) -> int:
        return self.expires_value.value() * EXPIRY_UNITS[self.expires_unit.currentIndex()][1]

    def set_expires(self, seconds: int) -> None:
        index, size = next((i, size) for i, (_label, size) in reversed(list(enumerate(EXPIRY_UNITS)))
                           if seconds % size == 0 or i == 0)
        self.expires_value.setMaximum(max(999, seconds // size))
        self.expires_value.setValue(seconds // size)
        self.expires_unit.setCurrentIndex(index)

    def set_target(self, artifacts, os_name: str, include_labels, exclude_labels) -> None:
        listed = self._names()
        for name in artifacts:
            if name not in listed:
                self._add_artifact(name, mapped=False)
        for i in range(self.artifacts.count()):
            item = self.artifacts.item(i)
            if item.data(Qt.ItemDataRole.UserRole) in artifacts:
                item.setCheckState(Qt.CheckState.Checked)
        self.os_combo.setCurrentIndex(next((i for i, (_l, v) in enumerate(OS_CHOICES) if v == os_name), 0))
        self.include_labels.setText(", ".join(include_labels))
        self.exclude_labels.setText(", ".join(exclude_labels))

    def scroll_to_checked(self) -> None:
        for i in range(self.artifacts.count()):
            if self.artifacts.item(i).checkState() == Qt.CheckState.Checked:
                self.artifacts.scrollToItem(self.artifacts.item(i), QListWidget.ScrollHint.PositionAtTop)
                return

    # ---- artifact list --------------------------------------------------------

    def _names(self) -> set:
        return {self.artifacts.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.artifacts.count())}

    def _add_artifact(self, name: str, mapped: bool) -> None:
        item = QListWidgetItem(name if mapped else f"{name}   (no mapping — won't be exported)")
        item.setData(Qt.ItemDataRole.UserRole, name)
        item.setData(Qt.ItemDataRole.UserRole + 1, mapped)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Unchecked)
        if not mapped:
            item.setForeground(self.artifacts.palette().placeholderText())
        self.artifacts.addItem(item)

    def _toggle_all(self, checked: bool) -> None:
        self._lookup_id += 1  # a lookup still running is now stale
        if not checked:
            for i in reversed(range(self.artifacts.count())):
                if not self.artifacts.item(i).data(Qt.ItemDataRole.UserRole + 1):
                    self.artifacts.takeItem(i)
            self.artifact_status.setText(f"{len(self.mapped)} artifacts with a mapping")
            self.changed.emit()
            return
        self.artifact_status.setText("Loading artifacts from the server…")
        lookup_id = self._lookup_id

        def failed(message):
            if lookup_id == self._lookup_id:
                self.artifact_status.setText(f"Could not list artifacts: {message}")

        run_in_background(self.lookups.artifacts, on_done=lambda names: self._add_unmapped(names, lookup_id),
                          on_error=failed)

    def _add_unmapped(self, names, lookup_id) -> None:
        if lookup_id != self._lookup_id or not self.show_all.isChecked():
            return
        self.artifacts.blockSignals(True)
        listed = self._names()
        for name in names:
            if name not in listed:
                self._add_artifact(name, mapped=False)
        self.artifacts.blockSignals(False)
        unmapped = self.artifacts.count() - len(self.mapped)
        self.artifact_status.setText(f"{len(self.mapped)} with a mapping, {unmapped} without")
