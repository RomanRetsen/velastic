# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QImage, QPalette

import network_map as nm
from gui import network_map_dialog as nmd
from gui import network_map_scene as scene
from gui.style import COLORS
from known_devices import load_known
from map_layout import SavedLayout, connect, disconnect, load_layout
from tests.test_network_map import client, linux_arp, make, many, row, seen


class Lookups:
    network_map, start_scan, scan_progress = "map", "start", "progress"  # never called: see Jobs


class Jobs(list):
    """The background calls the dialog made: (what, arguments, on_done, on_error)."""

    def __call__(self, fn, *args, on_done, on_error):
        self.append((fn, args, on_done, on_error))

    def finish(self, what, result):
        fn, _args, on_done, _on_error = self.pop(0)
        assert fn == what
        on_done(result)

    def fail(self, what, message):
        fn, _args, _on_done, on_error = self.pop(0)
        assert fn == what
        on_error(message)


@pytest.fixture
def jobs(monkeypatch):
    calls = Jobs()
    monkeypatch.setattr(nmd, "run_in_background", calls)
    return calls


@pytest.fixture
def dialog(qtbot, jobs, tmp_path):
    dlg = nmd.NetworkMapDialog(Lookups, str(tmp_path / "known.yaml"), str(tmp_path / "layout.json"))
    qtbot.addWidget(dlg)
    dlg.show()
    dlg.refresh()
    return dlg


@pytest.fixture
def loaded(dialog, jobs):
    """The dialog with network() shown and its search over."""
    jobs.finish("map", network())
    jobs.finish("start", "H.1")
    dialog._check_scan()
    jobs.finish("progress", (3, 0))
    jobs.finish("map", network())
    assert not jobs
    return dialog


def network():
    """A big subnet (starts collapsed), a small one, one host in both, one unknown."""
    return make({**many(40), "C.small": [row("10.1.0.1")],
                 "C.both": [row("10.0.0.254", "ffff0000"), row("10.1.0.254")], "C.unknown": None})


ROUTER, OTHER = "40:48:6e:00:00:01", "40:48:6e:00:00:02"


def with_devices():
    return seen({"C.1": [row("10.1.0.1")]}, {"C.1": [linux_arp("10.1.0.99", ROUTER), linux_arp("10.1.0.7", OTHER)]})


def click(qtbot, dlg, kind, key):
    spots = {"hub": dlg.layout_.hubs, "host": dlg.layout_.hosts, "device": dlg.layout_.devices}[kind]
    dlg.view.centerOn(spots[key].x, spots[key].y)
    qtbot.mouseClick(dlg.view.viewport(), Qt.MouseButton.LeftButton,
                     pos=dlg.view.mapFromScene(spots[key].x, spots[key].y))


def test_the_clients_are_shown_first_and_the_devices_when_the_search_is_over(dialog, jobs):
    assert dialog.status.text() == "Loading from Velociraptor…" and not dialog.refresh_button.isEnabled()
    dialog.refresh()
    assert len(jobs) == 1 and not dialog.notice.isVisible()  # one load at a time
    jobs.finish("map", network())
    assert dialog.status.text().startswith("43 clients, 2 subnets, 1 with unknown subnet.")
    assert set(dialog.layout_.hosts) == {"C.small", "C.both", "C.unknown"}
    assert dialog.refresh_button.isEnabled() and dialog.export_button.isEnabled()

    assert dialog.notice.isVisible() and dialog.notice.text() == "Searching for hidden endpoints…"
    assert dialog.notice.palette().color(QPalette.ColorRole.WindowText).name() == COLORS["error"]
    assert not dialog.scan_button.isEnabled() and jobs[0][1] == (True,)  # joins a search still running
    jobs.finish("start", "H.1")
    assert dialog._scan_timer.isActive()
    dialog._check_scan()
    assert jobs[0][1] == ("H.1",)
    jobs.finish("progress", (0, 0))  # nobody has answered yet
    dialog._check_scan()
    jobs.finish("progress", (1, 2))
    assert dialog.notice.text() == "Searching for hidden endpoints… 1 of 3 online clients have answered"
    dialog._check_scan()
    jobs.finish("progress", (3, 0))
    assert not dialog.notice.isVisible() and dialog.scan_button.isEnabled()
    jobs.finish("map", with_devices())
    assert set(dialog.layout_.devices) == {ROUTER, OTHER}
    assert not jobs  # loading again doesn't search again
    dialog.scan_button.click()
    assert jobs[0][:2] == ("start", (False,))  # the button always launches a new one


def test_the_search_stops_waiting_for_slow_clients(dialog, jobs, monkeypatch):
    jobs.finish("map", network())
    jobs.finish("start", "H.1")
    monkeypatch.setattr(nmd, "SCAN_WAIT", -1)
    dialog._check_scan()
    jobs.finish("progress", (2, 1))
    jobs.finish("map", with_devices())
    assert dialog.layout_.devices and "haven't answered the search yet" in dialog.status.text()


@pytest.mark.parametrize("step", ["start", "progress"])
def test_a_failed_search_keeps_the_map(dialog, jobs, step):
    jobs.finish("map", network())
    if step == "progress":
        jobs.finish("start", "H.1")
        dialog._check_scan()
    jobs.fail(step, "[START_HUNT] denied")
    jobs.finish("map", network())
    assert not dialog.notice.isVisible() and dialog.scan_button.isEnabled() and not jobs
    assert "The search for hidden endpoints failed: [START_HUNT] denied" in dialog.status.text()
    assert dialog.layout_.hosts


def test_no_search_when_no_client_is_online(dialog, jobs):
    jobs.finish("map", nm.build_map([client("C.1", age=9999)], {}))
    assert not jobs and not dialog.notice.isVisible() and dialog.scan_button.isEnabled()
    assert "No client is online to search" in dialog.status.text()


def test_a_load_running_when_the_search_ends_is_repeated(dialog, jobs):
    jobs.finish("map", network())
    jobs.finish("start", "H.1")
    dialog.refresh()
    dialog._scan_answered((3, 0))
    jobs.finish("map", network())
    jobs.finish("map", with_devices())
    assert dialog.layout_.devices and not jobs


def test_an_error_keeps_the_last_map(loaded, jobs):
    loaded.refresh()
    jobs.fail("map", "server down")
    assert loaded.status.text() == "Could not load the map: server down"
    assert loaded.network is not None and loaded.view.scene().items()
    assert loaded.refresh_button.isEnabled()


def test_an_error_at_the_first_load_starts_no_search(dialog, jobs):
    jobs.fail("map", "server down")
    assert not jobs and not dialog.notice.isVisible()


def test_no_clients(dialog, jobs):
    jobs.finish("map", nm.build_map([], {}))
    assert dialog.status.text().startswith("The server lists no clients.")
    assert not dialog.export_button.isEnabled() and not jobs


def test_clicking_a_hub_opens_and_closes_it_and_refresh_keeps_that(loaded, jobs, qtbot):
    click(qtbot, loaded, "hub", "10.0.0.0/16")
    assert len(loaded.layout_.hosts) == 43
    click(qtbot, loaded, "hub", "10.1.0.0/24")
    assert "C.small" not in loaded.layout_.hosts
    loaded.refresh()
    jobs.finish("map", network())
    assert loaded.expanded == {"10.0.0.0/16"}


def test_clicking_a_host_shows_its_details_but_dragging_does_not(loaded, jobs, qtbot):
    viewport, spot = loaded.view.viewport(), loaded.layout_.hosts["C.small"]
    loaded.view.centerOn(spot.x, spot.y)
    pos = loaded.view.mapFromScene(spot.x, spot.y)
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=pos)
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=pos + QPoint(30, 0))
    assert loaded.details.toPlainText() == ""
    click(qtbot, loaded, "host", "C.small")
    assert "10.1.0.1" in loaded.details.toPlainText()


def test_search_dims_the_rest_and_opens_collapsed_subnets(loaded, jobs):

    def bright():
        return {item.data(scene.NODE)[1] for item in loaded.view.scene().items()
                if item.data(scene.NODE) and item.data(scene.NODE)[1] and item.opacity() == 1}
    loaded.search.setText("C.10.0.0.7")
    loaded._search()
    assert bright() == {"10.0.0.0/16", "C.10.0.0.7"}
    loaded.search.setText("nothing like this")
    loaded._search()
    assert bright() == set()
    loaded.search.clear()
    loaded._search()
    assert "C.10.0.0.7" not in loaded.layout_.hosts and "C.small" in bright()  # collapsed again


@pytest.mark.parametrize("name", ["map.svg", "map.png"])
def test_export_writes_the_picture(loaded, jobs, tmp_path, name):
    path = tmp_path / name
    loaded.export_to(str(path))
    if name.endswith("svg"):
        text = path.read_text(encoding="utf-8")
        assert "10.1.0.0/24" in text and "Windows" in text
    else:
        image = QImage(str(path))
        assert image.width() > 500 and image.pixelColor(2, 2).name() == "#ffffff"


@pytest.mark.parametrize("name", ["map.svg", "map.png"])
def test_export_to_a_bad_path_is_an_error(loaded, jobs, tmp_path, name):
    with pytest.raises(OSError, match="cannot write"):
        loaded.export_to(str(tmp_path / "missing" / name))


@pytest.fixture
def devices(loaded, jobs):
    loaded.refresh()
    jobs.finish("map", with_devices())
    return loaded


def test_unknown_devices_are_listed_until_something_is_selected(devices, qtbot):
    assert devices.details.toPlainText().startswith("2 unknown devices without agent:")
    assert devices.known_button.isHidden()
    click(qtbot, devices, "device", ROUTER)
    assert "In the ARP cache of" in devices.details.toPlainText() and devices.known_button.text() == "Mark as known…"
    click(qtbot, devices, "host", "C.1")
    assert devices.known_button.isHidden()
    devices.view.node_clicked.emit("", "")  # the background
    assert devices.details.toPlainText().startswith("2 unknown")


def test_a_device_is_marked_as_known_and_forgotten(devices, jobs, monkeypatch):
    def colour():
        return next(item.brush().color().name() for item in devices.view.scene().items()
                    if item.data(scene.NODE) == ("device", ROUTER) and "no Velociraptor agent" in item.toolTip())
    answers = [("  ", True), ("Router", False), (" Router ", True)]
    monkeypatch.setattr(nmd.QInputDialog, "getText", lambda *args: answers.pop(0))
    devices._clicked("device", ROUTER)
    devices.known_button.click()
    devices.known_button.click()
    assert colour() == scene.UNKNOWN_DEVICE and load_known(devices._known_path) == {}
    devices.known_button.click()
    assert colour() == scene.KNOWN_DEVICE and load_known(devices._known_path) == {ROUTER: "Router"}
    assert "(1 known)" in devices.status.text() and devices.known_button.text() == "Forget this device"
    devices.refresh()
    jobs.finish("map", with_devices())
    assert devices.network.devices[ROUTER].name == "Router"
    assert devices.details.toPlainText().startswith("Router")  # still selected
    devices.known_button.click()
    assert colour() == scene.UNKNOWN_DEVICE and load_known(devices._known_path) == {}


def test_a_damaged_list_of_known_devices_is_reported_and_kept(devices, jobs, monkeypatch):
    shown = []
    monkeypatch.setattr(nmd.QInputDialog, "getText", lambda *args: ("Router", True))
    monkeypatch.setattr(nmd.QMessageBox, "warning", lambda *args: shown.append(args[-1]))
    with open(devices._known_path, "w") as f:
        f.write("devices: [")
    devices.refresh()
    jobs.finish("map", with_devices())
    assert "Known devices: cannot read" in devices.status.text() and devices.layout_.devices
    devices._clicked("device", ROUTER)
    devices.known_button.click()
    assert "cannot read" in shown[0] and open(devices._known_path).read() == "devices: ["


def test_searching_for_no_agent_lights_the_unknown_devices(devices):
    devices.network = nm.with_names(devices.network, {ROUTER: "Router"})
    devices.search.setText("no agent")
    devices._search()
    assert devices._lit() == ({"10.1.0.0/24"}, {OTHER})


def test_a_new_load_fits_the_map_unless_the_user_moved_it(loaded, jobs):
    fits = []
    loaded.view.fit = lambda: fits.append(1)
    for loaded.view.moved in (False, True):
        loaded.refresh()
        jobs.finish("map", with_devices())
    assert fits == [1]


def test_the_red_line_does_not_push_the_map_out_of_view(dialog, jobs, qtbot):
    dialog.resize(1100, 500)
    qtbot.wait(20)
    jobs.finish("map", make({**many(4), "C.unknown": None}))  # taller than wide, so the height decides the zoom
    assert dialog.notice.isVisible()
    view = dialog.view

    def fits():
        shown = view.mapToScene(view.viewport().rect()).boundingRect()
        return shown.adjusted(-2, -2, 2, 2).contains(view.scene().sceneRect())
    qtbot.waitUntil(fits)
    view.scale(3, 3)
    view.moved = True
    dialog.resize(900, 600)
    qtbot.wait(50)
    assert not fits()  # the user's own zoom is kept


# ---- table -------------------------------------------------------------------

def listed(dlg):
    return {shown.node[1] for shown in dlg.table.shown_rows()}


def test_the_table_replaces_the_map_and_back(loaded, jobs):
    assert loaded.view.isVisible() and loaded.map_button.isChecked()
    loaded.table_button.click()
    assert loaded.table.isVisible() and not loaded.view.isVisible()
    assert not loaded.fit_button.isEnabled() and not loaded.legend.isVisible()
    assert len(loaded.table.shown_rows()) == 44  # also the hosts of the collapsed subnet; C.both has two addresses
    loaded.map_button.click()
    assert loaded.view.isVisible() and loaded.fit_button.isEnabled() and loaded.legend.isVisible()
    assert not jobs  # switching loads nothing and launches no hunt


def test_the_search_filters_the_table(loaded):
    loaded.table_button.click()
    loaded.search.setText("C.both")
    loaded._search()
    assert listed(loaded) == {"C.both"}
    loaded.search.setText("nothing like this")
    loaded._search()
    assert listed(loaded) == set()
    loaded.search.clear()
    loaded._search()
    assert len(listed(loaded)) == 43


def test_picking_a_row_shows_the_same_details_as_the_map(devices):
    devices.table_button.click()
    row_of = [shown.node for shown in devices.table.shown_rows()].index(("device", ROUTER))
    devices.table.selectRow(row_of)
    assert ROUTER in devices.details.toPlainText() and devices.known_button.isVisible()


def test_a_name_and_a_refresh_reach_the_table(devices, jobs, monkeypatch):
    monkeypatch.setattr(nmd.QInputDialog, "getText", lambda *args: ("Router", True))
    devices._clicked("device", ROUTER)
    devices.known_button.click()
    assert "Router" in {shown.values[0] for shown in devices.table.shown_rows()}
    devices.refresh()
    jobs.finish("map", network())
    assert ROUTER not in listed(devices)


@pytest.mark.parametrize("table, typed, chosen, written", [
    (True, "out", "CSV (*.csv)", "out.csv"), (True, "out.csv", "CSV (*.csv)", "out.csv"),
    (False, "out", "PNG (*.png)", "out.png"), (False, "out.svg", "SVG (*.svg)", "out.svg")])
def test_export_saves_what_is_shown(loaded, tmp_path, monkeypatch, table, typed, chosen, written):
    monkeypatch.setattr(nmd.QFileDialog, "getSaveFileName", lambda *args: (str(tmp_path / typed), chosen))
    (loaded.table_button if table else loaded.map_button).click()
    loaded.search.setText("C.small")
    loaded._search()
    loaded.export_button.click()
    assert [path.name for path in tmp_path.iterdir()] == [written]
    assert loaded.status.text() == f"Exported to {tmp_path / written}"
    if table:
        lines = (tmp_path / written).read_text(encoding="utf-8-sig").splitlines()
        assert len(lines) == 2 and lines[1].startswith("C.small,client,windows,yes,10.1.0.1,")


def test_a_csv_that_cannot_be_written_is_reported(loaded, tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(nmd.QFileDialog, "getSaveFileName",
                        lambda *args: (str(tmp_path / "missing" / "out.csv"), "CSV (*.csv)"))
    monkeypatch.setattr(nmd.QMessageBox, "warning", lambda *args: shown.append(args[1]))
    loaded.table_button.click()
    loaded.export_button.click()
    assert shown == ["Not exported"]


# ---- moving icons ------------------------------------------------------------

def screen(dlg, key):
    layout = dlg.layout_
    spot = {**layout.hubs, **layout.hosts, **layout.devices, "": layout.unknown_title}[key]
    return dlg.view.mapFromScene(spot.x, spot.y) + (QPoint(20, 8) if key == "" else QPoint())  # the title's text


def drag(qtbot, dlg, start, by, release=True):
    viewport = dlg.view.viewport()
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    for part in (3, 2, 1):
        qtbot.mouseMove(viewport, start + by / part)
    if release:
        qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=start + by)


def near(first, second):
    return (first - second).manhattanLength() <= 3


def lines(dlg):
    return sorted((round(line.x1()), round(line.y1()), round(line.x2()), round(line.y2())) for line in
                  (item.line() for item in dlg.view.scene().items() if item.data(scene.ENDS)))


def test_a_dragged_host_stays_there_also_after_a_refresh_and_a_restart(loaded, jobs, qtbot, tmp_path):
    start, by, hub = screen(loaded, "C.small"), QPoint(60, 45), screen(loaded, "10.1.0.0/24")
    drag(qtbot, loaded, start, by)
    assert near(screen(loaded, "C.small"), start + by) and near(screen(loaded, "10.1.0.0/24"), hub)
    assert loaded.details.toPlainText() == "" and loaded.reset_button.isEnabled()
    loaded.refresh()
    jobs.finish("map", network())
    assert near(screen(loaded, "C.small"), start + by)

    again = nmd.NetworkMapDialog(Lookups, loaded._known_path, loaded._layout_path)
    qtbot.addWidget(again)
    again.refresh()
    jobs.finish("map", network())
    assert again.layout_ == loaded.layout_


def test_a_dragged_subnet_takes_its_hosts_and_is_not_closed(loaded, qtbot):
    keys, by = ("10.1.0.0/24", "C.small"), QPoint(-50, 40)
    before = [screen(loaded, key) for key in keys]
    drag(qtbot, loaded, before[0], by)
    assert all(near(screen(loaded, key), old + by) for key, old in zip(keys, before))
    assert "10.1.0.0/24" in loaded.expanded


def test_the_unknown_block_is_dragged_by_its_title_and_a_click_there_does_nothing(loaded, qtbot):
    before, by = screen(loaded, "C.unknown"), QPoint(70, -30)
    drag(qtbot, loaded, screen(loaded, ""), by)
    assert near(screen(loaded, "C.unknown"), before + by)
    expanded = set(loaded.expanded)
    qtbot.mouseClick(loaded.view.viewport(), Qt.MouseButton.LeftButton, pos=screen(loaded, ""))
    assert loaded.expanded == expanded


@pytest.mark.parametrize("key", ["C.both", "10.0.0.0/16", "10.1.0.0/24"])
def test_the_links_follow_during_the_drag_as_drawn_after_it(loaded, qtbot, key):
    before = lines(loaded)
    start, by = screen(loaded, key), QPoint(60, 60)
    drag(qtbot, loaded, start, by, release=False)
    during = lines(loaded)
    qtbot.mouseRelease(loaded.view.viewport(), Qt.MouseButton.LeftButton, pos=start + by)
    after = lines(loaded)
    assert during != before and len(during) == len(after)
    assert all(abs(a - b) <= 1 for old, new in zip(during, after) for a, b in zip(old, new))


def test_a_map_that_arrives_during_a_drag_waits_for_its_end(loaded, jobs, qtbot):
    start, by = screen(loaded, "C.small"), QPoint(60, 45)
    loaded.refresh()
    drag(qtbot, loaded, start, by, release=False)
    old = loaded.network
    jobs.finish("map", with_devices())  # without C.small
    assert loaded.network is old
    qtbot.mouseRelease(loaded.view.viewport(), Qt.MouseButton.LeftButton, pos=start + by)
    assert set(loaded.network.devices) == {ROUTER, OTHER} and loaded.refresh_button.isEnabled()
    assert "C.small" in load_layout(loaded._layout_path).nodes


def test_dragging_the_background_pans_even_if_the_whole_map_fits(loaded, qtbot):
    loaded.view.fit()
    before, corner = screen(loaded, "C.small"), QPoint(6, 6)
    assert loaded.view.itemAt(corner) is None
    drag(qtbot, loaded, corner, QPoint(80, 50))
    assert near(screen(loaded, "C.small"), before + QPoint(80, 50))
    assert load_layout(loaded._layout_path) == SavedLayout()  # nothing was moved on the map


def test_opening_a_subnet_keeps_it_under_the_mouse(loaded, qtbot):
    before = screen(loaded, "10.0.0.0/16")
    qtbot.mouseClick(loaded.view.viewport(), Qt.MouseButton.LeftButton, pos=before)
    assert "C.10.0.0.7" in loaded.layout_.hosts and near(screen(loaded, "10.0.0.0/16"), before)


def test_reset_layout_asks_and_brings_the_automatic_layout_back(loaded, qtbot, monkeypatch):
    automatic, answers = loaded.layout_, [nmd.QMessageBox.StandardButton.No, nmd.QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(nmd.QMessageBox, "question", lambda *args: answers.pop(0))
    assert not loaded.reset_button.isEnabled()
    drag(qtbot, loaded, screen(loaded, "C.small"), QPoint(60, 45))
    loaded.reset_button.click()
    assert loaded.layout_ != automatic
    loaded.reset_button.click()
    assert loaded.layout_ == automatic and load_layout(loaded._layout_path) == SavedLayout()
    assert not loaded.reset_button.isEnabled()


def test_a_damaged_layout_file_is_reported_and_kept(loaded, jobs, qtbot, monkeypatch):
    shown, automatic = [], loaded.layout_
    monkeypatch.setattr(nmd.QMessageBox, "warning", lambda *args: shown.append(args[-1]))
    with open(loaded._layout_path, "w") as f:
        f.write("{")
    loaded.refresh()
    jobs.finish("map", network())
    assert "Saved positions: cannot read" in loaded.status.text() and loaded.layout_ == automatic
    drag(qtbot, loaded, screen(loaded, "C.small"), QPoint(60, 45))
    assert "cannot read" in shown[0] and loaded.layout_ == automatic
    assert open(loaded._layout_path).read() == "{"


# ---- drawing -----------------------------------------------------------------

@pytest.fixture
def typed(monkeypatch):
    """What the user types into the next dialogs: None is Cancel."""
    answers = []

    def answer(*_args):
        text = answers.pop(0)
        return (text or "", text is not None)
    monkeypatch.setattr(nmd.QInputDialog, "getText", answer)
    monkeypatch.setattr(nmd.QInputDialog, "getMultiLineText", answer)
    return answers


def saved(dlg):
    return load_layout(dlg._layout_path)


def add(dlg, typed, kind, label):
    typed.append(label)
    dlg.draw_button.setChecked(True)
    dlg.item_buttons[kind].click()


def drawn_lines(dlg):
    return [item.data(scene.LINE) for item in dlg.view.scene().items() if item.data(scene.LINE)]


def menu(dlg, target):
    return dict(dlg._menu_actions(target))


def test_the_panel_opens_with_draw_and_only_on_the_map(loaded):
    assert not loaded.draw_panel.isVisible()
    loaded.draw_button.click()
    assert loaded.draw_panel.isVisible()
    loaded.table_button.click()
    assert not loaded.draw_panel.isVisible() and not loaded.draw_button.isEnabled()
    loaded.map_button.click()
    assert loaded.draw_panel.isVisible()


def test_an_item_is_added_in_view_and_dragged(loaded, typed, qtbot):
    add(loaded, typed, "router", None)
    add(loaded, typed, "note", "  ")
    assert saved(loaded).items == {}
    add(loaded, typed, "router", "Main router")
    add(loaded, typed, "switch", "")  # a name isn't needed
    items = saved(loaded).items
    assert [item[:2] for item in items.values()] == [("router", "Main router"), ("switch", "Switch")]
    spots = [loaded.view.mapFromScene(*item[2:]) for item in items.values()]
    assert all(loaded.view.viewport().rect().contains(spot) for spot in spots)
    assert (spots[0] - spots[1]).manhattanLength() > 20  # not on top of each other
    loaded.view.centerOn(*items["item:1"][2:])
    start = loaded.view.mapFromScene(*items["item:1"][2:])
    drag(qtbot, loaded, start, QPoint(50, 30))
    assert near(loaded.view.mapFromScene(*saved(loaded).items["item:1"][2:]), start + QPoint(50, 30))
    assert "Main router" not in {row.values[0] for row in loaded.table.shown_rows()}  # reported data only


def test_the_line_tool_connects_until_escape(loaded, typed, qtbot):
    add(loaded, typed, "switch", "S1")
    loaded.line_button.click()
    expanded = set(loaded.expanded)
    for kind, key in (("item", "item:1"), ("host", "C.small"), ("", ""), ("hub", "10.1.0.0/24"), ("item", "item:1"),
                      ("item", "item:1"), ("hub", "")):
        loaded.view.node_clicked.emit(kind, key)
    assert loaded.expanded == expanded  # a click on a subnet didn't close it
    assert set(saved(loaded).lines) == {("C.small", "item:1"), ("10.1.0.0/24", "item:1")}
    assert sorted(drawn_lines(loaded)) == sorted(saved(loaded).lines)
    qtbot.keyClick(loaded, Qt.Key.Key_Escape)
    assert loaded.isVisible() and not loaded.line_button.isChecked()
    loaded.view.node_clicked.emit("host", "C.small")
    assert "10.1.0.1" in loaded.details.toPlainText() and len(saved(loaded).lines) == 2


def test_a_line_to_a_closed_subnet_is_counted_as_hidden(loaded, typed, qtbot):
    add(loaded, typed, "switch", "S1")
    loaded._change(lambda drawing: connect(drawing, "item:1", "C.small"))
    assert "hidden" not in loaded.status.text()
    loaded._clicked("hub", "10.1.0.0/24")
    assert drawn_lines(loaded) == [] and loaded.status.text().endswith("1 drawn line hidden: an end isn't on the map.")
    loaded._clicked("hub", "10.1.0.0/24")
    assert len(drawn_lines(loaded)) == 1 and "hidden" not in loaded.status.text()


def test_drawn_lines_follow_a_drag(loaded, typed, qtbot):
    add(loaded, typed, "switch", "S1")
    loaded._change(lambda drawing: connect(drawing, "item:1", "C.small"))
    start, by = screen(loaded, "10.1.0.0/24"), QPoint(-40, 50)
    drag(qtbot, loaded, start, by, release=False)
    during = lines(loaded)
    qtbot.mouseRelease(loaded.view.viewport(), Qt.MouseButton.LeftButton, pos=start + by)
    assert all(abs(a - b) <= 1 for old, new in zip(during, lines(loaded)) for a, b in zip(old, new))


def test_the_menu_renames_and_removes(loaded, typed, monkeypatch):
    questions = [nmd.QMessageBox.StandardButton.No, nmd.QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(nmd.QMessageBox, "question", lambda *args: questions.pop(0))
    add(loaded, typed, "switch", "S1")
    typed.append("Core")
    menu(loaded, ("item", "item:1"))["Rename…"]()
    assert saved(loaded).items["item:1"][1] == "Core"
    loaded._change(lambda drawing: connect(drawing, "item:1", "C.small"))
    menu(loaded, ("item", "item:1"))["Remove"]()  # No: it has a line
    assert saved(loaded).items
    menu(loaded, ("line", ("C.small", "item:1")))["Remove line"]()
    assert saved(loaded).lines == ()
    menu(loaded, ("item", "item:1"))["Remove"]()  # nothing to ask
    assert saved(loaded).items == {} and len(questions) == 1
    assert menu(loaded, ("host", "C.small")) == {} and menu(loaded, None) == {}


def test_delete_removes_the_selected_item_only(loaded, typed, qtbot):
    add(loaded, typed, "note", "Rack 2")
    loaded.view.setFocus()
    loaded.view.node_clicked.emit("host", "C.small")
    qtbot.keyClick(loaded.view, Qt.Key.Key_Delete)
    assert saved(loaded).items
    loaded.view.node_clicked.emit("item", "item:1")
    assert loaded.details.toPlainText().startswith("Rack 2\nNote, drawn by hand")
    loaded._change(lambda drawing: connect(drawing, "item:1", "C.small"))
    assert loaded.details.toPlainText().endswith("Connected to:\n  C.small")
    loaded._change(lambda drawing: disconnect(drawing, ("C.small", "item:1")))
    qtbot.keyClick(loaded.view, Qt.Key.Key_Delete)
    assert saved(loaded).items == {}


def test_a_device_shown_as_a_router_stays_red(devices):
    def square():
        return next(item for item in devices.view.scene().items()
                    if item.data(scene.NODE) == ("device", ROUTER) and "no Velociraptor agent" in item.toolTip())
    assert set(menu(devices, ("device", ROUTER))) == {"Show as router", "Show as switch", "Show as firewall"}
    before = len(devices.view.scene().items())
    menu(devices, ("device", ROUTER))["Show as router"]()
    assert saved(devices).symbols == {ROUTER: "router"} and len(devices.view.scene().items()) == before + 1
    assert square().brush().color().name() == scene.UNKNOWN_DEVICE
    actions = menu(devices, ("device", ROUTER))
    assert "Show as router" not in actions
    actions["Show as device"]()
    assert saved(devices).symbols == {}


def test_right_clicks_find_nodes_and_thin_lines(loaded, typed, qtbot):
    add(loaded, typed, "switch", "S1")
    loaded._change(lambda drawing: connect(drawing, "item:1", "C.small"))
    found = []
    loaded.view.menu_wanted.connect(lambda target, _pos: found.append(target))
    loaded._show_menu = lambda *args: None
    line = next(item.line() for item in loaded.view.scene().items() if item.data(scene.LINE))
    for point in (loaded.view.mapFromScene(line.pointAt(0.5)) + QPoint(2, 2), screen(loaded, "C.small")):
        loaded.view.ask_menu(point)
    assert found == [("line", ("C.small", "item:1")), ("host", "C.small")]


def test_subnet_lines_can_be_hidden_and_stay_hidden(loaded, jobs, qtbot):
    assert lines(loaded)
    loaded.draw_button.click()
    loaded.subnet_lines.click()
    assert not lines(loaded)
    again = nmd.NetworkMapDialog(Lookups, loaded._known_path, loaded._layout_path)
    qtbot.addWidget(again)
    again.refresh()
    jobs.finish("map", network())
    assert not again.subnet_lines.isChecked() and not lines(again)


def test_the_search_finds_drawn_items(loaded, typed):
    add(loaded, typed, "router", "Main router")
    add(loaded, typed, "switch", "Rack 2")
    loaded.search.setText("main")
    loaded._search()
    assert loaded._lit() == (set(), {"item:1"})
    bright = {item.data(scene.NODE)[1] for item in loaded.view.scene().items()
              if item.data(scene.NODE) and item.opacity() == 1}
    assert "item:1" in bright and "item:2" not in bright


def test_the_export_contains_the_drawing_and_its_legend(loaded, typed, tmp_path):
    path = tmp_path / "map.svg"
    loaded.export_to(str(path))
    assert "drawn by hand" not in path.read_text(encoding="utf-8") and "by hand" not in loaded.legend.text()
    add(loaded, typed, "router", "Main router")
    loaded.export_to(str(path))
    text = path.read_text(encoding="utf-8")
    assert "Main router" in text and "drawn by hand" in text and "stroke-dasharray" in text
    assert "drawn by hand" in loaded.legend.text()


def test_reset_layout_keeps_the_drawing(loaded, typed, monkeypatch):
    monkeypatch.setattr(nmd.QMessageBox, "question", lambda *args: nmd.QMessageBox.StandardButton.Yes)
    add(loaded, typed, "router", "Main router")
    loaded.reset_button.click()
    assert saved(loaded).items and saved(loaded).hubs == {}


def test_a_damaged_file_takes_no_drawing(loaded, typed, monkeypatch):
    shown = []
    monkeypatch.setattr(nmd.QMessageBox, "warning", lambda *args: shown.append(args[-1]))
    with open(loaded._layout_path, "w") as f:
        f.write("{")
    add(loaded, typed, "router", "R")
    assert "cannot read" in shown[0] and open(loaded._layout_path).read() == "{"
    loaded.subnet_lines.click()
    assert loaded.subnet_lines.isChecked()  # not saved, so not shown as off
