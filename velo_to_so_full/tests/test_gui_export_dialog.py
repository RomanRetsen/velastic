# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
from gui.export_dialog import ExportDialog


class FakeLookups:
    def finished_hunts(self):
        return [("H.AAA", "export_x", ["Windows.System.Pslist"])]


def test_pick_a_finished_hunt_or_type_an_id(qtbot):
    dlg = ExportDialog(FakeLookups())
    qtbot.addWidget(dlg)
    qtbot.waitUntil(lambda: dlg.list.count() == 1, timeout=3000)
    assert not dlg.ok_button.isEnabled()
    dlg.list.setCurrentRow(0)
    assert dlg.hunt_id() == "H.AAA" and dlg.ok_button.isEnabled()
    dlg.id_edit.setText("not an id")
    assert not dlg.ok_button.isEnabled()


def test_one_hunt_is_singular_and_failures_show(qtbot):
    dlg = ExportDialog(FakeLookups())
    qtbot.addWidget(dlg)
    qtbot.waitUntil(lambda: dlg.list.count() == 1, timeout=3000)
    assert dlg.status.text() == "1 finished hunt"
    dlg._lookup_failed("boom")
    assert dlg.status.text() == "Could not list hunts: boom"
