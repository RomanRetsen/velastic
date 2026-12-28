# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QMessageBox

import gui.mappings_dialog as dialog_module
from gui.mappings_dialog import COL_LOWER, COL_OPTIONAL, COL_TARGET, COL_TYPE, COL_USE, MappingsDialog
from mappings import load_mappings


class FakeLookups:
    def __init__(self, rows=None):
        self.rows = rows or []

        self.sampled = []

    def finished_hunts(self):
        return [("H.AAA", "export_x", ["Windows.System.Pslist"]),
                ("H.SRM", "export_srum", ["Windows.Forensics.SRUM"])]

    def mappable_names(self):
        return ["Windows.System.Pslist", "Generic.Client.Info", "Windows.Forensics.SRUM/Network Usage"]

    def sample_rows(self, hunt_id, artifact):
        self.sampled.append((hunt_id, artifact))
        return self.rows


@pytest.fixture(autouse=True)
def discard_without_asking(monkeypatch):
    # Closing a dialog with unsaved edits asks first; tests must never block on a modal box.
    monkeypatch.setattr(dialog_module.QMessageBox, "question",
                        staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))


@pytest.fixture
def mappings_dir(tmp_path):
    (tmp_path / "Windows.System.Pslist.yaml").write_text(
        "artifact: Windows.System.Pslist\nfields:\n  Pid: {target: process.pid, type: long}\n")
    return tmp_path


HINTS = """hints:
  - {field: Ppid, target: process.parent.pid, type: long}
  - {field: ParentPid, target: process.parent.pid, type: long}
  - {field: Hostname, target: host.hostname, type: keyword}
"""


def make(qtbot, mappings_dir, rows=None, **kwargs):
    hints = mappings_dir / "hints"
    hints.mkdir(exist_ok=True)
    (hints / "ecs_hints.yaml").write_text(HINTS)
    dlg = MappingsDialog(str(mappings_dir), FakeLookups(rows), hints_path=str(hints / "ecs_hints.yaml"), **kwargs)
    qtbot.addWidget(dlg)
    return dlg


def fetch(qtbot, dlg, rows_expected):
    qtbot.waitUntil(lambda: dlg.fetch_button.isEnabled(), timeout=3000)
    dlg.fetch_button.click()
    qtbot.waitUntil(lambda: dlg.table.rowCount() == rows_expected, timeout=3000)


def test_opens_the_first_mapping(qtbot, mappings_dir):
    dlg = make(qtbot, mappings_dir)
    assert dlg.artifact_combo.currentText() == "Windows.System.Pslist"
    assert dlg.table.rowCount() == 1
    assert "process.pid" in dlg.yaml_view.toPlainText()
    assert not dlg.save_button.isEnabled()  # nothing changed yet


def test_sample_rows_add_unticked_fields(qtbot, mappings_dir):
    dlg = make(qtbot, mappings_dir, rows=[{"Pid": 4, "Name": "svchost.exe", "Ppid": 1}])
    fetch(qtbot, dlg, 3)
    assert dlg.row_values(0) == (True, "Pid", "process.pid", "long", False, False, "4")
    assert dlg.row_values(1)[:4] == (False, "Name", "", "keyword")  # no suggestion
    assert dlg.row_values(2)[:4] == (False, "Ppid", "process.parent.pid", "long")


def test_ticking_a_field_and_saving_writes_the_file(qtbot, mappings_dir):
    dlg = make(qtbot, mappings_dir, rows=[{"Pid": 4, "Name": "svchost.exe"}])
    fetch(qtbot, dlg, 2)
    dlg.table.item(1, COL_USE).setCheckState(Qt.CheckState.Checked)
    dlg.table.item(1, COL_TARGET).setText("process.name")
    assert dlg.save_button.isEnabled()
    dlg.save_button.click()
    assert load_mappings(str(mappings_dir))["Windows.System.Pslist"]["Name"] == \
        {"target": "process.name", "type": "keyword"}


def test_ticking_a_field_unticks_the_ones_it_overlaps(qtbot, mappings_dir):
    dlg = make(qtbot, mappings_dir, rows=[{"Pid": 4, "Times": {"Created": "2025-08-24T07:40:16Z", "Size": 3}}])
    fetch(qtbot, dlg, 4)
    row = {dlg.table.item(r, 1).text(): r for r in range(dlg.table.rowCount())}
    assert set(row) == {"Pid", "Times", "Times.Created", "Times.Size"}

    for source, target in (("Times", "x.times"), ("Times.Created", "x.times.created"), ("Times.Size", "x.times.size")):
        dlg.table.item(row[source], COL_TARGET).setText(target)

    def tick(source):
        dlg.table.item(row[source], COL_USE).setCheckState(Qt.CheckState.Checked)

    def ticked():
        return {source for source, r in row.items() if dlg.row_values(r)[0]}

    tick("Times.Created")
    tick("Times.Size")
    assert ticked() == {"Pid", "Times.Created", "Times.Size"} and dlg.save_button.isEnabled()
    tick("Times")  # the whole dictionary replaces its subfields...
    assert ticked() == {"Pid", "Times"} and dlg.save_button.isEnabled()
    assert "Unticked Times.Created, Times.Size" in dlg.message.text()
    tick("Times.Created")  # ...and a subfield replaces the whole dictionary
    assert ticked() == {"Pid", "Times.Created"} and dlg.save_button.isEnabled()
    assert "Unticked Times" in dlg.message.text()


def test_invalid_mapping_blocks_save(qtbot, mappings_dir):
    dlg = make(qtbot, mappings_dir)
    dlg.table.item(0, COL_TARGET).setText("")
    assert not dlg.save_button.isEnabled()
    assert "target" in dlg.message.text()


def test_type_change_offers_a_rollover(qtbot, mappings_dir):
    dlg = make(qtbot, mappings_dir)
    dlg.table.cellWidget(0, COL_TYPE).setCurrentText("keyword")
    dlg.save_button.click()
    assert not dlg.rollover_button.isHidden()
    with qtbot.waitSignal(dlg.rollover_requested, timeout=1000) as signal:
        dlg.rollover_button.click()
    assert signal.args == ["Windows.System.Pslist"]


def test_new_mapping_is_created_on_save(qtbot, mappings_dir):
    dlg = make(qtbot, mappings_dir)
    assert dlg.start_new_mapping("Generic.Client.Info")
    dlg.add_field_row("Hostname", "host.hostname", "keyword")
    dlg.save_button.click()
    assert "Generic.Client.Info" in load_mappings(str(mappings_dir))


def test_new_mapping_rejects_unsafe_names(qtbot, mappings_dir):
    dlg = make(qtbot, mappings_dir)
    assert not dlg.start_new_mapping("../evil")


def _asking(monkeypatch, answer, asked):
    def question(parent, title, text, *args, **kwargs):
        asked.append(text)
        return answer
    monkeypatch.setattr(dialog_module.QMessageBox, "question", staticmethod(question))


def _invalid_file(mappings_dir):
    path = mappings_dir / "Aaa.Invalid.yaml"
    path.write_text("artifact: Aaa.Invalid\nfields: [oops\n")
    return path


@pytest.mark.parametrize("answer, replaced", [(QMessageBox.StandardButton.No, False),
                                              (QMessageBox.StandardButton.Yes, True)])
def test_saving_over_an_invalid_file_asks_first(qtbot, mappings_dir, monkeypatch, answer, replaced):
    path = _invalid_file(mappings_dir)
    original = path.read_text()
    dlg = make(qtbot, mappings_dir)
    assert dlg.artifact_combo.currentText() == "Aaa.Invalid"
    dlg.add_field_row("Pid", "process.pid", "long")
    asked = []
    _asking(monkeypatch, answer, asked)
    dlg.save_button.click()
    assert "could not be read" in asked[0]
    assert (path.read_text() != original) == replaced


def test_inner_comments_are_warned_about(qtbot, mappings_dir, monkeypatch):
    (mappings_dir / "Windows.System.Pslist.yaml").write_text(
        "# head\nartifact: Windows.System.Pslist\nfields:\n  # the pid\n  Pid: {target: process.pid, type: long}\n")
    dlg = make(qtbot, mappings_dir)
    assert "Comments inside the fields list are not kept" in dlg.message.text()
    dlg.table.cellWidget(0, COL_TYPE).setCurrentText("keyword")
    asked = []
    _asking(monkeypatch, QMessageBox.StandardButton.Yes, asked)
    dlg.save_button.click()
    assert "Comments inside the fields list are not kept when saving." in asked[0]


def test_fetch_button_stays_disabled_for_an_artifact_without_hunts(qtbot, mappings_dir):
    dlg = make(qtbot, mappings_dir)
    dlg.start_new_mapping("Generic.Client.Info")  # no finished hunt collected it
    qtbot.waitUntil(lambda: dlg._hunts is not None, timeout=3000)
    dlg._show_samples("Generic.Client.Info", [{"Hostname": "h"}])
    assert not dlg.fetch_button.isEnabled()


def test_starting_the_same_new_mapping_twice_adds_one_entry(qtbot, mappings_dir):
    dlg = make(qtbot, mappings_dir)
    assert dlg.start_new_mapping("Generic.Client.Info")
    assert dlg.start_new_mapping("Generic.Client.Info")
    assert dlg.artifact_combo.findText("Generic.Client.Info") == dlg.artifact_combo.count() - 1
    names = [dlg.artifact_combo.itemText(i) for i in range(dlg.artifact_combo.count())]
    assert names.count("Generic.Client.Info") == 1


def test_lowercase_column_round_trips(qtbot, mappings_dir):
    (mappings_dir / "Windows.System.Pslist.yaml").write_text(
        "artifact: Windows.System.Pslist\nfields:\n  Name: {target: process.name, type: keyword, lowercase: true}\n")
    dlg = make(qtbot, mappings_dir)
    assert dlg.row_values(0)[4] is True
    dlg.add_field_row("Exe", "process.executable", "keyword")
    dlg.table.item(1, COL_LOWER).setCheckState(Qt.CheckState.Checked)
    dlg.save_button.click()
    mapping = load_mappings(str(mappings_dir))["Windows.System.Pslist"]
    assert mapping["Name"]["lowercase"] and mapping["Exe"]["lowercase"]


def test_optional_column_round_trips(qtbot, mappings_dir):
    (mappings_dir / "Windows.System.Pslist.yaml").write_text(
        "artifact: Windows.System.Pslist\nfields:\n  Name: {target: process.name, type: keyword, optional: true}\n")
    dlg = make(qtbot, mappings_dir)
    assert dlg.row_values(0)[COL_OPTIONAL] is True
    dlg.add_field_row("Exe", "process.executable", "keyword")
    dlg.save_button.click()
    mapping = load_mappings(str(mappings_dir))["Windows.System.Pslist"]
    assert mapping["Name"]["optional"] and "optional" not in mapping["Exe"]


def test_lowercase_on_a_non_string_type_is_an_error(qtbot, mappings_dir):
    dlg = make(qtbot, mappings_dir)
    dlg.table.item(0, COL_LOWER).setCheckState(Qt.CheckState.Checked)
    assert not dlg.save_button.isEnabled()
    assert "only keyword and text" in dlg.yaml_view.toPlainText()


SRUM_NET = "Windows.Forensics.SRUM/Network Usage"


def test_a_source_mapping_samples_hunts_of_its_artifact_and_saves_to_its_own_file(qtbot, mappings_dir):
    dlg = make(qtbot, mappings_dir, rows=[{"BytesSent": 10}])
    assert dlg.start_new_mapping(SRUM_NET)

    qtbot.waitUntil(lambda: dlg.hunt_combo.count() == 1, timeout=3000)
    assert dlg.hunt_combo.currentData() == "H.SRM"
    fetch(qtbot, dlg, 1)
    assert dlg.lookups.sampled == [("H.SRM", SRUM_NET)]

    dlg.table.item(0, COL_TARGET).setText("srum.bytes_sent")
    dlg.table.item(0, COL_USE).setCheckState(Qt.CheckState.Checked)
    dlg.save_button.click()
    assert (mappings_dir / "Windows.Forensics.SRUM@Network Usage.yaml").exists()
    assert SRUM_NET in load_mappings(str(mappings_dir))


def test_new_mapping_offers_artifact_sources(qtbot, mappings_dir, monkeypatch):
    dlg = make(qtbot, mappings_dir)
    qtbot.waitUntil(lambda: bool(dlg._server_artifacts), timeout=3000)
    offered = []

    class Dialog(dialog_module.PickDialog):
        def __init__(self, title, items, *args, **kwargs):
            super().__init__(title, items, *args, **kwargs)
            offered.extend(name for name, _description in items)

        def exec(self):
            return False
    monkeypatch.setattr(dialog_module, "PickDialog", Dialog)

    dlg._new_dialog()

    assert offered == ["Generic.Client.Info", SRUM_NET]  # Pslist already has a mapping


def _amber(dlg, row):
    return dlg.table.item(row, COL_TARGET).background().style() != Qt.BrushStyle.NoBrush


def test_a_new_mapping_ticks_suggestions_and_highlights_the_unknown(qtbot, mappings_dir):
    rows = [{"Mystery": 1, "Ppid": 4, "ParentPid": 4}]
    dlg = make(qtbot, mappings_dir, rows=rows, artifact=SRUM_NET, hunt_id="H.SRM")  # fetches by itself
    qtbot.waitUntil(lambda: dlg.table.rowCount() == 3, timeout=3000)
    assert dlg.lookups.sampled == [("H.SRM", SRUM_NET)]
    assert dlg.row_values(0)[:3] == (False, "Mystery", "") and _amber(dlg, 0)
    assert dlg.row_values(1)[:3] == (True, "Ppid", "process.parent.pid") and not _amber(dlg, 1)
    assert dlg.row_values(2)[:3] == (False, "ParentPid", "process.parent.pid")  # the target is taken
    assert dlg.save_button.isEnabled()

    dlg.table.item(0, COL_USE).setCheckState(Qt.CheckState.Checked)
    assert not dlg.save_button.isEnabled() and "Mystery: enter a target" in dlg.message.text()
    dlg.table.item(0, COL_TARGET).setText("srum.mystery")
    assert dlg.save_button.isEnabled() and not _amber(dlg, 0)
