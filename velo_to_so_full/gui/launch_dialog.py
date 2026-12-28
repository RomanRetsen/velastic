# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Launch hunt…: start a new hunt whose description carries the export
prefix, so watch mode exports it once it finishes. Shows the exact VQL that
will run."""
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QPlainTextEdit, QVBoxLayout

from gui.hunt_form import HuntForm
from gui.style import colored, mono_font
from velociraptor import HuntSpec, describe_hunt_query, parse_hunt_parameters


class LaunchDialog(QDialog):
    def __init__(self, mapped_artifacts, hunt_prefix: str, lookups, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Launch hunt")
        self.setMinimumSize(640, 640)
        self.hunt_prefix = hunt_prefix

        self.description = QLineEdit(hunt_prefix)
        self.prefix_warning = colored(QLabel(f"Watch mode only exports hunts whose description starts with "
                                             f"{hunt_prefix!r}."), "warning")
        self.prefix_warning.setWordWrap(True)

        self.hunt_form = HuntForm(mapped_artifacts, lookups, self)
        # The names the rest of this dialog uses.
        self.artifacts, self.show_all = self.hunt_form.artifacts, self.hunt_form.show_all
        self.os_combo, self.artifact_status = self.hunt_form.os_combo, self.hunt_form.artifact_status
        self.include_labels, self.exclude_labels = self.hunt_form.include_labels, self.hunt_form.exclude_labels
        self.expires_value, self.expires_unit = self.hunt_form.expires_value, self.hunt_form.expires_unit

        self.parameters = QPlainTextEdit()
        self.parameters.setPlaceholderText("KEY=VALUE, one per line; applied to every selected artifact")
        self.parameters.setFixedHeight(self.parameters.fontMetrics().lineSpacing() * 4 + 12)

        form = QFormLayout()
        form.addRow("Description", self.description)
        form.addRow("", self.prefix_warning)
        form.addRow("Artifacts", self.hunt_form.artifact_box)
        form.addRow("Parameters", self.parameters)
        self.hunt_form.add_target_rows(form)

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

        for signal in (self.description.textChanged, self.parameters.textChanged, self.hunt_form.changed):
            signal.connect(self._refresh)
        self._refresh()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # Focus selects the whole prefix, and the first keystroke would replace it.
        QTimer.singleShot(0, self._focus_description)

    def _focus_description(self) -> None:
        self.description.setFocus()
        self.description.deselect()
        self.description.end(False)

    def spec(self) -> HuntSpec:
        """The hunt to launch; raises ValueError while the form is incomplete."""
        artifacts = self.hunt_form.checked()
        include_labels, exclude_labels = self.hunt_form.labels()
        params = parse_hunt_parameters(self.parameters.toPlainText().splitlines())
        return HuntSpec(
            description=self.description.text().strip(), artifacts=artifacts,
            parameters={artifact: dict(params) for artifact in artifacts} if params else {},
            os=self.hunt_form.os(), include_labels=include_labels, exclude_labels=exclude_labels,
            expires_seconds=self.hunt_form.expires_seconds())

    def _refresh(self, *_args) -> None:
        self.prefix_warning.setHidden(self.description.text().strip().startswith(self.hunt_prefix))
        try:
            text, ok = describe_hunt_query(self.spec()), True
        except ValueError as exc:
            text, ok = f"Not ready: {exc}", False
        self.preview.setPlainText(text)
        self.launch_button.setEnabled(ok)
