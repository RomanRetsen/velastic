# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import gui.lookups as lookups_module
from gui.lookups import VeloLookups
from gui.style import dot_pixmap
from gui.tasks import run_in_background


def test_run_in_background_delivers_the_result(qtbot):
    results = []
    run_in_background(lambda a, b: a + b, 2, 3, on_done=results.append, on_error=results.append)
    qtbot.waitUntil(lambda: results == [5], timeout=3000)


def test_run_in_background_delivers_the_error_text(qtbot):
    errors = []

    def boom():
        raise RuntimeError("no route to host")

    run_in_background(boom, on_done=errors.append, on_error=errors.append)
    qtbot.waitUntil(lambda: errors == ["no route to host"], timeout=3000)


def test_finished_hunts_newest_first_and_finished_only(monkeypatch):
    monkeypatch.setattr(lookups_module.velo, "load_api_config", lambda path: {})
    monkeypatch.setattr(lookups_module.velo, "get_all_hunts", lambda cfg: [
        {"hunt_id": "H.OLD", "state": "STOPPED", "hunt_description": "a", "artifacts": ["X"], "create_time": 1},
        {"hunt_id": "H.RUN", "state": "RUNNING", "hunt_description": "b", "artifacts": ["X"], "create_time": 3},
        {"hunt_id": "H.NEW", "state": "STOPPED", "hunt_description": "c", "artifacts": ["Y"], "create_time": 2},
    ])
    assert VeloLookups("cfg.yaml").finished_hunts() == [("H.NEW", "c", ["Y"]), ("H.OLD", "a", ["X"])]


def test_dot_pixmap_is_hidpi(qtbot):
    pixmap = dot_pixmap("#3fa96b", 12)
    assert pixmap.devicePixelRatio() == 2 and pixmap.width() == 24



def test_results_arrive_on_the_ui_thread_and_callback_errors_are_contained(qtbot, capsys):
    import threading
    seen = []

    def callback(value):
        seen.append(threading.get_ident())
        raise ValueError("bad callback")

    run_in_background(lambda: 1, on_done=callback, on_error=seen.append)
    qtbot.waitUntil(lambda: bool(seen), timeout=3000)
    assert seen == [threading.main_thread().ident]
    qtbot.waitUntil(lambda: "bad callback" in capsys.readouterr().err, timeout=3000)
