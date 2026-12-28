# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Export hunt…: export one finished hunt now by ID, whatever its
description (like velastic_cli.py --hunt)."""
from PyQt6.QtCore import QRegularExpression, Qt
from PyQt6.QtGui import QRegularExpressionValidator
from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout

from gui.search import SearchBox, filter_list
from gui.style import colored, muted
from gui.tasks import run_in_background


class ExportDialog(QDialog):
    def __init__(self, lookups, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Export hunt")
        self.setMinimumSize(560, 420)

        intro = QLabel("Export one finished hunt now, whatever its description. It is then recorded as "
                       "exported, so watch mode won't export it again.")
        intro.setWordWrap(True)
        self.id_edit = QLineEdit()
        self.id_edit.setPlaceholderText("H.XXXXXXXX")
        self.id_edit.setValidator(QRegularExpressionValidator(QRegularExpression(r"H\.[A-Za-z0-9]+")))
        self.search = SearchBox("Search by hunt ID, description or artifact")
        self.search.textChanged.connect(lambda text: filter_list(self.list, text))
        self.list = QListWidget()
        self.list.itemSelectionChanged.connect(self._picked)
        self.list.itemDoubleClicked.connect(lambda _item: self.ok_button.isEnabled() and self.accept())
        self.status = muted(QLabel("Loading finished hunts…"))

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_button.setText("Export")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(QLabel("Hunt ID"))
        layout.addWidget(self.id_edit)
        layout.addWidget(QLabel("…or pick a finished hunt"))
        layout.addWidget(self.search)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.status)
        layout.addWidget(buttons)

        self.id_edit.textChanged.connect(self._update)
        self._update()
        run_in_background(lookups.finished_hunts, on_done=self._show_hunts, on_error=self._lookup_failed)

    def _lookup_failed(self, message: str) -> None:
        self.status.setText(f"Could not list hunts: {message}")
        colored(self.status, "error")

    def _show_hunts(self, hunts) -> None:
        for hunt_id, description, artifacts in hunts:
            item = QListWidgetItem(f"{hunt_id}   {description}\n{', '.join(artifacts)}")
            item.setData(Qt.ItemDataRole.UserRole, hunt_id)
            self.list.addItem(item)
        filter_list(self.list, self.search.text())
        self.status.setText(f"{len(hunts)} finished hunt{'' if len(hunts) == 1 else 's'}")

    def _picked(self) -> None:
        item = self.list.currentItem()
        if item is not None:
            self.id_edit.setText(item.data(Qt.ItemDataRole.UserRole))

    def _update(self, *_args) -> None:
        self.ok_button.setEnabled(self.id_edit.hasAcceptableInput())

    def hunt_id(self) -> str:
        return self.id_edit.text().strip()
