# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QLabel

from gui.hunts_panel import LEGEND, HuntsPanel, item_text
from gui.style import COLORS
from state import ProcessedHunt, mark_exported, save_state

HUNTS = [
    ProcessedHunt("H.NEW", "exported", "export_a", "2026-11-29T12:00:00+00:00"),
    ProcessedHunt("H.OLD", "failed", "export_b", "2026-11-29T10:00:00+00:00", 3, "bad"),
]


def make(qtbot):
    panel = HuntsPanel()
    qtbot.addWidget(panel)
    return panel


def test_processed_hunts_in_order_and_pending_on_request(qtbot):
    panel = make(qtbot)
    panel.set_processed(HUNTS)
    panel.set_pending([("H.RUN", "export_c", "not finished"), ("H.NEW", "export_a", "not finished")])
    assert panel.hunt_ids() == ["H.NEW", "H.OLD"]
    panel.show_pending.setChecked(True)
    assert panel.hunt_ids() == ["H.RUN", "H.NEW", "H.OLD"]  # already-processed H.NEW not repeated


def test_filter_matches_id_and_description(qtbot):
    panel = make(qtbot)
    panel.set_processed(HUNTS)
    panel.filter_edit.setText("export_b")
    assert panel.hunt_ids() == ["H.OLD"]


def test_item_text_shows_status_details():
    assert item_text(ProcessedHunt("H.1", "failed", "export_b", "", 3, "bad")) == \
        "H.1\nexport_b · failed after 3 attempts"
    assert item_text(ProcessedHunt("H.2", "pending", "export_c", "", 0, "no mapping")) == \
        "H.2\nexport_c · waiting: no mapping"


def test_load_state_file(qtbot, tmp_path):
    path = str(tmp_path / "state.json")
    save_state(path, mark_exported({"exported_hunts": []}, "H.X", "export_x"))
    panel = make(qtbot)
    panel.load_state_file(path)
    assert panel.hunt_ids() == ["H.X"]
    assert panel.count_label.text() == "1"


def test_selection_survives_a_rebuild(qtbot):
    panel = make(qtbot)
    panel.set_processed(HUNTS)
    panel.list.setCurrentRow(1)
    panel.set_processed(HUNTS)
    assert panel.list.currentItem() is not None
    assert panel.list.currentItem().data(Qt.ItemDataRole.UserRole)[0] == "H.OLD"


def test_unknown_status_does_not_raise(qtbot):
    panel = make(qtbot)
    panel.set_processed([ProcessedHunt("H.X", "mystery", "export_x", "")])
    assert panel.hunt_ids() == ["H.X"]


def test_double_click_asks_for_the_hunt_log(qtbot):
    panel = make(qtbot)
    panel.set_processed(HUNTS)
    asked = []
    panel.show_hunt_log.connect(lambda hunt_id, description: asked.append((hunt_id, description)))
    panel.list.itemDoubleClicked.emit(panel.list.item(1))
    assert asked == [("H.OLD", "export_b")]


def test_legend_covers_every_status_with_its_own_colour(qtbot):
    panel = make(qtbot)
    statuses = [status for status, _, _ in LEGEND]
    assert set(statuses) == {"exported", "mismatch", "retrying", "failed", "skipped", "pending"}
    assert len({COLORS[status] for status in statuses}) == len(statuses)
    shown = [label.text() for label in panel.legend.findChildren(QLabel) if label.text()]
    assert shown == [text for _, text, _ in LEGEND]


def test_a_mismatch_hunt_says_so_and_lists_the_fields_on_hover(qtbot):
    panel = make(qtbot)
    panel.set_processed([ProcessedHunt("H.1", "mismatch", "export_x", "", 0, "A1 is missing x")])
    assert panel.list.item(0).text() == "H.1\nexport_x · exported, fields missing"
    assert panel.list.item(0).toolTip() == "A1 is missing x"


def test_skipped_hunts_and_the_reopen_button(qtbot):
    assert item_text(ProcessedHunt("H.1", "skipped", "export_x", skipped=2)) == "H.1\nexport_x · skipped"
    assert item_text(ProcessedHunt("H.1", "exported", "export_x", skipped=2)) == "H.1\nexport_x · exported, 2 skipped"
    panel = make(qtbot)
    assert panel.missing_button.isHidden()
    panel.set_missing_count(2)
    assert not panel.missing_button.isHidden() and "(2)" in panel.missing_button.text()
    with qtbot.waitSignal(panel.show_missing, timeout=1000):
        panel.missing_button.click()
    panel.set_missing_count(0)
    assert panel.missing_button.isHidden()


def test_scheduled_hunts_are_marked(qtbot):
    from gui.hunts_panel import HuntsPanel
    from state import ProcessedHunt
    panel = HuntsPanel()
    qtbot.addWidget(panel)
    panel.set_hunt_prefix("export_")
    panel.set_processed([ProcessedHunt("H.1", "exported", "export_scheduled_ps_2026-12-28_1800", "", 0, ""),
                         ProcessedHunt("H.2", "exported", "export_ps", "", 0, "")])
    assert panel.list.item(0).text().startswith("H.1  ⏱\n")
    assert panel.list.item(1).text().startswith("H.2\n")


def test_filter_words_match_in_any_order(qtbot):
    from gui.hunts_panel import HuntsPanel
    from state import ProcessedHunt
    panel = HuntsPanel()
    qtbot.addWidget(panel)
    panel.set_processed([ProcessedHunt("H.1", "exported", "export_scheduled_evtx", "", 0, ""),
                         ProcessedHunt("H.2", "exported", "export_evtx", "", 0, "")])
    panel.filter_edit.setText("evtx scheduled")
    assert panel.hunt_ids() == ["H.1"]


def test_a_damaged_state_file_keeps_the_list_and_is_reported_once(qtbot, tmp_path, capsys):
    path = tmp_path / "state.json"
    save_state(str(path), mark_exported({"exported_hunts": []}, "H.X", "export_x"))
    panel = make(qtbot)
    panel.load_state_file(str(path))
    path.write_text("{")
    panel.load_state_file(str(path))
    panel.load_state_file(str(path))
    assert panel.hunt_ids() == ["H.X"]
    assert capsys.readouterr().err.count("state.json") == 1
