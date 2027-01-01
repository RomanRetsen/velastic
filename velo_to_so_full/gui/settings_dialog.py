# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Settings dialog: every option from config.OPTIONS, one tab per group,
with connection tests. Apply and Save both take effect at once; Save also
writes the settings file (never the password)."""
from PyQt6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                             QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QTabWidget, QToolButton,
                             QVBoxLayout, QWidget)

import config
from gui.lookups import es_check, velo_check
from gui.style import colored, muted
from gui.tasks import run_in_background

LABELS = {
    "config": "API client config", "es_url": "URL", "es_user": "User", "es_password": "Password",
    "es_verify_certs": "Verify TLS certificate", "es_ca_file": "CA certificate file", "es_timeout": "Request timeout",
    "allow_sensitive": "Export sensitive data",
    "kibana_url": "URL", "rules_prefix": "Rule name prefix", "rules_dir": "Rules directory",
    "poll_interval": "Poll interval", "hunt_prefix": "Hunt prefix",
    "auto_stop": "Stop answered hunts", "max_attempts": "Max verification attempts",
    "state_file": "State file", "schedules_file": "Schedules file", "presets_file": "Presets file",
    "mappings_dir": "Mappings directory", "log_dir": "Log directory",
    "chunk_size": "Bulk chunk size", "es_workers": "Parallel bulk requests",
    "velo_timeout": "Velociraptor query timeout",
}
PATH_KINDS = {"config": "open", "es_ca_file": "open", "state_file": "save", "schedules_file": "save", "presets_file": "save",
              "mappings_dir": "dir", "log_dir": "dir", "rules_dir": "dir"}
SPINS = {  # name: (minimum, maximum, suffix)
    "poll_interval": (10, 7 * 86400, " s"),
    "max_attempts": (1, 100, ""),
    "chunk_size": (1, 100_000, " rows"),
    "es_workers": (1, 16, ""),
    "velo_timeout": (1, 7 * 86400, " s"),
}
REQUIRED_PATHS = ("config", "state_file", "schedules_file", "presets_file", "mappings_dir", "log_dir")
OPTIONAL_TEXT = {"es_url", "es_ca_file", "es_user", "es_password", "kibana_url"}  # empty means "not set"


class SettingsDialog(QDialog):
    def __init__(self, values: dict, settings_path: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(620)
        self.persist = False
        self.editors = {}

        tabs = QTabWidget()
        self._test_labels = {}
        self._test_serial = {}
        for group in config.GROUPS:
            page = QWidget()
            form = QFormLayout(page)
            for option in config.OPTIONS:
                if option.group == group:
                    form.addRow(LABELS[option.name], self._editor(option, values.get(option.name)))
            if group == "Velociraptor":
                form.addRow("", self._test_row("velo", "Test Velociraptor connection"))
            elif group == config.SERVER_GROUP:
                form.addRow("", self._test_row("es", f"Test {config.TOOL.server} connection"))
            tabs.addTab(page, group)

        self.error_label = colored(QLabel(), "error")
        self.error_label.setWordWrap(True)
        note = muted(QLabel("Apply and Save both take effect right away (a running export finishes "
                            "with the previous values). Save also writes them to "
                            f"{settings_path} for the next start; the password is never saved."))
        note.setWordWrap(True)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Apply
                                   | QDialogButtonBox.StandardButton.Cancel)
        self.save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        self.apply_button = buttons.button(QDialogButtonBox.StandardButton.Apply)
        self.save_button.clicked.connect(lambda: self._finish(True))
        self.apply_button.clicked.connect(lambda: self._finish(False))
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(tabs, 1)
        layout.addWidget(self.error_label)
        layout.addWidget(note)
        layout.addWidget(buttons)
        self._validate()

    def _editor(self, option, value) -> QWidget:
        name = option.name
        if option.type is bool:
            widget = QCheckBox()
            widget.setChecked(bool(value))
            widget.setToolTip(option.help)
            widget.toggled.connect(self._validate)
            self.editors[name] = widget
            return widget
        if option.type is int:
            low, high, suffix = SPINS[name]
            widget = QSpinBox()
            # Cover the stored value, so one set outside the usual range isn't clamped silently.
            widget.setRange(min(low, int(value)), max(high, int(value)))
            widget.setSuffix(suffix)
            widget.setValue(int(value))
            widget.valueChanged.connect(self._validate)
            self.editors[name] = widget
            return widget
        if option.type is float:
            widget = QDoubleSpinBox()
            widget.setRange(min(0.1, float(value)), max(86400.0, float(value)))
            widget.setDecimals(1)
            widget.setSuffix(" s")
            widget.setValue(float(value))
            widget.valueChanged.connect(self._validate)
            self.editors[name] = widget
            return widget
        edit = QLineEdit("" if value is None else str(value))
        edit.setToolTip(option.help)
        if name == "es_password":
            edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.setPlaceholderText("not saved; asked for when needed")
        edit.textChanged.connect(self._validate)
        self.editors[name] = edit
        if name not in PATH_KINDS:
            return edit
        row = QWidget()
        box = QHBoxLayout(row)
        box.setContentsMargins(0, 0, 0, 0)
        browse = QToolButton()
        browse.setText("…")
        browse.clicked.connect(lambda: self._browse(name))
        box.addWidget(edit, 1)
        box.addWidget(browse)
        return row

    def _test_row(self, side: str, text: str) -> QWidget:
        row = QWidget()
        box = QHBoxLayout(row)
        box.setContentsMargins(0, 0, 0, 0)
        button = QPushButton(text)
        label = QLabel()
        label.setWordWrap(True)
        button.clicked.connect(lambda: self._test(side, button, label))
        box.addWidget(button)
        box.addWidget(label, 1)
        self._test_labels[side] = label
        return row

    def _browse(self, name: str) -> None:
        edit = self.editors[name]
        kind = PATH_KINDS[name]
        if kind == "dir":
            path = QFileDialog.getExistingDirectory(self, LABELS[name], edit.text())
        elif kind == "save":
            path, _ = QFileDialog.getSaveFileName(self, LABELS[name], edit.text(), "JSON (*.json);;All files (*)")
        else:
            kinds = "Certificates (*.pem *.crt)" if name == "es_ca_file" else "YAML (*.yaml *.yml)"
            path, _ = QFileDialog.getOpenFileName(self, LABELS[name], edit.text(), f"{kinds};;All files (*)")
        if path:
            edit.setText(path)

    def values(self) -> dict:
        values = {}
        for option in config.OPTIONS:
            widget = self.editors[option.name]
            if option.type is bool:
                values[option.name] = widget.isChecked()
            elif option.type in (int, float):
                values[option.name] = widget.value()
            else:
                text = widget.text() if option.name in ("es_password", "hunt_prefix") else widget.text().strip()
                values[option.name] = None if (option.name in OPTIONAL_TEXT and not text) else text
        return values

    def _validate(self, *_args) -> None:
        values = self.values()
        errors = [f"{LABELS[name]} is required" for name in REQUIRED_PATHS if not values[name]]
        errors += config.validate(values)
        self.error_label.setText("\n".join(errors))
        self.save_button.setEnabled(not errors)
        self.apply_button.setEnabled(not errors)

    def _test(self, side: str, button: QPushButton, label: QLabel) -> None:
        button.setEnabled(False)
        label.setText("Testing…")
        muted(label)
        v = self.values()
        self._test_serial[side] = serial = self._test_serial.get(side, 0) + 1

        def done(detail):
            if serial != self._test_serial[side]:
                return
            button.setEnabled(True)
            label.setText(f"OK: {detail}")
            colored(label, "success")

        def failed(message):
            if serial != self._test_serial[side]:
                return
            button.setEnabled(True)
            label.setText(f"Failed: {message}")
            colored(label, "error")

        if side == "velo":
            run_in_background(velo_check, v["config"], on_done=done, on_error=failed)
        else:
            run_in_background(es_check, v["es_url"], v["es_user"], v["es_password"], v["es_verify_certs"],
                              v["es_timeout"], v["es_ca_file"], on_done=done, on_error=failed)

    def _finish(self, persist: bool) -> None:
        self.persist = persist
        self.accept()
