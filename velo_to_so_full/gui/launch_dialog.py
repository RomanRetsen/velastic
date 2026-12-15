# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Launch hunt…: start a new hunt whose description carries the export
prefix, so watch mode exports it once it finishes. Shows the exact VQL that
will run."""
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                             QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QSpinBox, QVBoxLayout, QWidget)

from gui.style import colored, mono_font, muted
from gui.tasks import run_in_background
from velociraptor import HuntSpec, describe_hunt_query, parse_hunt_parameters, split_csv

OS_CHOICES = [("Any OS", ""), ("Windows", "windows"), ("Linux", "linux"), ("macOS", "darwin")]
EXPIRY_UNITS = [("minutes", 60), ("hours", 3600), ("days", 86400)]


class LaunchDialog(QDialog):
    def __init__(self, mapped_artifacts, hunt_prefix: str, lookups, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Launch hunt")
        self.setMinimumSize(640, 640)
        self.hunt_prefix = hunt_prefix
        self.lookups = lookups
        self.mapped = sorted(mapped_artifacts)
        self._lookup_id = 0

        self.description = QLineEdit(hunt_prefix)
        self.prefix_warning = colored(QLabel(f"Watch mode only exports hunts whose description starts with "
                                             f"{hunt_prefix!r}."), "warning")
        self.prefix_warning.setWordWrap(True)

        self.artifacts = QListWidget()
        for name in self.mapped:
            self._add_artifact(name, mapped=True)
        self.show_all = QCheckBox("Show all server artifacts")
        self.show_all.toggled.connect(self._toggle_all)
        self.artifact_status = muted(QLabel(f"{len(self.mapped)} artifacts with a mapping"))
        artifact_box = QWidget()
        artifact_layout = QVBoxLayout(artifact_box)
        artifact_layout.setContentsMargins(0, 0, 0, 0)
        artifact_layout.addWidget(self.artifacts, 1)
        status_row = QHBoxLayout()
        status_row.addWidget(self.show_all)
        status_row.addStretch(1)
        status_row.addWidget(self.artifact_status)
        artifact_layout.addLayout(status_row)

        self.parameters = QPlainTextEdit()
        self.parameters.setPlaceholderText("KEY=VALUE, one per line; applied to every selected artifact")
        self.parameters.setFixedHeight(self.parameters.fontMetrics().lineSpacing() * 4 + 12)
        self.os_combo = QComboBox()
        for label, _value in OS_CHOICES:
            self.os_combo.addItem(label)
        self.include_labels = QLineEdit()
        self.include_labels.setPlaceholderText("comma-separated, empty = all clients")
        self.exclude_labels = QLineEdit()
        self.exclude_labels.setPlaceholderText("comma-separated")
        self.expires_value = QSpinBox()
        self.expires_value.setRange(1, 999)
        self.expires_value.setValue(1)
        self.expires_unit = QComboBox()
        for label, _seconds in EXPIRY_UNITS:
            self.expires_unit.addItem(label)
        self.expires_unit.setCurrentIndex(1)  # hours
        expiry_row = QWidget()
        expiry_layout = QHBoxLayout(expiry_row)
        expiry_layout.setContentsMargins(0, 0, 0, 0)
        expiry_layout.addWidget(self.expires_value)
        expiry_layout.addWidget(self.expires_unit)
        expiry_layout.addStretch(1)

        form = QFormLayout()
        form.addRow("Description", self.description)
        form.addRow("", self.prefix_warning)
        form.addRow("Artifacts", artifact_box)
        form.addRow("Parameters", self.parameters)
        form.addRow("Target OS", self.os_combo)
        form.addRow("Include labels", self.include_labels)
        form.addRow("Exclude labels", self.exclude_labels)
        form.addRow("Expires in", expiry_row)

        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setFont(mono_font())

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.launch_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.launch_button.setText("Launch")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form, 3)
        layout.addWidget(QLabel("VQL that will run"))
        layout.addWidget(self.preview, 2)
        layout.addWidget(buttons)

        for signal in (self.description.textChanged, self.parameters.textChanged, self.include_labels.textChanged,
                       self.exclude_labels.textChanged, self.os_combo.currentIndexChanged,
                       self.expires_value.valueChanged, self.expires_unit.currentIndexChanged):
            signal.connect(self._refresh)
        self.artifacts.itemChanged.connect(self._refresh)
        self._refresh()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # Focus selects the whole prefix, and the first keystroke would replace it.
        QTimer.singleShot(0, self._focus_description)

    def _focus_description(self) -> None:
        self.description.setFocus()
        self.description.deselect()
        self.description.end(False)

    def _add_artifact(self, name: str, mapped: bool) -> None:
        item = QListWidgetItem(name if mapped else f"{name}   (no mapping — won't be exported)")
        item.setData(Qt.ItemDataRole.UserRole, name)
        item.setData(Qt.ItemDataRole.UserRole + 1, mapped)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Unchecked)
        if not mapped:
            item.setForeground(self.palette().placeholderText())
        self.artifacts.addItem(item)

    def _checked(self) -> list:
        return [self.artifacts.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.artifacts.count())
                if self.artifacts.item(i).checkState() == Qt.CheckState.Checked]

    def spec(self) -> HuntSpec:
        """The hunt to launch; raises ValueError while the form is incomplete."""
        artifacts = self._checked()
        params = parse_hunt_parameters(self.parameters.toPlainText().splitlines())
        return HuntSpec(
            description=self.description.text().strip(),
            artifacts=artifacts,
            parameters={artifact: dict(params) for artifact in artifacts} if params else {},
            os=OS_CHOICES[self.os_combo.currentIndex()][1],
            include_labels=split_csv(self.include_labels.text()),
            exclude_labels=split_csv(self.exclude_labels.text()),
            expires_seconds=self.expires_value.value() * EXPIRY_UNITS[self.expires_unit.currentIndex()][1],
        )

    def _refresh(self, *_args) -> None:
        self.prefix_warning.setHidden(self.description.text().strip().startswith(self.hunt_prefix))
        try:
            text, ok = describe_hunt_query(self.spec()), True
        except ValueError as exc:
            text, ok = f"Not ready: {exc}", False
        self.preview.setPlainText(text)
        self.launch_button.setEnabled(ok)

    def _toggle_all(self, checked: bool) -> None:
        self._lookup_id += 1  # a lookup still running is now stale
        if not checked:
            for i in reversed(range(self.artifacts.count())):
                if not self.artifacts.item(i).data(Qt.ItemDataRole.UserRole + 1):
                    self.artifacts.takeItem(i)
            self.artifact_status.setText(f"{len(self.mapped)} artifacts with a mapping")
            self._refresh()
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
        unmapped = [name for name in names if name not in self.mapped]
        for name in unmapped:
            self._add_artifact(name, mapped=False)
        self.artifacts.blockSignals(False)
        self.artifact_status.setText(f"{len(self.mapped)} with a mapping, {len(unmapped)} without")
