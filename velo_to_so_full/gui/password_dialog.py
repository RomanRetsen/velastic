# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Asks for the Elasticsearch user and password when neither --es-password
nor VELO_ES_PASSWORD gave one. The password stays in memory only."""
from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QVBoxLayout

import product
from gui.style import muted


class PasswordDialog(QDialog):
    def __init__(self, user: str = "", url: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{product.current().server} sign-in")
        intro = QLabel(f"Sign in to {url or product.current().server}.")
        note = muted(QLabel("The password is kept in memory only and never saved."))
        self.user_edit = QLineEdit(user)
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)

        form = QFormLayout()
        form.addRow("User", self.user_edit)
        form.addRow("Password", self.password_edit)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addWidget(buttons)

        self.user_edit.textChanged.connect(self._update)
        self.password_edit.textChanged.connect(self._update)
        self._update()
        (self.password_edit if user else self.user_edit).setFocus()

    def _update(self, *_args) -> None:
        self.ok_button.setEnabled(bool(self.user_edit.text().strip() and self.password_edit.text()))

    def credentials(self) -> tuple:
        return self.user_edit.text().strip(), self.password_edit.text()
