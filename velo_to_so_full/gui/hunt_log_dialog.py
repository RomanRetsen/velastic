# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The saved log of one hunt (<log_dir>/hunts/<hunt ID>.log, written by
velastic_log.HuntFileHandler), coloured like the Activity log. Non-modal;
Refresh re-reads the file."""
import logging
import os
import re

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices, QTextCursor
from PyQt6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit,
                             QPushButton, QVBoxLayout)

from gui.log_view import char_format, line_kind
from gui.style import mono_font, muted
from velastic_log import hunt_log_path

EMPTY_TEXT = "No saved log for this hunt yet."
# A line that starts a record: "2026-12-17 14:03:22 WARNING message".
RECORD_RE = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d (DEBUG|INFO|WARNING|ERROR|CRITICAL) +(.*)$")


def file_line_kinds(lines) -> list:
    """(line, kind) for each line of a saved log. A line that doesn't start
    a record (part of a traceback) takes the kind of the record above it."""
    kind = "info"
    result = []
    for line in lines:
        match = RECORD_RE.match(line)
        if match:
            kind = line_kind(logging.getLevelName(match.group(1)), match.group(2))
        result.append((line, kind))
    return result


class HuntLogDialog(QDialog):
    def __init__(self, hunt_id: str, description: str, log_dir: str, parent=None):
        super().__init__(parent)
        self.path = hunt_log_path(log_dir, hunt_id)
        self.setWindowTitle(f"Log of {hunt_id}" + (f" — {description}" if description else ""))
        self.setModal(False)
        self.resize(900, 500)

        path_label = muted(QLabel(self.path))
        path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setUndoRedoEnabled(False)
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.view.setFont(mono_font())

        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh)
        folder_button = QPushButton("Open folder")
        folder_button.clicked.connect(self._open_folder)
        self.save_button = QPushButton("Save…")
        self.save_button.clicked.connect(self._save_dialog)
        close_button = QPushButton("Close")
        close_button.clicked.connect(self.close)

        buttons = QHBoxLayout()
        buttons.addWidget(self.refresh_button)
        buttons.addWidget(folder_button)
        buttons.addWidget(self.save_button)
        buttons.addStretch(1)
        buttons.addWidget(close_button)
        layout = QVBoxLayout(self)
        layout.addWidget(path_label)
        layout.addWidget(self.view, 1)
        layout.addLayout(buttons)
        self.refresh()

    def refresh(self) -> None:
        try:
            with open(self.path, encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
        except FileNotFoundError:
            self.view.setPlainText(EMPTY_TEXT)
            self.save_button.setEnabled(False)
            return
        except OSError as exc:
            self.view.setPlainText(f"Cannot read {self.path}: {exc}")
            self.save_button.setEnabled(False)
            return
        self.save_button.setEnabled(True)
        self.view.setUpdatesEnabled(False)
        self.view.clear()
        cursor = QTextCursor(self.view.document())
        cursor.beginEditBlock()  # one edit for all lines: far faster than one per line
        for i, (line, kind) in enumerate(file_line_kinds(lines)):
            if i:
                cursor.insertBlock()
            cursor.insertText(line, char_format(kind))
        cursor.endEditBlock()
        self.view.setUpdatesEnabled(True)
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _open_folder(self) -> None:
        folder = os.path.dirname(self.path)
        if not os.path.isdir(folder):
            folder = os.path.dirname(folder)  # hunts/ doesn't exist yet: the log_dir
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def plain_text(self) -> str:
        return self.view.toPlainText()

    def save_to(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.plain_text() + "\n")

    def _save_dialog(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save hunt log", os.path.basename(self.path),
                                              "Log files (*.log *.txt);;All files (*)")
        if path:
            try:
                self.save_to(path)
            except OSError as exc:
                QMessageBox.warning(self, "Hunt log not saved", str(exc))
