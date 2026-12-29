# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDialog

from gui.export_dialog import ExportDialog
from gui.hunt_form import HuntForm
from gui.launch_dialog import LaunchDialog
from gui.mappings_dialog import MappingsDialog
from gui.search import PickDialog, SearchCombo, matches

PSLIST, HTTP, NETSTAT = "Windows.System.Pslist", "Exchange.Windows.Detection.HttpSysListeners", "Linux.Network.Netstat"


class FakeLookups:
    def descriptions(self):
        return {HTTP: "NotInPslist: HTTP.sys reports a PID"}

    def artifacts(self):
        return [PSLIST, "Windows.Unmapped", "Linux.Unmapped"]

    def finished_hunts(self):
        return [("H.AAA", "export_x", [PSLIST]), ("H.BBB", "export_net", [NETSTAT])]

    def mappable_names(self):
        return [PSLIST, NETSTAT]


def shown(widget) -> list:
    return [widget.item(i).data(Qt.ItemDataRole.UserRole) for i in range(widget.count())
            if not widget.item(i).isHidden()]


def test_every_word_must_match_in_any_order_and_case():
    assert matches("windows pslist", PSLIST) and matches("PSLIST win", PSLIST) and matches("  ", PSLIST)
    assert not matches("linux pslist", PSLIST)


def form(qtbot):
    dialog = QDialog()
    qtbot.addWidget(dialog)
    f = HuntForm([PSLIST, HTTP, NETSTAT], FakeLookups(), dialog)
    f.artifact_box.setParent(dialog)
    f.dialog = dialog  # keep it alive
    return f


def test_artifacts_are_found_by_name_and_description(qtbot):
    f = form(qtbot)
    f.search.setText("windows pslist")
    assert PSLIST in shown(f.artifacts) and NETSTAT not in shown(f.artifacts)
    qtbot.waitUntil(lambda: shown(f.artifacts) == [HTTP, PSLIST], timeout=3000)  # once descriptions arrive
    f.search.clear()
    assert len(shown(f.artifacts)) == 3


def test_selected_artifacts_stay_visible(qtbot):
    f = form(qtbot)
    f.set_target([NETSTAT], "", [], [])
    f.search.setText("pslist")
    assert NETSTAT in shown(f.artifacts) and f.checked() == [NETSTAT]


def test_the_search_also_applies_to_server_artifacts_loaded_later(qtbot):
    f = form(qtbot)
    f.search.setText("windows")
    f.show_all.setChecked(True)
    qtbot.waitUntil(lambda: f.artifacts.count() == 5, timeout=3000)
    assert "Windows.Unmapped" in shown(f.artifacts) and "Linux.Unmapped" not in shown(f.artifacts)


def test_enter_in_the_search_box_never_launches(qtbot):
    dlg = LaunchDialog([PSLIST], "export_", FakeLookups())
    qtbot.addWidget(dlg)
    dlg.show()
    dlg.artifacts.item(0).setCheckState(Qt.CheckState.Checked)
    assert dlg.launch_button.isEnabled()
    qtbot.keyClick(dlg.hunt_form.search, Qt.Key.Key_Return)
    assert dlg.isVisible() and dlg.result() == 0


def test_escape_clears_the_search_before_it_closes_the_dialog(qtbot):
    dlg = LaunchDialog([PSLIST], "export_", FakeLookups())
    qtbot.addWidget(dlg)
    dlg.show()
    dlg.hunt_form.search.setText("x")
    qtbot.keyClick(dlg.hunt_form.search, Qt.Key.Key_Escape)
    assert dlg.isVisible() and dlg.hunt_form.search.text() == ""


def test_export_hunts_are_found_by_id_description_and_artifact(qtbot):
    dlg = ExportDialog(FakeLookups())
    qtbot.addWidget(dlg)
    dlg.search.setText("netstat export")  # typed before the hunts have arrived
    qtbot.waitUntil(lambda: dlg.list.count() == 2, timeout=3000)
    assert shown(dlg.list) == ["H.BBB"]
    dlg.search.setText("h.aaa")
    assert shown(dlg.list) == ["H.AAA"]


def pick(qtbot, **kwargs):
    dlg = PickDialog("Pick", [(PSLIST, ""), (HTTP, "NotInPslist"), (NETSTAT, "")], **kwargs)
    qtbot.addWidget(dlg)
    dlg.show()
    return dlg


def test_pick_with_the_keyboard(qtbot):
    dlg = pick(qtbot)
    qtbot.keyClicks(dlg.search, "windows pslist")
    qtbot.keyClick(dlg.search, Qt.Key.Key_Down)
    qtbot.keyClick(dlg.search, Qt.Key.Key_Return)
    assert dlg.result() == 1 and dlg.picked() == HTTP


def test_nothing_can_be_picked_without_a_match(qtbot):
    dlg = pick(qtbot)
    dlg.search.setText("zzz")
    qtbot.keyClick(dlg.search, Qt.Key.Key_Return)
    assert dlg.isVisible() and dlg.picked() is None and not dlg.ok_button.isEnabled()


def test_a_new_name_can_be_typed_where_allowed(qtbot):
    dlg = pick(qtbot, accept_typed=lambda text: " " not in text)
    dlg.search.setText("Custom.Thing")
    assert dlg.picked() == "Custom.Thing"
    dlg.search.setText("custom thing")
    assert dlg.picked() is None
    dlg.search.setText(PSLIST)
    assert dlg.list.count() == 3  # an existing name is not offered twice


def test_combo_opens_a_searchable_list(qtbot):
    combo = SearchCombo("Pick")
    qtbot.addWidget(combo)
    combo.addItems([PSLIST, HTTP, NETSTAT])
    chosen = []
    combo.currentTextChanged.connect(chosen.append)
    combo.showPopup()
    assert combo.popup.picked() == PSLIST  # starts on the current item
    combo.popup.search.setText("netstat")
    qtbot.keyClick(combo.popup.search, Qt.Key.Key_Return)
    assert combo.currentText() == NETSTAT and chosen == [NETSTAT]


def test_mapping_editor_pickers_are_searchable(qtbot, tmp_path):
    for name in (PSLIST, HTTP):
        (tmp_path / f"{name}.yaml").write_text("fields:\n  Pid:\n    target: process.pid\n    type: long\n")
    dlg = MappingsDialog(str(tmp_path), FakeLookups())
    qtbot.addWidget(dlg)
    qtbot.waitUntil(lambda: bool(dlg._descriptions), timeout=3000)
    assert isinstance(dlg.hunt_combo, SearchCombo)
    dlg.artifact_combo.showPopup()
    dlg.artifact_combo.popup.search.setText("reports pid")
    assert dlg.artifact_combo.popup.picked() == HTTP
    dlg.artifact_combo.popup.reject()
