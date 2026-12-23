# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import logging
import threading

from gui.log_view import LogView, QtLogHandler, line_kind
from velastic_log import log, progress_log


def make_view(qtbot):
    view = LogView()
    qtbot.addWidget(view)
    return view


def attach(view):
    handler = QtLogHandler()
    handler.bridge.record.connect(view.append)
    log.addHandler(handler)
    return handler


def test_line_kind():
    assert line_kind(logging.ERROR, "x") == "error"
    assert line_kind(logging.WARNING, "x") == "warning"
    assert line_kind(logging.WARNING, "FIELD MISMATCH: H.1/A1: ...") == "error"
    assert line_kind(logging.INFO, "exported 3 new rows") == "success"
    assert line_kind(logging.INFO, "verified 3 documents") == "success"
    assert line_kind(logging.INFO, "poll: 2 hunts") == "info"


def test_handler_shows_records_but_not_progress(qtbot):
    view = make_view(qtbot)
    handler = attach(view)
    try:
        log.info("exported 1 new rows")
        progress_log.info("H.1/A: fetched batch 1")
        log.warning("skipping H.2")
    finally:
        log.removeHandler(handler)
    qtbot.waitUntil(lambda: "skipping H.2" in view.plain_text())
    text = view.plain_text()
    assert "INFO    exported 1 new rows" in text
    assert "WARNING skipping H.2" in text
    assert "fetched batch" not in text


def test_handler_works_from_another_thread(qtbot):
    view = make_view(qtbot)
    handler = attach(view)
    try:
        thread = threading.Thread(target=lambda: log.info("from the worker"))
        thread.start()
        thread.join()
        qtbot.waitUntil(lambda: "from the worker" in view.plain_text())
    finally:
        log.removeHandler(handler)


def test_filter_hides_non_matching_lines_and_restores_them(qtbot):
    view = make_view(qtbot)
    view.append(0.0, logging.INFO, "H.AAA exported")
    view.append(0.0, logging.INFO, "H.BBB exported")
    view.set_filter("h.bbb")
    assert "H.AAA" not in view.plain_text() and "H.BBB" in view.plain_text()
    assert view.filter_edit.text() == "h.bbb"
    view.set_filter("")
    assert "H.AAA" in view.plain_text()


def test_save_writes_every_line_even_when_filtered(qtbot, tmp_path):
    view = make_view(qtbot)
    view.append(0.0, logging.INFO, "one")
    view.set_filter("zzz")
    path = tmp_path / "log.txt"
    view.save_to(str(path))
    assert "one" in path.read_text()



def test_typing_in_the_filter_applies_after_a_pause(qtbot):
    view = make_view(qtbot)
    view.append(0.0, logging.INFO, "H.AAA exported")
    view.append(0.0, logging.INFO, "H.BBB exported")
    view.filter_edit.setText("bbb")
    assert "H.AAA" in view.plain_text()  # not re-rendered on each keystroke
    qtbot.waitUntil(lambda: "H.AAA" not in view.plain_text(), timeout=2000)


def test_tracebacks_reach_the_log_view(qtbot):
    view = make_view(qtbot)
    handler = attach(view)
    try:
        try:
            raise ValueError("boom")
        except ValueError:
            log.exception("failed")
    finally:
        log.removeHandler(handler)
    qtbot.waitUntil(lambda: "ValueError: boom" in view.plain_text())
