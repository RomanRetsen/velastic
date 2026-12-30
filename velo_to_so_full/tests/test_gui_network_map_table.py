# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import csv

import pytest
from PyQt6.QtCore import Qt

import network_map as nm
from gui.network_map_table import MapTable, write_csv

IP, NAME = nm.COLUMNS.index("IP"), nm.COLUMNS.index("Name")


def table_row(name, ip):
    values = [""] * len(nm.COLUMNS)
    values[NAME], values[IP] = name, ip
    return nm.TableRow(("host", f"C.{name}"), tuple(values))


@pytest.fixture
def table(qtbot):
    widget = MapTable()
    qtbot.addWidget(widget)
    widget.show_rows([table_row("b", "10.0.0.10"), table_row("a", "10.0.0.2"), table_row("c", "9.0.0.1")])
    return widget


def names(table):
    return [shown.values[NAME] for shown in table.shown_rows()]


def test_rows_keep_their_order_until_a_title_is_clicked(table):
    assert names(table) == ["b", "a", "c"]
    table.sortByColumn(IP, Qt.SortOrder.AscendingOrder)
    assert names(table) == ["c", "a", "b"]
    table.show_rows([table_row("d", "10.0.0.3"), table_row("a", "10.0.0.2")])
    assert names(table) == ["a", "d"]  # new rows keep the order chosen


def test_picking_a_row_names_its_node(table, qtbot):
    table.sortByColumn(IP, Qt.SortOrder.AscendingOrder)
    with qtbot.waitSignal(table.node_picked) as picked:
        table.selectRow(0)
    assert picked.args == ["host", "C.c"]


def test_clicking_the_current_row_picks_it_again(table, qtbot):
    table.selectRow(0)
    with qtbot.waitSignal(table.node_picked) as picked:
        table.clicked.emit(table.model().index(0, 0))
    assert picked.args == ["host", "C.b"]


def test_new_rows_pick_nothing(table, qtbot):
    table.selectRow(0)
    with qtbot.assertNotEmitted(table.node_picked):
        table.show_rows([table_row("d", "10.0.0.3")])


def test_the_csv_has_the_titles_and_the_rows_in_order(tmp_path):
    path = tmp_path / "map.csv"
    write_csv(str(path), [table_row("Büro, 2", "10.0.0.2"), table_row("a", "10.0.0.1")])
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")  # Excel reads it as UTF-8
    with open(path, encoding="utf-8-sig", newline="") as f:
        lines = list(csv.reader(f))
    assert lines[0] == list(nm.COLUMNS)
    assert [(line[NAME], line[IP]) for line in lines[1:]] == [("Büro, 2", "10.0.0.2"), ("a", "10.0.0.1")]


@pytest.mark.parametrize("name", ["=cmd|'/c calc'!A1", "+1", "-1", "@SUM(A1)", "\t=1", "\r=1"])
def test_a_hostname_cannot_be_a_formula_in_the_csv(tmp_path, name):
    path = tmp_path / "map.csv"
    write_csv(str(path), [table_row(name, "10.0.0.1")])
    with open(path, encoding="utf-8-sig", newline="") as f:
        assert list(csv.reader(f))[1][NAME] == "'" + name
