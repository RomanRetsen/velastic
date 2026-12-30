# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QGuiApplication, QPalette
from PyQt6.QtWidgets import QMessageBox

import accounts as ac
from account_baseline import add_to_baseline, load_baseline
from gui import accounts_dialog as ad
from tests.test_accounts import ANNA, BOB, progress, row, snap
from tests.test_gui_network_map_dialog import Jobs

PROGRESS, MESSAGE, RESULT = 0, 1, 2  # pages


class Lookups:
    start_accounts, accounts_progress, accounts, stop_hunt = "start", "progress", "load", "stop"  # see Jobs


@pytest.fixture
def jobs(monkeypatch):
    calls = Jobs()
    monkeypatch.setattr(ad, "run_in_background", calls)
    return calls


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(ad.time, "monotonic", lambda: now[0])
    return now


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "baseline.json")


@pytest.fixture
def dialog(qtbot, jobs, clock, path):
    dlg = ad.AccountsDialog(Lookups, path)
    qtbot.addWidget(dlg)
    dlg.show()
    dlg.collect(reuse=True)
    return dlg


def load(dialog, jobs, snapshot):
    """Bring the dialog to `snapshot`, from its start or by collecting again."""
    if not jobs:
        dialog.again_button.click()
    jobs.finish("start", ("H.1", 0.0))
    jobs.finish("progress", progress())
    jobs.finish("load", snapshot)
    assert not jobs and dialog.pages.currentIndex() == RESULT


def answer(monkeypatch, button):
    asked = []
    monkeypatch.setattr(ad.QMessageBox, "question", lambda _parent, _title, text: asked.append(text) or button)
    return asked


def pick(dialog, account, client_id):
    table = dialog.model.table
    dialog.view.setCurrentIndex(dialog.model.index(table.accounts.index(account), table.computers.index(client_id)))


def test_only_the_progress_shows_until_all_have_answered(dialog, jobs, clock):
    assert dialog.pages.currentIndex() == PROGRESS and not dialog.cancel_button.isEnabled()
    assert "experimental" in dialog.windowTitle()
    assert jobs[0][1] == (True,)
    jobs.finish("start", ("H.1", 100.0))  # a hunt that is already running
    clock[0] += 30
    jobs.finish("progress", progress(answered=("C.1", "C.2", "C.3"), waiting=("C.4",)))
    assert dialog.progress_label.text() == ("Reading logon events… 3 of 4 online Windows computers have answered.\n"
                                            "2:10 of at most 10:00")
    assert (dialog.progress_bar.value(), dialog.progress_bar.maximum()) == (3, 4)
    assert dialog.cancel_button.isEnabled() and dialog._poll_timer.isActive()
    dialog._check()
    jobs.finish("progress", progress(answered=("C.1", "C.2", "C.3", "C.4")))
    assert jobs[0][1][0] == "H.1" and dialog.pages.currentIndex() == PROGRESS
    jobs.finish("load", snap(row()))
    assert dialog.pages.currentIndex() == RESULT


def test_after_ten_minutes_the_result_is_shown_as_it_is(dialog, jobs, clock):
    jobs.finish("start", ("H.1", 0.0))
    clock[0] += 600
    jobs.finish("progress", progress(answered=("C.1",), waiting=("C.2",)))
    jobs.finish("load", snap(row(), answered=("C.1",), waiting=("C.3",)))
    assert "No answer yet: PC3" in dialog.notes.text()


def test_computers_that_may_still_connect_get_two_minutes(dialog, jobs, clock):
    jobs.finish("start", ("H.1", 0.0))
    jobs.finish("progress", progress(offline=("C.3",)))
    assert dialog.progress_label.text().startswith("2 of 2 online Windows computers have answered. Waiting until 2:00")
    clock[0] += 60
    dialog._check()
    jobs.finish("progress", progress(waiting=("C.3",)))  # it has connected
    clock[0] += 60
    dialog._check()
    jobs.finish("progress", progress(waiting=("C.3",)))
    assert dialog.pages.currentIndex() == PROGRESS  # reading takes as long as it takes
    dialog._check()
    jobs.finish("progress", progress(answered=("C.1", "C.2", "C.3"), offline=("C.4",)))
    assert jobs.pop(0)[0] == "load"


def test_show_now_does_not_stop_the_hunt(dialog, jobs):
    jobs.finish("start", ("H.1", 0.0))
    assert not dialog.now_button.isEnabled()
    jobs.finish("progress", progress(answered=("C.1",), waiting=("C.2",)))
    dialog.now_button.click()
    assert [job[0] for job in jobs] == ["load"] and not dialog._poll_timer.isActive()


def test_a_late_answer_is_added(dialog, jobs, clock):
    load(dialog, jobs, snap(row(), answered=("C.1", "C.2"), offline=("C.3",)))
    assert "added by themselves" in dialog.status.text() and dialog._follow_timer.isActive()
    pick(dialog, ANNA, "C.1")
    dialog._follow()
    jobs.finish("progress", progress())
    assert not jobs and dialog._follow_timer.isActive()  # nothing new
    dialog._follow()
    jobs.finish("progress", progress(answered=("C.1", "C.2", "C.3")))
    jobs.finish("load", snap(row(), row("C.3", BOB, "bob"), answered=("C.1", "C.2", "C.3")))
    assert dialog.model.columnCount() == 2 and dialog.pages.currentIndex() == RESULT
    assert dialog.details.toPlainText().startswith("CORP\\anna")  # the selection stays
    clock[0] += 600
    dialog._follow()
    jobs.fail("progress", "tunnel down")
    assert dialog._follow_timer.isActive()
    dialog._follow_timer.stop()
    dialog._follow()
    jobs.finish("progress", progress(answered=("C.1", "C.2", "C.3")))
    assert not dialog._follow_timer.isActive() and "added by themselves" not in dialog.status.text()


def test_late_answers_of_an_earlier_hunt_are_ignored(dialog, jobs):
    load(dialog, jobs, snap(row()))
    dialog._follow()
    late = jobs.pop(0)
    dialog.again_button.click()
    late[2](progress(answered=("C.1", "C.2", "C.3")))
    assert [job[0] for job in jobs] == ["start"] and not dialog._follow_timer.isActive()


def test_only_what_the_question_was_about_is_saved(dialog, jobs, path, monkeypatch):
    load(dialog, jobs, snap(row()))

    def question(*_args):
        dialog._late("H.1", snap(row(), row("C.3", BOB, "eve"), answered=("C.1", "C.2", "C.3")))
        return QMessageBox.StandardButton.Yes
    monkeypatch.setattr(ad.QMessageBox, "question", question)
    dialog.save_button.click()
    assert set(load_baseline(path)) == {"C.1", "C.2"} and dialog.model.columnCount() == 2


def test_nobody_has_answered_yet(dialog, jobs):
    jobs.finish("start", ("H.1", 0.0))
    jobs.finish("progress", progress(answered=()))
    assert dialog.pages.currentIndex() == PROGRESS and dialog._poll_timer.isActive()


def test_cancel_stops_the_hunt_and_shows_what_arrived(dialog, jobs):
    jobs.finish("start", ("H.1", 0.0))
    late = jobs.pop(0)  # a check that is still running
    dialog.cancel_button.click()
    assert jobs[0][:2] == ("stop", ("H.1",))
    late[2](progress())
    assert len(jobs) == 1  # it doesn't load twice
    jobs.finish("stop", None)
    jobs.finish("load", snap(row(), answered=("C.1",), waiting=("C.3",)))
    assert dialog.status.text().endswith("Cancelled.")


def test_a_hunt_that_cannot_be_stopped(dialog, jobs):
    jobs.finish("start", ("H.1", 0.0))
    jobs.clear()
    dialog.cancel_button.click()
    jobs.fail("stop", "denied")
    jobs.finish("load", snap(row()))
    assert dialog.status.text().endswith("The hunt could not be stopped: denied")


def test_a_failed_check_is_tried_again(dialog, jobs, clock):
    jobs.finish("start", ("H.1", 0.0))
    jobs.fail("progress", "tunnel down")
    assert "tunnel down" in dialog.progress_label.text() and dialog._poll_timer.isActive()
    clock[0] += 600
    dialog._check()
    jobs.fail("progress", "tunnel down")
    assert dialog.pages.currentIndex() == MESSAGE and "tunnel down" in dialog.message.text()


def test_a_failure_keeps_the_last_result(dialog, jobs):
    jobs.fail("start", "no Windows computer is online")
    assert dialog.pages.currentIndex() == MESSAGE and "no Windows" in dialog.message.text()
    dialog.retry_button.click()
    load(dialog, jobs, snap(row()))
    dialog.again_button.click()
    assert jobs[0][:2] == ("start", (False,))
    jobs.fail("start", "server down")
    assert dialog.pages.currentIndex() == RESULT and "server down" in dialog.problem.text()
    assert dialog.model.rowCount() == 1


def test_the_first_result_becomes_the_baseline(dialog, jobs, path, monkeypatch):
    load(dialog, jobs, snap(row(count=3), row("C.2", BOB, "bob")))
    assert "No baseline yet" in dialog.status.text() and not dialog.only_new.isEnabled()
    asked = answer(monkeypatch, QMessageBox.StandardButton.No)
    dialog.save_button.click()
    assert "attacker" in asked[0] and load_baseline(path) == {}
    answer(monkeypatch, QMessageBox.StandardButton.Yes)
    dialog.save_button.click()
    assert set(load_baseline(path)) == {"C.1", "C.2"} and "0 new." in dialog.status.text()
    dialog.clear_button.click()
    assert load_baseline(path) == {} and "No baseline yet" in dialog.status.text()


@pytest.fixture
def changed(dialog, jobs, path):
    """PC1 and PC2 are in the baseline; anna's remote desktop logon on PC1 is new."""
    add_to_baseline(path, snap(row(), row("C.2", BOB, "bob")), "2026-12-01")
    load(dialog, jobs, snap(row(count=2), row(logon_type=10, ip="10.0.0.9"), row("C.2", BOB, "bob"),
                            row("C.2", logon_type=4)))
    return dialog


def test_changes_are_marked_and_can_be_approved(changed, path):
    index = changed.model.index(0, 0)
    assert index.data() == "3  new" and "Remote desktop: 1" in index.data(Qt.ItemDataRole.ToolTipRole)
    assert "1 new." in changed.status.text() and changed.background.text() == "Background logons (1 new)"
    changed.only_new.setChecked(True)
    assert (changed.model.rowCount(), changed.model.columnCount()) == (1, 1)
    pick(changed, ANNA, "C.1")
    assert "NEW: first time here: remote desktop" in changed.details.toPlainText()
    assert changed.expected_button.isVisible()
    changed.expected_button.click()
    assert (ANNA, ac.RDP, "") in load_baseline(path)["C.1"] and "0 new." in changed.status.text()
    assert changed.model.rowCount() == 0 and not changed.expected_button.isVisible()
    assert changed.background.text() == "Background logons (1 new)"  # another cell


def test_filters(changed):
    assert changed.model.rowCount() == 2
    changed.group.setCurrentIndex(changed.group.findData(ac.RDP))
    assert changed.model.rowCount() == 1
    changed.group.setCurrentIndex(0)
    changed.search.setText("bob")
    changed._draw()
    assert changed.model.headerData(0, Qt.Orientation.Vertical) == "CORP\\bob"
    changed.search.clear()
    changed.background.setChecked(True)
    assert len(changed.model.table.cells) == 3


def test_the_selection_survives_a_filter(changed):
    pick(changed, BOB, "C.2")
    changed.background.setChecked(True)
    assert changed.model.key(changed.view.currentIndex()) == (BOB, "C.2")
    assert changed.details.toPlainText().startswith("CORP\\bob")
    changed.only_new.setChecked(True)
    assert changed.details.toPlainText() == ""


def test_an_empty_cell_shows_nothing(changed):
    pick(changed, ANNA, "C.1")
    pick(changed, ANNA, "C.2")
    assert changed.details.toPlainText() == "" and changed.model.data(changed.view.currentIndex()) is None


def test_a_computer_outside_the_baseline_says_so(dialog, jobs, path):
    add_to_baseline(path, snap(row(), answered=("C.1",)), "2026-12-01", {("C.1", (ANNA, ac.KEYBOARD, ""))})
    load(dialog, jobs, snap(row(), row("C.2")))
    titles = [dialog.model.headerData(c, Qt.Orientation.Horizontal) for c in range(2)]
    assert titles == ["PC1", "PC2\n(not compared)"]


def test_a_damaged_baseline_is_reported_and_kept(dialog, jobs, path, monkeypatch):
    with open(path, "w") as f:
        f.write("{")
    load(dialog, jobs, snap(row()))
    assert "cannot read" in dialog.problem.text()
    answer(monkeypatch, QMessageBox.StandardButton.Yes)
    warned = []
    monkeypatch.setattr(ad.QMessageBox, "warning", lambda *args: warned.append(args[2]))
    dialog.save_button.click()
    assert "cannot read" in warned[0] and open(path).read() == "{"


def test_the_list_shows_where_logons_came_from(changed):
    lines = [[changed.sorted_routes.index(r, c).data() for c in range(5)] for r in range(3)]
    assert lines[0] == ["CORP\\anna", "10: remote desktop", "10.0.0.9", "PC1", "1"]
    assert ["CORP\\bob", "2: interactive", ac.SAME, "PC2", "1"] in lines
    assert changed.sorted_routes.index(0, 6).data() == "new"
    changed.list.sortByColumn(4, Qt.SortOrder.DescendingOrder)
    assert changed.sorted_routes.index(0, 4).data() == "2"
    changed.background.setChecked(True)
    assert changed.sorted_routes.rowCount() == 4
    changed.search.setText("10.0.0.9")
    changed._draw()
    assert changed.sorted_routes.rowCount() == 2  # that cell, with its keyboard logons


def test_a_line_opens_its_cell_and_can_be_copied(changed):
    row_ = next(r for r in range(3) if changed.sorted_routes.index(r, 0).data() == "CORP\\bob")
    changed._pick_route(changed.sorted_routes.index(row_, 0))
    assert changed.details.toPlainText().startswith("CORP\\bob\non PC2")
    changed.list.selectRow(row_)
    changed._copy_routes()
    title, line = QGuiApplication.clipboard().text().split("\n")
    assert title.startswith("Account\tLogon type\tSource")
    assert line.startswith("CORP\\bob\t2: interactive\tsame computer\tPC2")


def test_copying_cells(changed):
    changed.view.selectAll()
    changed._copy_cells()
    assert QGuiApplication.clipboard().text() == "\tPC1\tPC2\nCORP\\anna\t3  new\t\nCORP\\bob\t\t1"


def _contrast(a: QColor, b: QColor) -> float:
    def luminance(color):
        parts = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in color.getRgbF()[:3]]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("base, text", [("#ffffff", "#202329"), ("#1e1f22", "#e6e6e6")])
def test_numbers_stay_readable_on_the_darkest_cell(qapp, base, text):
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Base, QColor(base))
    assert _contrast(ad.heat_color(palette, 1.0), QColor(text)) >= 4.5
