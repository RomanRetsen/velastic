# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import pytest
from PyQt6.QtWidgets import QMessageBox

import gui.ecs_hints_dialog as module
from ecs_hints import Hint, load_hints
from gui.ecs_hints_dialog import COL_FIELD, COL_TARGET, COL_TYPE, RAW_TAB, TABLE_TAB, EcsHintsDialog

TEXT = """# head
hints:
  - {field: OSPath, target: file.path, type: keyword}
  - {field: Name, artifact: "*Pslist*", target: process.name, type: keyword}
"""


@pytest.fixture(autouse=True)
def asked(monkeypatch):
    texts = []
    monkeypatch.setattr(module.QMessageBox, "question", staticmethod(
        lambda parent, title, text, *a: texts.append(text) or QMessageBox.StandardButton.Yes))
    return texts


def make(qtbot, tmp_path, text=TEXT):
    path = tmp_path / "ecs_hints.yaml"
    if text is not None:
        path.write_text(text)
    dlg = EcsHintsDialog(str(path), None)
    qtbot.addWidget(dlg)
    return dlg, path


def test_opens_as_a_table_without_changes(qtbot, tmp_path):
    dlg, _path = make(qtbot, tmp_path)
    assert dlg.tabs.currentIndex() == TABLE_TAB and dlg.table.rowCount() == 2
    assert not dlg.save_button.isEnabled()
    dlg.tabs.setCurrentIndex(RAW_TAB)
    assert dlg.raw.toPlainText() == TEXT and not dlg.save_button.isEnabled()


def test_add_edit_and_remove_in_the_table(qtbot, tmp_path):
    dlg, path = make(qtbot, tmp_path)
    dlg.add_hint()
    assert not dlg.save_button.isEnabled() and "Row 3" in dlg.message.text()
    dlg.table.item(2, COL_FIELD).setText("Pid")
    dlg.table.item(2, COL_TARGET).setText("process.pid")
    dlg.table.cellWidget(2, COL_TYPE).setCurrentText("long")
    dlg.table.selectRow(0)
    dlg._remove_selected()
    dlg.save_button.click()
    assert load_hints(str(path)) == [Hint("Name", "process.name", "keyword", "*Pslist*"),
                                     Hint("Pid", "process.pid", "long")]
    assert path.read_text().startswith("# head\nhints:") and not dlg.save_button.isEnabled()


def test_raw_text_is_saved_as_typed(qtbot, tmp_path, asked):
    dlg, path = make(qtbot, tmp_path)
    dlg.tabs.setCurrentIndex(RAW_TAB)
    text = TEXT + "  # users\n  - {field: Uid,   target: user.id, type: keyword}\n"
    dlg.raw.setPlainText(text)
    dlg.save_button.click()
    assert path.read_text() == text and asked == []
    dlg.tabs.setCurrentIndex(TABLE_TAB)
    assert dlg.table.rowCount() == 3
    dlg.table.item(0, COL_TARGET).setText("file.name")
    dlg.save_button.click()  # the table can't keep the comment: asks first
    assert "Comments inside the list are not kept" in asked[0] and "# users" not in path.read_text()


def test_invalid_raw_text_stays_on_the_raw_tab(qtbot, tmp_path):
    dlg, _path = make(qtbot, tmp_path)
    dlg.tabs.setCurrentIndex(RAW_TAB)
    dlg.raw.setPlainText("hints:\n  - {field: A}\n")
    assert "line 2" in dlg.message.text() and not dlg.save_button.isEnabled()
    dlg.tabs.setCurrentIndex(TABLE_TAB)
    assert dlg.tabs.currentIndex() == RAW_TAB


def test_a_broken_file_opens_raw_and_a_missing_one_empty(qtbot, tmp_path):
    dlg, _path = make(qtbot, tmp_path, "hints: [oops]\n")
    assert dlg.tabs.currentIndex() == RAW_TAB and "line 1" in dlg.message.text()
    (tmp_path / "ecs_hints.yaml").unlink()
    dlg, path = make(qtbot, tmp_path, None)
    assert dlg.table.rowCount() == 0 and not path.exists()


def test_search_hides_other_rows_and_protects_them(qtbot, tmp_path):
    dlg, _path = make(qtbot, tmp_path)
    dlg.table.selectAll()
    dlg.search.setText("pslist")
    assert [dlg.table.isRowHidden(r) for r in range(2)] == [True, False]
    dlg._remove_selected()
    assert dlg.table.rowCount() == 1 and dlg.table.item(0, COL_FIELD).text() == "OSPath"
