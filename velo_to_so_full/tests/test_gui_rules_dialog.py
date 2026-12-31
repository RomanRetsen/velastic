# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import json

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QMessageBox

from gui import rules_dialog as rd
from rule_sync import compare, load_folders
from tests.test_rule_sync import add_folder, kibana_rule

A, B, C, D, E, F = range(6)  # rows


@pytest.fixture
def root(tmp_path):
    """A isn't saved yet, B differs, C is the same, D isn't in Kibana, E isn't ready, F has no folder."""
    add_folder(tmp_path, "confirmed/01-a", "[VElastic] A")
    add_folder(tmp_path, "confirmed/02-b", "[VElastic] B", kibana_rule("[VElastic] B", "r2", query="old"))
    add_folder(tmp_path, "confirmed/03-c", "[VElastic] C", kibana_rule("[VElastic] C", "r3"))
    add_folder(tmp_path, "proposed/04-d", "[VElastic] D", kibana_rule("[VElastic] D", "r4"))
    add_folder(tmp_path, "proposed/05-e", "[VElastic] E")
    return tmp_path


@pytest.fixture
def reads(monkeypatch):
    calls = []
    monkeypatch.setattr(rd, "run_in_background",
                        lambda fn, *args, on_done, on_error: calls.append((fn, args, on_done, on_error)))
    return calls


@pytest.fixture
def dialog(qtbot, root, reads):
    dlg = rd.RulesDialog(lambda: {"rules_prefix": "[VElastic]", "es_password": "pw"})
    qtbot.addWidget(dlg)
    dlg.show()
    dlg.refresh()
    reads.pop()[2](entries(root))
    return dlg


def entries(root):
    rules = [kibana_rule(), kibana_rule("[VElastic] B", "r2"), kibana_rule("[VElastic] C", "r3"),
             kibana_rule("[VElastic] F", "r6")]
    return compare(rules, load_folders(root))


def tick(dialog, *rows):
    for row in rows:
        dialog.table.item(row, rd.COL_RULE).setCheckState(Qt.CheckState.Checked)


def answer(monkeypatch, button):
    asked = []
    monkeypatch.setattr(rd.QMessageBox, "question", lambda _parent, _title, text: asked.append(text) or button)
    return asked


def saved(root, folder):
    path = root / "confirmed" / folder / "rule.ndjson"
    return json.loads(path.read_text())["query"] if path.exists() else None


def visible(dialog):
    return [row for row in range(dialog.table.rowCount()) if not dialog.table.isRowHidden(row)]


def test_shows_the_states_and_nothing_is_ticked(dialog):
    states = [dialog.table.item(row, rd.COL_STATE).text() for row in range(6)]
    assert states == ["only in Kibana", "different", "same", "only in the repository", "not ready", "only in Kibana"]
    assert dialog.table.item(F, rd.COL_FOLDER).text() == "(no folder)"
    boxes = [bool(dialog.table.item(row, rd.COL_RULE).flags() & Qt.ItemFlag.ItemIsUserCheckable)
             and dialog.table.item(row, rd.COL_RULE).data(Qt.ItemDataRole.CheckStateRole) is not None
             for row in range(6)]
    assert boxes == [True, True, False, True, False, False]
    assert dialog.ticked() == [] and not dialog.save_button.isEnabled()
    assert "6 rules whose name starts with '[VElastic]'" in dialog.status.text()


def test_selecting_a_rule_shows_its_differences(dialog):
    dialog.table.setCurrentCell(B, 0)
    assert '- "old"' in dialog.details.toPlainText()


@pytest.mark.parametrize("row, text", [
    (A, "Not in the repository yet. Saving"), (C, "No differences."), (D, "Not in Kibana yet. Sending creates it"),
    (E, "only a README"), (F, "first create a folder")])
def test_the_details_explain_every_state(dialog, row, text):
    dialog.table.setCurrentCell(row, 0)
    assert text in dialog.details.toPlainText()


def test_saves_one_rule_without_asking(dialog, root, monkeypatch):
    asked = answer(monkeypatch, QMessageBox.StandardButton.No)
    tick(dialog, A)
    assert dialog.save_button.text() == "Save 1 to repository"
    dialog.save_button.click()
    assert not asked and saved(root, "01-a") == "a: 1" and saved(root, "02-b") == "old"
    assert dialog.table.item(A, rd.COL_STATE).text() == "same" and dialog.ticked() == []


@pytest.mark.parametrize("button, a, b", [(QMessageBox.StandardButton.Yes, "a: 1", "a: 1"),
                                          (QMessageBox.StandardButton.No, None, "old")])
def test_a_batch_that_replaces_files_asks_and_names_them(dialog, root, monkeypatch, button, a, b):
    asked = answer(monkeypatch, button)
    dialog.all_button.click()
    assert dialog.all_button.text() == "Select none"
    dialog.save_button.click()
    assert "[VElastic] B" in asked[0] and "[VElastic] A" not in asked[0]
    assert (saved(root, "01-a"), saved(root, "02-b")) == (a, b)


def test_select_all_takes_only_the_rules_found_and_none_unticks(dialog):
    dialog.search.setText("different")
    assert visible(dialog) == [B]
    dialog.all_button.click()
    assert [entry.name for entry in dialog.ticked()] == ["[VElastic] B"]
    dialog.all_button.click()
    assert dialog.ticked() == []


def test_a_ticked_rule_stays_visible_while_searching(dialog):
    tick(dialog, A)
    dialog.search.setText("different")
    assert visible(dialog) == [A, B]


def test_a_failed_read_says_why_and_can_be_repeated(dialog, reads):
    dialog.refresh_button.click()
    assert not dialog.refresh_button.isEnabled()
    reads.pop()[3]("Kibana rejected the user or password")
    assert "rejected the user" in dialog.error.text() and dialog.error.isVisible()
    assert dialog.refresh_button.isEnabled() and dialog.table.rowCount() == 6
    dialog.refresh_button.click()
    assert dialog.error.isHidden()


def test_without_a_login_nothing_is_read(qtbot, reads):
    dlg = rd.RulesDialog(lambda: None)
    qtbot.addWidget(dlg)
    dlg.refresh()
    assert not reads and "no user and password" in dlg.error.text()


def test_a_file_that_cannot_be_written_does_not_stop_the_others(dialog, root, monkeypatch):
    warned = []
    monkeypatch.setattr(rd.QMessageBox, "warning", lambda _parent, _title, text: warned.append(text))
    answer(monkeypatch, QMessageBox.StandardButton.Yes)
    real = rd.save_rule

    def save(entry):
        if entry.name.endswith("A"):
            raise OSError("disk full")
        return real(entry)
    monkeypatch.setattr(rd, "save_rule", save)
    dialog.all_button.click()
    dialog.save_button.click()
    assert warned == ["[VElastic] A: disk full"] and saved(root, "02-b") == "a: 1"
    assert dialog.table.item(A, rd.COL_STATE).text() == "only in Kibana"


def test_each_button_counts_only_what_it_can_copy(dialog):
    tick(dialog, A, B, D)
    assert dialog.save_button.text() == "Save 2 to repository" and dialog.send_button.text() == "Send 2 to Kibana…"


def test_send_names_the_rules_and_reads_again(dialog, reads, monkeypatch):
    asked = answer(monkeypatch, QMessageBox.StandardButton.Yes)
    tick(dialog, A, B, D)
    dialog.send_button.click()
    assert "create 1 rule(s), switched off and change 1 existing" in asked[0]
    assert "change: [VElastic] B\ncreate: [VElastic] D" in asked[0] and "[VElastic] A" not in asked[0]
    fn, args, done, _error = reads.pop()
    assert fn is rd.send_entries and [entry.name[-1] for entry in args[1]] == ["B", "D"]
    assert not any(b.isEnabled() for b in (dialog.send_button, dialog.save_button, dialog.refresh_button))
    done([])
    assert reads.pop()[0] is rd.read_entries


def test_send_does_nothing_without_a_yes(dialog, reads, monkeypatch):
    answer(monkeypatch, QMessageBox.StandardButton.No)
    tick(dialog, D)
    dialog.send_button.click()
    assert not reads and dialog.send_button.isEnabled()


def test_problems_while_sending_are_shown(dialog, reads, monkeypatch):
    warned = []
    monkeypatch.setattr(rd.QMessageBox, "warning", lambda _parent, _title, text: warned.append(text))
    answer(monkeypatch, QMessageBox.StandardButton.Yes)
    tick(dialog, D)
    dialog.send_button.click()
    reads.pop()[2](["[VElastic] D: Kibana answered 400: no"])
    assert warned == ["[VElastic] D: Kibana answered 400: no"] and reads.pop()[0] is rd.read_entries


def test_a_login_that_fails_before_sending_says_nothing_was_sent(dialog, reads, monkeypatch):
    answer(monkeypatch, QMessageBox.StandardButton.Yes)
    tick(dialog, D)
    dialog.send_button.click()
    reads.pop()[3]("Security Onion rejected the user or password")
    assert "Nothing was sent: Security Onion rejected" in dialog.error.text() and dialog.send_button.isEnabled()
