# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The network map as a table, and that table as a CSV file. The rows come
from network_map.table_rows()."""
import csv

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, pyqtSignal
from PyQt6.QtWidgets import QAbstractItemView, QTableView

from network_map import COLUMNS, sort_key

MAX_COLUMN_WIDTH = 260


class _RowsModel(QAbstractTableModel):
    SORT = Qt.ItemDataRole.UserRole

    def __init__(self):
        super().__init__()
        self.rows = []

    def show(self, rows: list) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(COLUMNS)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole, self.SORT):
            return None
        value = self.rows[index.row()].values[index.column()]
        return sort_key(COLUMNS[index.column()], value) if role == self.SORT else value

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return COLUMNS[section]
        return None


class MapTable(QTableView):
    node_picked = pyqtSignal(str, str)  # "host" or "device" and its key

    def __init__(self):
        super().__init__()
        self._model = _RowsModel()
        self._sorted = QSortFilterProxyModel()
        self._sorted.setSourceModel(self._model)
        self._sorted.setSortRole(_RowsModel.SORT)
        self.setModel(self._sorted)
        self.setSortingEnabled(True)
        self.sortByColumn(-1, Qt.SortOrder.AscendingOrder)  # as delivered, until a title is clicked
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.verticalHeader().hide()
        self.selectionModel().currentRowChanged.connect(lambda index, _old: self._pick(index))
        self.clicked.connect(self._pick)  # the current row again, after something else was picked on the map

    def show_rows(self, rows: list) -> None:
        first = not self._model.rows
        self._model.show(rows)
        if first:  # later the widths are the user's
            self.resizeColumnsToContents()
            for column in range(len(COLUMNS)):
                self.setColumnWidth(column, min(self.columnWidth(column), MAX_COLUMN_WIDTH))

    def shown_rows(self) -> list:
        """The rows in the order on the screen."""
        return [self._row(self._sorted.index(i, 0)) for i in range(self._sorted.rowCount())]

    def _row(self, index):
        return self._model.rows[self._sorted.mapToSource(index).row()]

    def _pick(self, index) -> None:
        if index.isValid():
            self.node_picked.emit(*self._row(index).node)


def _safe(value: str) -> str:
    """Endpoints choose their names: one like "=cmd|..." mustn't run as a
    formula when the file is opened in a spreadsheet."""
    return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def write_csv(path: str, rows: list) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as f:  # with a BOM, for Excel
        writer = csv.writer(f)
        writer.writerow(COLUMNS)
        writer.writerows([_safe(value) for value in row.values] for row in rows)
