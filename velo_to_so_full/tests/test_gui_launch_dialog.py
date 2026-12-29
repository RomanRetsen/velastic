# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
from PyQt6.QtCore import Qt

from gui.launch_dialog import LaunchDialog
from velociraptor import HuntSpec

MAPPED = ["Windows.System.Pslist", "Linux.Sys.Pslist"]


class FakeLookups:
    def artifacts(self):
        return ["Generic.Client.Info", "Windows.System.Pslist"]


def make(qtbot):
    dlg = LaunchDialog(MAPPED, "export_", FakeLookups())
    qtbot.addWidget(dlg)
    return dlg


def check(dlg, name):
    for i in range(dlg.artifacts.count()):
        item = dlg.artifacts.item(i)
        if item.data(Qt.ItemDataRole.UserRole) == name:
            item.setCheckState(Qt.CheckState.Checked)


def test_needs_an_artifact_before_launching(qtbot):
    dlg = make(qtbot)
    assert dlg.description.text() == "export_"
    assert not dlg.launch_button.isEnabled()
    assert "at least one artifact" in dlg.preview.toPlainText()


def test_builds_the_spec_and_previews_the_vql(qtbot):
    dlg = make(qtbot)
    check(dlg, "Linux.Sys.Pslist")
    dlg.description.setText("export_pslist_sweep")
    dlg.os_combo.setCurrentIndex(1)  # Windows
    dlg.parameters.setPlainText("A=1")
    assert dlg.spec() == HuntSpec("export_pslist_sweep", ["Linux.Sys.Pslist"], {"Linux.Sys.Pslist": {"A": "1"}},
                                  "windows", [], [], 3600)
    assert dlg.launch_button.isEnabled()
    assert "pause=FALSE" in dlg.preview.toPlainText()


def test_an_os_with_labels_disables_launch_and_says_why(qtbot):
    dlg = make(qtbot)
    check(dlg, "Windows.System.Pslist")
    dlg.os_combo.setCurrentIndex(1)  # Windows
    assert dlg.launch_button.isEnabled()
    dlg.exclude_labels.setText("dc")
    assert not dlg.launch_button.isEnabled()
    assert "not both" in dlg.preview.toPlainText()


def test_warns_when_the_description_lacks_the_prefix(qtbot):
    dlg = make(qtbot)
    dlg.description.setText("adhoc sweep")
    assert not dlg.prefix_warning.isHidden()
    dlg.description.setText("export_sweep")
    assert dlg.prefix_warning.isHidden()


def test_bad_parameter_disables_launch(qtbot):
    dlg = make(qtbot)
    check(dlg, "Linux.Sys.Pslist")
    dlg.parameters.setPlainText("oops")
    assert not dlg.launch_button.isEnabled()
    assert "KEY=VALUE" in dlg.preview.toPlainText()


def test_show_all_adds_unmapped_server_artifacts(qtbot):
    dlg = make(qtbot)
    dlg.show_all.setChecked(True)
    qtbot.waitUntil(lambda: dlg.artifacts.count() == 3, timeout=3000)
    assert "won't be exported" in dlg.artifacts.item(2).text()
    dlg.show_all.setChecked(False)
    assert dlg.artifacts.count() == 2


def test_toggling_show_all_repeatedly_does_not_duplicate_artifacts(qtbot):
    dlg = make(qtbot)
    dlg.show_all.setChecked(True)
    dlg.show_all.setChecked(False)
    dlg.show_all.setChecked(True)
    qtbot.waitUntil(lambda: dlg.artifacts.count() == len(MAPPED) + 1, timeout=3000)
    qtbot.wait(200)  # let the stale lookup report too
    names = [dlg.artifacts.item(i).data(Qt.ItemDataRole.UserRole) for i in range(dlg.artifacts.count())]
    assert len(names) == len(set(names))


def test_description_starts_with_the_cursor_after_the_prefix(qtbot):
    dlg = make(qtbot)
    dlg.show()
    qtbot.waitExposed(dlg)
    qtbot.wait(50)
    assert dlg.description.selectedText() == ""
    assert dlg.description.cursorPosition() == len("export_")


def test_prefix_warning_checks_the_stripped_description(qtbot):
    dlg = make(qtbot)
    dlg.description.setText("  export_x")
    assert dlg.prefix_warning.isHidden()
