# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
from PyQt6.QtWidgets import QDialog, QMessageBox

from gui.presets_dialog import LaunchPresetDialog, PresetDialog, PresetsDialog
from presets import parse_preset, read_entries, write_entries

EVTX = "Windows.EventLogs.Evtx"
ENTRY = {"name": "My sweep", "artifacts": [EVTX, "Not.Mapped"], "parameters": {EVTX: {"StartDate": "{now-12h}"}},
         "os": "windows", "cpu_limit": 40, "expires": "2h"}
BROKEN = {"name": "bad", "artifacts": [EVTX], "cpu_limit": 0}


class FakeLookups:
    def descriptions(self):
        return {}

    def parameters(self, artifacts):
        return {EVTX: [("StartDate", "", "From")]}


def edit(qtbot, entry=None, taken=()):
    dlg = PresetDialog(entry, taken, [EVTX, "Linux.Sys.Pslist"], "export_", FakeLookups())
    qtbot.addWidget(dlg)
    return dlg


def listing(qtbot, path):
    dlg = PresetsDialog(str(path), [EVTX], "export_", FakeLookups())
    qtbot.addWidget(dlg)
    return dlg


def test_editing_keeps_every_value(qtbot):
    dlg = edit(qtbot, ENTRY)
    assert parse_preset(dlg.entry()) == parse_preset(ENTRY)
    text = dlg.preview.toPlainText()
    assert dlg.save_button.isEnabled() and "export_preset_My sweep_" in text and "HuntCpuLimit = 40" in text
    assert "{now" not in text


def test_a_new_preset_needs_a_free_name_and_an_artifact(qtbot):
    dlg = edit(qtbot, taken=["My sweep"])
    assert dlg.cpu_limit.value() == 75 and not dlg.save_button.isEnabled()
    dlg.hunt_form.set_target([EVTX], "", [], [])
    dlg.name.setText("My sweep")
    assert not dlg.save_button.isEnabled() and "same name" in dlg.preview.toPlainText()
    dlg.name.setText("Other")
    assert dlg.save_button.isEnabled()


def test_an_invalid_entry_can_be_opened_and_repaired(qtbot):
    dlg = edit(qtbot, {**BROKEN, "name": 5, "cpu_limit": "x", "expires": []})
    dlg.name.setText("fixed")
    assert parse_preset(dlg.entry()).cpu_limit == 75


def test_changing_the_target_changes_the_launch_only(qtbot):
    preset = parse_preset(ENTRY)
    dlg = LaunchPresetDialog(preset, "export_")
    qtbot.addWidget(dlg)
    assert EVTX in dlg.artifacts.toPlainText() and "Not.Mapped" in dlg.artifacts.toPlainText()
    assert dlg.spec().os == "windows" and dlg.launch_button.isEnabled()
    dlg.target.include_labels.setText("lab")
    assert not dlg.launch_button.isEnabled() and "not both" in dlg.preview.toPlainText()
    dlg.target.os_combo.setCurrentIndex(0)
    assert dlg.launch_button.isEnabled()
    assert (dlg.spec().os, dlg.spec().include_labels, dlg.spec().cpu_limit) == ("", ["lab"], 40)
    assert preset.os == "windows"


def test_list_launches_a_valid_preset_and_closes(qtbot, tmp_path, monkeypatch):
    path = tmp_path / "presets.yaml"
    write_entries(str(path), [ENTRY, BROKEN])
    before = path.read_text()
    dlg = listing(qtbot, path)
    assert not dlg.launch_button.isEnabled()  # nothing selected
    dlg.table.selectRow(1)
    assert not dlg.launch_button.isEnabled() and "cpu_limit" in dlg.table.item(1, dlg.PROBLEM).text()
    dlg.table.selectRow(0)
    monkeypatch.setattr(LaunchPresetDialog, "exec", lambda self: QDialog.DialogCode.Rejected)
    dlg.launch_button.click()
    assert dlg.spec is None
    monkeypatch.setattr(LaunchPresetDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    with qtbot.waitSignal(dlg.accepted):
        dlg.launch_button.click()
    assert dlg.spec.artifacts == ENTRY["artifacts"] and path.read_text() == before


def test_add_edit_and_delete_keep_the_other_entries(qtbot, tmp_path, monkeypatch):
    path = tmp_path / "presets.yaml"
    write_entries(str(path), [BROKEN])
    dlg = listing(qtbot, path)
    monkeypatch.setattr(PresetDialog, "exec", lambda self: True)
    monkeypatch.setattr(PresetDialog, "entry", lambda self: ENTRY)
    dlg.add_button.click()
    assert read_entries(str(path)) == [BROKEN, ENTRY]
    monkeypatch.setattr(PresetDialog, "entry", lambda self: {**ENTRY, "cpu_limit": 10})
    dlg.table.selectRow(1)
    dlg.edit_button.click()
    assert read_entries(str(path)) == [BROKEN, {**ENTRY, "cpu_limit": 10}]
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    dlg.table.selectRow(1)
    dlg.delete_button.click()
    assert read_entries(str(path)) == [BROKEN]


def test_a_file_that_is_not_yaml_is_never_overwritten(qtbot, tmp_path):
    path = tmp_path / "presets.yaml"
    path.write_text("presets: [")
    dlg = listing(qtbot, path)
    assert not dlg.add_button.isEnabled() and "invalid YAML" in dlg.error.text()
    assert path.read_text() == "presets: ["
