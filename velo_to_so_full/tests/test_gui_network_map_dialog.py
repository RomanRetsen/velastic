# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QImage

import network_map as nm
from gui import network_map_dialog as nmd
from tests.test_network_map import make, many, row


@pytest.fixture
def jobs(monkeypatch):
    calls = []
    monkeypatch.setattr(nmd, "run_in_background", lambda fn, *, on_done, on_error: calls.append((on_done, on_error)))
    return calls


@pytest.fixture
def dialog(qtbot, jobs):
    dlg = nmd.NetworkMapDialog(lambda: None)
    qtbot.addWidget(dlg)
    dlg.show()
    dlg.refresh()
    return dlg


def network():
    """A big subnet (starts collapsed), a small one, one host in both, one unknown."""
    return make({**many(40), "C.small": [row("10.1.0.1")],
                 "C.both": [row("10.0.0.254", "ffff0000"), row("10.1.0.254")], "C.unknown": None})


def click(qtbot, dlg, kind, key):
    spots = dlg.layout_.hubs if kind == "hub" else dlg.layout_.hosts
    dlg.view.centerOn(spots[key].x, spots[key].y)
    qtbot.mouseClick(dlg.view.viewport(), Qt.MouseButton.LeftButton,
                     pos=dlg.view.mapFromScene(spots[key].x, spots[key].y))


def test_loading_shows_the_map_and_its_summary(dialog, jobs):
    assert dialog.status.text() == "Loading from Velociraptor…" and not dialog.refresh_button.isEnabled()
    dialog.refresh()
    assert len(jobs) == 1  # one load at a time
    jobs[0][0](network())
    assert dialog.status.text().startswith("43 clients, 2 subnets, 1 with unknown subnet.")
    assert set(dialog.layout_.hosts) == {"C.small", "C.both", "C.unknown"}
    assert dialog.refresh_button.isEnabled() and dialog.export_button.isEnabled()


def test_an_error_keeps_the_last_map(dialog, jobs):
    jobs[0][0](network())
    dialog.refresh()
    jobs[1][1]("server down")
    assert dialog.status.text() == "Could not load the map: server down"
    assert dialog.network is not None and dialog.view.scene().items()
    assert dialog.refresh_button.isEnabled()


def test_no_clients(dialog, jobs):
    jobs[0][0](nm.build_map([], {}))
    assert dialog.status.text() == "The server lists no clients."
    assert not dialog.export_button.isEnabled()


def test_clicking_a_hub_opens_and_closes_it_and_refresh_keeps_that(dialog, jobs, qtbot):
    jobs[0][0](network())
    click(qtbot, dialog, "hub", "10.0.0.0/16")
    assert len(dialog.layout_.hosts) == 43
    click(qtbot, dialog, "hub", "10.1.0.0/24")
    assert "C.small" not in dialog.layout_.hosts
    dialog.refresh()
    jobs[1][0](network())
    assert dialog.expanded == {"10.0.0.0/16"}


def test_clicking_a_host_shows_its_details_but_dragging_does_not(dialog, jobs, qtbot):
    jobs[0][0](network())
    viewport, spot = dialog.view.viewport(), dialog.layout_.hosts["C.small"]
    dialog.view.centerOn(spot.x, spot.y)
    pos = dialog.view.mapFromScene(spot.x, spot.y)
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=pos)
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=pos + QPoint(30, 0))
    assert dialog.details.toPlainText() == ""
    click(qtbot, dialog, "host", "C.small")
    assert "10.1.0.1" in dialog.details.toPlainText()


def test_search_dims_the_rest_and_opens_collapsed_subnets(dialog, jobs):
    jobs[0][0](network())

    def bright():
        return {item.data(nmd.NODE)[1] for item in dialog.view.scene().items()
                if item.data(nmd.NODE) and item.opacity() == 1}
    dialog.search.setText("C.10.0.0.7")
    dialog._search()
    assert bright() == {"10.0.0.0/16", "C.10.0.0.7"}
    dialog.search.setText("nothing like this")
    dialog._search()
    assert bright() == set()
    dialog.search.clear()
    dialog._search()
    assert "C.10.0.0.7" not in dialog.layout_.hosts and "C.small" in bright()  # collapsed again


@pytest.mark.parametrize("name", ["map.svg", "map.png"])
def test_export_writes_the_picture(dialog, jobs, tmp_path, name):
    jobs[0][0](network())
    path = tmp_path / name
    dialog.export_to(str(path))
    if name.endswith("svg"):
        text = path.read_text(encoding="utf-8")
        assert "10.1.0.0/24" in text and "Windows" in text
    else:
        image = QImage(str(path))
        assert image.width() > 500 and image.pixelColor(2, 2).name() == "#ffffff"


@pytest.mark.parametrize("name", ["map.svg", "map.png"])
def test_export_to_a_bad_path_is_an_error(dialog, jobs, tmp_path, name):
    jobs[0][0](network())
    with pytest.raises(OSError, match="cannot write"):
        dialog.export_to(str(tmp_path / "missing" / name))


def test_collect_asks_the_main_window(dialog, qtbot):
    with qtbot.waitSignal(dialog.collect_requested):
        dialog.collect_button.click()
