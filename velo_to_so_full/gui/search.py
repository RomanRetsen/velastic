# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Keyword search wherever an artifact or hunt is picked, as in Velociraptor:
every word must occur, in any order, in the name or description."""
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QLineEdit, QListWidget, QListWidgetItem,
                             QVBoxLayout)

SEARCH_ROLE = Qt.ItemDataRole.UserRole + 10  # text searched besides what the item shows
TYPED_ROLE = Qt.ItemDataRole.UserRole + 11   # the item stands for the text typed, not an existing name


def matches(query: str, text: str) -> bool:
    text = text.lower()
    return all(word in text for word in query.lower().split())


def filter_list(widget: QListWidget, query: str) -> int:
    """Hide the items that don't match; ticked ones always stay visible, so
    nothing is selected unseen. Returns how many match."""
    count = 0
    for i in range(widget.count()):
        item = widget.item(i)
        found = matches(query, f"{item.text()} {item.data(SEARCH_ROLE) or ''}")
        count += found
        ticked = item.data(Qt.ItemDataRole.CheckStateRole) is not None and item.checkState() == Qt.CheckState.Checked
        item.setHidden(not found and not ticked)
    return count


class SearchBox(QLineEdit):
    """Enter never presses the dialog's default button (it could launch a
    hunt); Escape first clears the text."""

    def __init__(self, placeholder: str, parent=None):
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.setClearButtonEnabled(True)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.returnPressed.emit()
        elif event.key() == Qt.Key.Key_Escape and self.text():
            self.clear()
        else:
            super().keyPressEvent(event)
            return
        event.accept()


class _PickBox(SearchBox):
    """Up, Down and the page keys move through the list below."""

    def __init__(self, target: QListWidget):
        super().__init__("Type keywords, e.g. windows pslist")
        self._target = target

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            self._target.keyPressEvent(event)
        else:
            super().keyPressEvent(event)


class PickDialog(QDialog):
    """Pick one of `items`, [(text, more text to search)]. With `accept_typed`,
    a typed name it approves can be picked too."""

    def __init__(self, title: str, items, parent=None, accept_typed=None, popup: bool = False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self._accept_typed = accept_typed
        self.list = QListWidget()
        self.list.setUniformItemSizes(True)
        self.search = _PickBox(self.list)
        self._names = {text for text, _more in items}
        for text, more in items:
            item = QListWidgetItem(text)
            item.setData(SEARCH_ROLE, more)
            item.setToolTip(more)
            self.list.addItem(item)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self._choose)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.search)
        layout.addWidget(self.list, 1)
        layout.addWidget(buttons)
        if popup:  # under a combo box: a click picks, a click elsewhere closes
            self.setWindowFlags(Qt.WindowType.Popup)
            layout.setContentsMargins(4, 4, 4, 4)
            buttons.hide()
            self.list.itemClicked.connect(lambda _item: self._choose())
        else:
            self.setMinimumSize(560, 460)
            self.list.itemDoubleClicked.connect(lambda _item: self._choose())
        self.search.returnPressed.connect(self._choose)
        self.search.textChanged.connect(self._filter)
        self.list.currentItemChanged.connect(lambda *_args: self.ok_button.setEnabled(self.picked() is not None))
        self._filter()
        self.search.setFocus()

    def picked_row(self) -> int:
        """The picked item's index in `items`, or -1."""
        item = self.list.currentItem()
        if item is None or item.isHidden() or item.data(TYPED_ROLE):
            return -1
        return self.list.row(item)

    def picked(self):
        item = self.list.currentItem()
        if item is None or item.isHidden():
            return None
        return item.data(TYPED_ROLE) or item.text()

    def set_current(self, row: int) -> None:
        self.list.setCurrentRow(row)
        self.list.scrollToItem(self.list.currentItem(), QListWidget.ScrollHint.PositionAtCenter)

    def _filter(self, *_args) -> None:
        last = self.list.item(self.list.count() - 1)
        if last is not None and last.data(TYPED_ROLE):
            self.list.takeItem(self.list.count() - 1)
        typed = self.search.text().strip()
        filter_list(self.list, typed)
        if typed and self._accept_typed and typed not in self._names and self._accept_typed(typed):
            item = QListWidgetItem(f"New name: {typed}")
            item.setData(TYPED_ROLE, typed)
            self.list.addItem(item)
        first = next((i for i in range(self.list.count()) if not self.list.item(i).isHidden()), -1)
        self.list.setCurrentRow(first)
        self.ok_button.setEnabled(self.picked() is not None)

    def _choose(self) -> None:
        if self.picked() is not None:
            self.accept()


class SearchCombo(QComboBox):
    """A combo box whose drop-down has a search box above the list."""

    def __init__(self, title: str, more_text=lambda _text: "", parent=None):
        """`more_text(item text)`: more to search, such as a description."""
        super().__init__(parent)
        self._title = title
        self._more_text = more_text
        self.popup = None

    def showPopup(self) -> None:
        if not self.count():
            return
        texts = [self.itemText(i) for i in range(self.count())]
        self.popup = PickDialog(self._title, [(text, self._more_text(text)) for text in texts], self, popup=True)
        self.popup.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.popup.set_current(self.currentIndex())
        self.popup.accepted.connect(self._picked)
        self.popup.resize(max(self.width(), 420), 380)
        self.popup.move(self.mapToGlobal(QPoint(0, self.height())))
        self.popup.show()
        self.popup.search.setFocus()

    def _picked(self) -> None:
        row = self.popup.picked_row()
        if row >= 0:
            self.setCurrentIndex(row)
