# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The log pane. QtLogHandler forwards records of the "velastic" logger
from any thread to the UI thread through a queued signal; LogView shows them
coloured by level, with a filter, auto-scroll, clear and save."""
import logging
import time
from collections import deque

from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import (QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                             QPushButton, QVBoxLayout, QWidget)

import product
from gui.style import COLORS, bold, mono_font
from velastic_log import FIELD_MISMATCH, PROGRESS_LOGGER_NAME

MAX_LINES = 50_000
SUCCESS_PREFIXES = ("exported ", "verified ", "launched hunt ", "saved mapping ")


def line_kind(levelno: int, message: str) -> str:
    if levelno >= logging.ERROR or message.startswith(FIELD_MISMATCH):
        return "error"
    if levelno >= logging.WARNING:
        return "warning"
    if message.startswith(SUCCESS_PREFIXES):
        return "success"
    return "info"


def format_line(created: float, levelno: int, message: str) -> str:
    stamp = time.strftime("%H:%M:%S", time.localtime(created))
    return f"{stamp} {logging.getLevelName(levelno):<7} {message}"


def _char_format(kind: str | None = None) -> QTextCharFormat:
    fmt = QTextCharFormat()
    if kind:
        fmt.setForeground(QColor(COLORS[kind]))
    return fmt


_PLAIN = _char_format()
_FORMATS = {kind: _char_format(kind) for kind in ("error", "warning", "success")}


def char_format(kind: str) -> QTextCharFormat:
    """The text format the log uses for a line of this kind."""
    return _FORMATS.get(kind, _PLAIN)


class LogBridge(QObject):
    record = pyqtSignal(float, int, str)  # created, levelno, message


class QtLogHandler(logging.Handler):
    """Create it on the UI thread. Per-batch progress records are dropped:
    the progress bar shows those."""

    def __init__(self):
        super().__init__()
        self.bridge = LogBridge()

    def emit(self, record: logging.LogRecord) -> None:
        if record.name == PROGRESS_LOGGER_NAME:
            return
        try:
            message = record.getMessage()
            if record.exc_info:
                message += "\n" + logging.Formatter().formatException(record.exc_info)
            self.bridge.record.emit(record.created, record.levelno, message)
        except Exception:
            self.handleError(record)


class LogView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._entries = deque(maxlen=MAX_LINES)  # (text, kind), unfiltered
        self._filter = ""

        title = bold(QLabel("Activity log"))
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter log…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setMinimumWidth(180)
        # Re-rendering 50k lines takes a moment: wait until typing pauses.
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(200)
        self._filter_timer.timeout.connect(lambda: self.set_filter(self.filter_edit.text()))
        self.filter_edit.textChanged.connect(lambda _text: self._filter_timer.start())
        self.autoscroll = QCheckBox("Auto-scroll")
        self.autoscroll.setChecked(True)
        clear_button = QPushButton("Clear")
        clear_button.clicked.connect(self.clear)
        save_button = QPushButton("Save…")
        save_button.clicked.connect(self._save_dialog)

        bar = QHBoxLayout()
        bar.addWidget(title)
        bar.addStretch(1)
        bar.addWidget(self.filter_edit)
        bar.addWidget(self.autoscroll)
        bar.addWidget(clear_button)
        bar.addWidget(save_button)

        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setUndoRedoEnabled(False)
        self.view.setMaximumBlockCount(MAX_LINES)
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.view.setFont(mono_font())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(bar)
        layout.addWidget(self.view, 1)

    def append(self, created: float, levelno: int, message: str) -> None:
        text = format_line(created, levelno, message)
        kind = line_kind(levelno, message)
        self._entries.append((text, kind))
        if self._matches(text):
            self._write(text, kind)
            self._scroll()

    def set_filter(self, text: str) -> None:
        if self.filter_edit.text() != text:
            self.filter_edit.blockSignals(True)
            self.filter_edit.setText(text)
            self.filter_edit.blockSignals(False)
        self._filter_timer.stop()
        self._filter = text.strip().lower()
        self.view.setUpdatesEnabled(False)
        self.view.clear()
        cursor = QTextCursor(self.view.document())
        cursor.beginEditBlock()  # one edit for all lines: far faster than one per line
        first = True
        for line, kind in self._entries:
            if self._matches(line):
                if not first:
                    cursor.insertBlock()
                cursor.insertText(line, _FORMATS.get(kind, _PLAIN))
                first = False
        cursor.endEditBlock()
        self.view.setUpdatesEnabled(True)
        self._scroll()

    def clear(self) -> None:
        self._entries.clear()
        self.view.clear()

    def save_to(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            f.writelines(line + "\n" for line, _kind in self._entries)

    def plain_text(self) -> str:
        return self.view.toPlainText()

    def _matches(self, text: str) -> bool:
        return not self._filter or self._filter in text.lower()

    def _write(self, text: str, kind: str) -> None:
        cursor = QTextCursor(self.view.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not self.view.document().isEmpty():
            cursor.insertBlock()
        cursor.insertText(text, _FORMATS.get(kind, _PLAIN))

    def _scroll(self) -> None:
        if self.autoscroll.isChecked():
            bar = self.view.verticalScrollBar()
            bar.setValue(bar.maximum())

    def _save_dialog(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save log", product.current().files["log"],
                                              "Log files (*.log *.txt);;All files (*)")
        if path:
            self.save_to(path)
