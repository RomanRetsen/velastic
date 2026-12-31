# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import json

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QMessageBox

from gui.parameters_box import parameters_from_json
from gui.schedules_dialog import HINTS, ScheduleDialog, SchedulesDialog
from schedule import parse_schedule, read_entries, write_entries

EVTX = "Windows.EventLogs.Evtx"
SPECS = [{"artifact": EVTX, "parameters": {"env": [{"key": "StartDate", "value": "{now-12h}"}]}}]
ENTRY = {"name": "evtx", "cron": "0 6,18 * * *", "artifacts": [EVTX],
         "parameters": {EVTX: {"StartDate": "{now-12h}"}}, "os": "windows", "expires": "2h"}


class FakeLookups:
    def artifacts(self):
        return [EVTX]

    def parameters(self, artifacts):
        return {EVTX: [("StartDate", "", "From"), ("IDRegex", ".", "")]}


def edit(qtbot, entry=None, taken=()):
    dlg = ScheduleDialog(entry, taken, [EVTX, "Linux.Sys.Pslist"], "export_", FakeLookups())
    qtbot.addWidget(dlg)
    return dlg


def test_parameters_from_specs_and_from_a_whole_request():
    expected = {EVTX: {"StartDate": "{now-12h}"}}
    assert parameters_from_json(json.dumps(SPECS)) == (expected, False)
    request = {"start_request": {"artifacts": [EVTX], "specs": SPECS}, "condition": {}, "expires": 1}
    assert parameters_from_json(json.dumps(request)) == (expected, True)
    assert parameters_from_json("  ") == ({}, False)


@pytest.mark.parametrize("text", ["[", "5", "[5]", '[{"artifact": "A"}, {"parameters": {}}]',
                                  '[{"artifact": "A", "parameters": {"env": [{"value": 1}]}}]'])
def test_bad_parameter_json(text):
    with pytest.raises(ValueError, match="parameters"):
        parameters_from_json(text)


def test_editing_keeps_every_value(qtbot):
    dlg = edit(qtbot, ENTRY)
    assert parse_schedule(dlg.entry()) == parse_schedule(ENTRY)
    assert dlg.save_button.isEnabled()
    assert "export_scheduled_evtx_" in dlg.preview.toPlainText() and "{now" not in dlg.preview.toPlainText()


def test_save_needs_a_valid_schedule_with_a_free_name(qtbot):
    dlg = edit(qtbot, taken=["evtx"])
    assert not dlg.save_button.isEnabled()
    dlg.hunt_form.set_target([EVTX], "", [], [])
    dlg.name.setText("evtx")
    assert not dlg.save_button.isEnabled() and "same name" in dlg.preview.toPlainText()
    dlg.name.setText("evtx2")
    assert dlg.save_button.isEnabled()
    dlg.cron.setText("61 * * * *")
    assert not dlg.save_button.isEnabled()


def test_hints_fill_in_the_cron_field(qtbot):
    dlg = edit(qtbot)
    assert len(dlg.hint_buttons) == len(HINTS) == 5
    dlg.hint_buttons[2].click()
    assert dlg.cron.text() == "0 6,18 * * *" and dlg.next_runs.text().count("18:00") >= 2


def test_long_expiry_warns_but_can_be_saved(qtbot):
    dlg = edit(qtbot, {**ENTRY, "expires": "1d"})
    assert "skipped" in dlg.warning.text() and dlg.save_button.isEnabled()


def test_show_parameters_lists_them_and_flags_unknown_names(qtbot):
    dlg = edit(qtbot, {**ENTRY, "parameters": {EVTX: {"StartDat": "x"}}})
    dlg.show_parameters.click()
    qtbot.waitUntil(lambda: "IDRegex" in dlg.available.toPlainText(), timeout=3000)
    assert "StartDat" in dlg.warning.text() and dlg.save_button.isEnabled()


def test_an_invalid_entry_can_be_opened_and_repaired(qtbot):
    dlg = edit(qtbot, {"name": "evtx", "cron": 5, "artifacts": [EVTX],
                       "parameters": {EVTX: {"StartDate": {"now-12h": None}}}})
    assert not dlg.save_button.isEnabled()
    dlg.cron.setText("0 2 * * *")
    dlg.parameters.setPlainText(json.dumps(SPECS))
    assert dlg.save_button.isEnabled()


def listing(qtbot, path):
    dlg = SchedulesDialog(str(path), [EVTX], "export_", FakeLookups())
    qtbot.addWidget(dlg)
    return dlg


def test_list_shows_toggles_and_deletes(qtbot, tmp_path, monkeypatch):
    path = tmp_path / "schedules.yaml"
    broken = {"name": "bad", "cron": 5}
    write_entries(str(path), [ENTRY, broken])
    dlg = listing(qtbot, path)
    assert "quotes" in dlg.quotes_hint.text() and "{now-12h}" in dlg.quotes_hint.text()
    assert dlg.table.rowCount() == 2 and "cron must" in dlg.table.item(1, dlg.PROBLEM).text()
    with qtbot.waitSignal(dlg.saved):
        dlg.table.item(0, dlg.ON).setCheckState(Qt.CheckState.Unchecked)
    assert read_entries(str(path)) == [{**ENTRY, "enabled": False}, broken]
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    dlg.table.selectRow(0)
    dlg.delete_button.click()
    assert read_entries(str(path)) == [broken]


def test_a_file_that_is_not_yaml_is_never_overwritten(qtbot, tmp_path):
    path = tmp_path / "schedules.yaml"
    path.write_text("schedules: [")
    dlg = listing(qtbot, path)
    assert not dlg.add_button.isEnabled() and "invalid YAML" in dlg.error.text()
    assert path.read_text() == "schedules: ["


def test_a_tab_inside_a_value_is_accepted(qtbot):
    dlg = edit(qtbot, ENTRY)
    dlg.parameters.setPlainText(json.dumps(SPECS).replace("{now-12h}", "{now\t}"))
    assert dlg.save_button.isEnabled()


def test_a_json_mistake_names_its_line():
    text = '[{"artifact": "A",\n "parameters": {"env": [\n {"key": "X" "value": "1"}]}}]'
    with pytest.raises(ValueError, match="parameters: line 3: "):
        parameters_from_json(text)


def test_parameter_guide_opens_beside_the_dialog_with_a_valid_example(qtbot, tmp_path):
    from PyQt6.QtGui import QGuiApplication
    for dlg in (edit(qtbot, ENTRY), listing(qtbot, tmp_path / "schedules.yaml")):
        dlg.guide_button.click()
        guide = dlg.guide
        assert guide.isVisible() and not guide.isModal()
        assert "{now-12h}" in guide.text.toPlainText() and "Review" in guide.text.toPlainText()
        guide.copy_button.click()
        copied, _whole = parameters_from_json(QGuiApplication.clipboard().text())
        parse_schedule({**ENTRY, "parameters": copied})
        dlg.guide_button.click()
        assert dlg.guide is guide  # one window, however often it is asked for
        guide.close()
