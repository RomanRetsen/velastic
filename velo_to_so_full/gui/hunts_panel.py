# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Side panel: hunts already processed (from state.json), newest first;
optionally also the hunts the last poll found waiting (not finished yet, or
no mapping for their artifacts). Double-click opens a hunt's saved log."""
import datetime

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                             QListWidgetItem, QMenu, QPushButton, QVBoxLayout, QWidget)

import product
from gui.search import matches
from gui.style import COLORS, bold, dot_icon, dot_pixmap, muted
from schedule import SCHEDULED_PART
from state import ProcessedHunt, StateError, load_state, processed_hunts
from velastic_log import log

DESCRIPTION_ROLE = Qt.ItemDataRole.UserRole + 1
SKIPPED_ROLE = Qt.ItemDataRole.UserRole + 2  # how many of its results the user skipped

# (status, label, tooltip) for every colour the list uses.
LEGEND = (
    ("exported", "Exported", "Exported and verified"),
    ("mismatch", "Fields missing", "Exported, but some mapped fields are not in the results: "
                                   "re-check the mapping, field names may have changed"),
    ("retrying", "Retrying", "Verification or field check failed; tried again at the next poll"),
    ("failed", "Failed", f"Not retried any more: too many attempts, or {product.current().server} refused some rows"),
    ("skipped", "Skipped", "You chose not to export its results, which have no mapping (right-click: Undo skip)"),
    ("pending", "Waiting", "Not finished yet, or no mapping (shown with \"Show waiting hunts\")"),
)


def format_when(iso: str) -> str:
    if not iso:
        return ""
    try:
        when = datetime.datetime.fromisoformat(iso).astimezone()
    except ValueError:
        return iso
    if when.date() == datetime.datetime.now().astimezone().date():
        return when.strftime("%H:%M")
    return when.strftime("%b %d %H:%M")


def _status_detail(hunt: ProcessedHunt) -> str:
    skips = f", {hunt.skipped} skipped" if hunt.skipped else ""
    if hunt.status == "exported":
        return "exported" + skips
    if hunt.status == "mismatch":
        return "exported, fields missing" + skips
    if hunt.status == "skipped":
        return "skipped"
    if hunt.status == "retrying":
        return f"retrying after {hunt.attempts} failed verification{'s' if hunt.attempts != 1 else ''}"
    if hunt.status == "failed":
        return f"failed after {hunt.attempts} attempt{'s' if hunt.attempts != 1 else ''}"
    return f"waiting: {hunt.reason}"


def item_text(hunt: ProcessedHunt, scheduled: bool = False) -> str:
    details = [part for part in (hunt.description, _status_detail(hunt), format_when(hunt.when)) if part]
    return f"{hunt.hunt_id}{'  ⏱' if scheduled else ''}\n{' · '.join(details)}"


class HuntsPanel(QWidget):
    reexport_requested = pyqtSignal(str)
    reset_requested = pyqtSignal(str)
    undo_skip_requested = pyqtSignal(str)
    show_missing = pyqtSignal()  # reopen the missing-mappings dialog
    show_in_log = pyqtSignal(str)
    show_hunt_log = pyqtSignal(str, str)  # hunt ID, description

    def __init__(self, parent=None):
        super().__init__(parent)
        self._processed = []
        self._pending = []
        self._scheduled_prefix = None
        self._state_error = ""  # the last one logged

        title = bold(QLabel("Processed hunts"))
        self.count_label = muted(QLabel("0"))
        header = QHBoxLayout()
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self.count_label)

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter hunts…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._rebuild)

        self.show_pending = QCheckBox("Show waiting hunts")
        self.show_pending.setToolTip("Also list prefixed hunts the last poll found not finished yet, "
                                     "or without a mapping for their artifacts")
        self.show_pending.toggled.connect(self._rebuild)

        self.missing_button = QPushButton()
        self.missing_button.setToolTip("Finished hunts that wait until you map or skip some of their results")
        self.missing_button.clicked.connect(lambda: self.show_missing.emit())
        self.missing_button.hide()

        self.list = QListWidget()
        self.list.setAlternatingRowColors(True)
        self.list.setWordWrap(True)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        self.list.itemDoubleClicked.connect(self._ask_hunt_log)

        self.legend = QWidget()
        grid = QGridLayout(self.legend)
        grid.setContentsMargins(0, 2, 0, 2)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(2)
        for i, (status, text, tip) in enumerate(LEGEND):
            dot, label = QLabel(), muted(QLabel(text))
            dot.setPixmap(dot_pixmap(COLORS[status], 10))
            for widget, column in ((dot, i % 2 * 2), (label, i % 2 * 2 + 1)):
                widget.setToolTip(tip)
                grid.addWidget(widget, i // 2, column)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(header)
        layout.addWidget(self.filter_edit)
        layout.addWidget(self.show_pending)
        layout.addWidget(self.missing_button)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.legend)

    def load_state_file(self, path: str) -> None:
        try:
            state = load_state(path)
        except StateError as exc:
            if str(exc) != self._state_error:  # once, not after every job; the list stays as it was
                self._state_error = str(exc)
                log.error(str(exc))
            return
        self._state_error = ""
        self.set_processed(processed_hunts(state))

    def set_missing_count(self, count: int) -> None:
        self.missing_button.setText(f"Missing mappings ({count})…")
        self.missing_button.setVisible(count > 0)

    def set_processed(self, hunts) -> None:
        self._processed = list(hunts)
        self._rebuild()

    def set_pending(self, pending) -> None:
        self._pending = [ProcessedHunt(hunt_id, "pending", description, "", 0, reason)
                         for hunt_id, description, reason in pending]
        self._rebuild()

    def set_hunt_prefix(self, prefix: str) -> None:
        """Hunts whose description continues with "scheduled_" get a ⏱."""
        self._scheduled_prefix = prefix + SCHEDULED_PART
        self._rebuild()

    def _is_scheduled(self, hunt: ProcessedHunt) -> bool:
        return self._scheduled_prefix is not None and hunt.description.startswith(self._scheduled_prefix)

    def hunt_ids(self) -> list:
        return [self._hunt_of(self.list.item(i))[0] for i in range(self.list.count())]

    def _rebuild(self, *_args) -> None:
        processed_ids = {h.hunt_id for h in self._processed}
        pending = ([h for h in self._pending if h.hunt_id not in processed_ids]
                   if self.show_pending.isChecked() else [])
        needle = self.filter_edit.text()
        current = self.list.currentItem()
        selected = self._hunt_of(current)[0] if current is not None else None
        scroll = self.list.verticalScrollBar().value()
        self.list.clear()
        for hunt in pending + self._processed:
            if not matches(needle, f"{hunt.hunt_id} {hunt.description}"):
                continue
            item = QListWidgetItem(dot_icon(COLORS.get(hunt.status, COLORS["unknown"])),
                                   item_text(hunt, self._is_scheduled(hunt)))
            item.setData(Qt.ItemDataRole.UserRole, (hunt.hunt_id, hunt.status))
            item.setData(DESCRIPTION_ROLE, hunt.description)
            item.setData(SKIPPED_ROLE, hunt.skipped)
            if hunt.reason:
                item.setToolTip(hunt.reason)
            self.list.addItem(item)
            if hunt.hunt_id == selected:
                self.list.setCurrentItem(item)
        self.list.verticalScrollBar().setValue(scroll)
        self.count_label.setText(str(len(self._processed)))

    @staticmethod
    def _hunt_of(item) -> tuple:
        return item.data(Qt.ItemDataRole.UserRole)

    def _ask_hunt_log(self, item) -> None:
        self.show_hunt_log.emit(self._hunt_of(item)[0], item.data(DESCRIPTION_ROLE) or "")

    def _menu(self, pos) -> None:
        item = self.list.itemAt(pos)
        if item is None:
            return
        hunt_id, status = self._hunt_of(item)
        menu = QMenu(self)
        copy_action = menu.addAction("Copy hunt ID")
        hunt_log_action = menu.addAction("Show hunt log…")
        log_action = menu.addAction("Show in log")
        menu.addSeparator()
        export_action = menu.addAction("Export again")
        export_action.setEnabled(status not in ("pending", "skipped"))
        reset_action = menu.addAction("Retry at next poll")
        reset_action.setEnabled(status in ("failed", "retrying"))
        undo_action = menu.addAction("Undo skip")
        undo_action.setEnabled(bool(item.data(SKIPPED_ROLE)))
        chosen = menu.exec(self.list.viewport().mapToGlobal(pos))
        if chosen is copy_action:
            QGuiApplication.clipboard().setText(hunt_id)
        elif chosen is hunt_log_action:
            self._ask_hunt_log(item)
        elif chosen is log_action:
            self.show_in_log.emit(hunt_id)
        elif chosen is export_action:
            self.reexport_requested.emit(hunt_id)
        elif chosen is reset_action:
            self.reset_requested.emit(hunt_id)
        elif chosen is undo_action:
            self.undo_skip_requested.emit(hunt_id)
