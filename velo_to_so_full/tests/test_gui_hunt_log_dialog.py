# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
from gui.hunt_log_dialog import EMPTY_TEXT, HuntLogDialog, file_line_kinds

LINES = [
    "2026-12-17 14:03:22 INFO    exported 3 new rows, 0 already present for H.A/X",
    "2026-12-17 14:03:23 ERROR   failed to export H.A, will retry next poll: boom",
    "Traceback (most recent call last):",
    "ValueError: boom",
    "2026-12-17 14:03:24 WARNING careful",
]


def test_file_line_kinds_colours_continuation_lines_like_their_record():
    assert [kind for _line, kind in file_line_kinds(LINES)] == ["success", "error", "error", "error", "warning"]


def make(qtbot, tmp_path, hunt_id="H.A"):
    dialog = HuntLogDialog(hunt_id, "export_x", str(tmp_path))
    qtbot.addWidget(dialog)
    return dialog


def test_shows_the_saved_log_and_refresh_reads_new_lines(qtbot, tmp_path):
    (tmp_path / "hunts").mkdir()
    path = tmp_path / "hunts" / "H.A.log"
    path.write_text("\n".join(LINES[:2]) + "\n", encoding="utf-8")
    dialog = make(qtbot, tmp_path)
    assert dialog.windowTitle() == "Log of H.A — export_x"
    assert dialog.plain_text() == "\n".join(LINES[:2])
    with path.open("a", encoding="utf-8") as f:
        f.write(LINES[4] + "\n")
    dialog.refresh_button.click()
    assert dialog.plain_text().endswith("careful")


def test_no_saved_log_yet(qtbot, tmp_path):
    dialog = make(qtbot, tmp_path, "H.NONE")
    assert dialog.plain_text() == EMPTY_TEXT


def test_save_writes_the_shown_text(qtbot, tmp_path):
    (tmp_path / "hunts").mkdir()
    (tmp_path / "hunts" / "H.A.log").write_text(LINES[0] + "\n", encoding="utf-8")
    dialog = make(qtbot, tmp_path)
    out = tmp_path / "copy.log"
    dialog.save_to(str(out))
    assert out.read_text(encoding="utf-8") == LINES[0] + "\n"


def test_record_re_matches_what_the_real_formatter_writes():
    import logging
    from velastic_log import _file_formatter
    formatter = _file_formatter()
    records = [(logging.WARNING, "careful"), (logging.INFO, "exported 3 new rows"), (logging.ERROR, "boom")]
    lines = [formatter.format(logging.makeLogRecord({"levelno": lvl, "levelname": logging.getLevelName(lvl),
                                                     "msg": msg})) for lvl, msg in records]
    assert [kind for _line, kind in file_line_kinds(lines)] == ["warning", "success", "error"]


def test_save_disabled_without_a_log_and_enabled_with_one(qtbot, tmp_path):
    assert not make(qtbot, tmp_path).save_button.isEnabled()
    (tmp_path / "hunts").mkdir()
    (tmp_path / "hunts" / "H.A.log").write_text(LINES[0] + "\n", encoding="utf-8")
    assert make(qtbot, tmp_path).save_button.isEnabled()


def test_unreadable_log_shows_the_error(qtbot, tmp_path):
    (tmp_path / "hunts" / "H.A.log").mkdir(parents=True)
    dialog = make(qtbot, tmp_path)
    assert dialog.plain_text().startswith("Cannot read")
    assert not dialog.save_button.isEnabled()


def test_a_save_that_fails_tells_the_user(qtbot, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QFileDialog, QMessageBox
    (tmp_path / "hunts").mkdir()
    (tmp_path / "hunts" / "H.A.log").write_text(LINES[0] + "\n", encoding="utf-8")
    dialog = make(qtbot, tmp_path)
    shown = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        staticmethod(lambda *a, **k: (str(tmp_path / "no_such_dir" / "out.log"), "")))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a: shown.append(a[1:])))
    dialog.save_button.click()
    assert len(shown) == 1 and shown[0][0] == "Hunt log not saved" and "no_such_dir" in shown[0][1]
