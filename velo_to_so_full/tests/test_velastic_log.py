# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import sys
import logging
import logging.handlers

from velastic_log import (ConsoleHandler, HuntFileHandler, LOG_BACKUPS, MAX_LOG_BYTES, hunt_context,
                          hunt_log_path, log, progress_log, remove_file_logging, setup_console_logging,
                          setup_file_logging)


def test_info_goes_to_stdout_unprefixed(capsys):
    setup_console_logging()
    log.info("exported 3 new rows")
    out, err = capsys.readouterr()
    assert (out, err) == ("exported 3 new rows\n", "")


def test_warnings_and_errors_go_to_stderr_with_log_prefix(capsys):
    setup_console_logging()
    log.warning("skipping x")
    log.error("failed y")
    assert capsys.readouterr().err == "LOG: skipping x\nLOG: failed y\n"


def test_progress_lines_go_to_stdout(capsys):
    setup_console_logging()
    progress_log.info("H.1/A: fetched batch 1")
    assert capsys.readouterr().out == "H.1/A: fetched batch 1\n"


def test_setup_is_idempotent():
    setup_console_logging()
    setup_console_logging()
    assert sum(isinstance(h, ConsoleHandler) for h in log.handlers) == 1


def test_info_level_does_not_depend_on_console_setup():
    import logging
    assert log.level == logging.INFO


def test_exception_tracebacks_are_printed(capsys):
    setup_console_logging()
    try:
        raise ValueError("boom")
    except ValueError:
        log.exception("failed")
    err = capsys.readouterr().err
    assert err.startswith("LOG: failed\n") and "ValueError: boom" in err


def read(path):
    return path.read_text(encoding="utf-8") if path.exists() else ""


def test_every_line_goes_to_the_general_log(tmp_path):
    assert setup_file_logging(str(tmp_path))
    log.info("ready")
    log.warning("careful")
    text = read(tmp_path / "velastic.log")
    assert " INFO    ready\n" in text and " WARNING careful\n" in text


def test_lines_naming_a_hunt_go_to_its_file(tmp_path):
    setup_file_logging(str(tmp_path))
    log.info("launched hunt H.ABC1")
    log.info("nothing about hunts")
    assert "launched hunt H.ABC1" in read(tmp_path / "hunts" / "H.ABC1.log")
    assert sorted(p.name for p in (tmp_path / "hunts").iterdir()) == ["H.ABC1.log"]


def test_a_line_naming_two_hunts_goes_to_both(tmp_path):
    setup_file_logging(str(tmp_path))
    log.info("H.AAA and H.BBB")
    assert "H.AAA and H.BBB" in read(tmp_path / "hunts" / "H.AAA.log")
    assert "H.BBB" in read(tmp_path / "hunts" / "H.BBB.log")


def test_lines_inside_a_hunt_context_go_to_its_file(tmp_path):
    setup_file_logging(str(tmp_path))
    with hunt_context("H.CTX"):
        log.error("Elasticsearch timed out")
        log.info("also about H.OTHER")
    log.info("after the context")
    text = read(tmp_path / "hunts" / "H.CTX.log")
    assert "Elasticsearch timed out" in text and "also about H.OTHER" in text
    assert "after the context" not in text
    assert "also about H.OTHER" in read(tmp_path / "hunts" / "H.OTHER.log")


def test_a_context_value_that_is_not_a_hunt_id_is_ignored(tmp_path):
    setup_file_logging(str(tmp_path))
    with hunt_context("../../etc/passwd"):
        log.info("odd")
    assert list((tmp_path / "hunts").iterdir()) == []


def test_progress_lines_are_not_saved(tmp_path):
    setup_file_logging(str(tmp_path))
    progress_log.info("H.ABC/A: fetched batch 1")
    assert read(tmp_path / "velastic.log") == ""
    assert not (tmp_path / "hunts" / "H.ABC.log").exists()


def test_tracebacks_are_saved(tmp_path):
    setup_file_logging(str(tmp_path))
    try:
        raise ValueError("boom")
    except ValueError:
        log.exception("failed H.TB")
    assert "ValueError: boom" in read(tmp_path / "hunts" / "H.TB.log")


def test_general_log_rotates(tmp_path):
    setup_file_logging(str(tmp_path))
    general = [h for h in log.handlers if isinstance(h, logging.handlers.RotatingFileHandler)]
    assert len(general) == 1
    assert (general[0].maxBytes, general[0].backupCount) == (MAX_LOG_BYTES, LOG_BACKUPS) == (5 * 1024 * 1024, 4)


def test_setup_again_is_harmless_and_another_dir_replaces_the_handlers(tmp_path):
    setup_file_logging(str(tmp_path / "a"))
    setup_file_logging(str(tmp_path / "a"))
    assert sum(isinstance(h, HuntFileHandler) for h in log.handlers) == 1
    setup_file_logging(str(tmp_path / "b"))
    log.info("H.NEW moved")
    assert sum(isinstance(h, HuntFileHandler) for h in log.handlers) == 1
    assert "H.NEW moved" in read(tmp_path / "b" / "hunts" / "H.NEW.log")
    assert not (tmp_path / "a" / "hunts" / "H.NEW.log").exists()


def test_unusable_log_dir_warns_and_keeps_running(tmp_path, capsys):
    blocker = tmp_path / "file"
    blocker.write_text("")
    assert setup_file_logging(str(blocker)) is False
    assert "not saving the log" in capsys.readouterr().err
    assert not any(isinstance(h, HuntFileHandler) for h in log.handlers)
    log.info("still fine")


def test_remove_file_logging_detaches_everything(tmp_path):
    setup_file_logging(str(tmp_path))
    remove_file_logging()
    assert not any(isinstance(h, (HuntFileHandler, logging.handlers.RotatingFileHandler)) for h in log.handlers)


def test_hunt_log_path():
    assert hunt_log_path("/x/logs", "H.ABC") == "/x/logs/hunts/H.ABC.log"


def test_console_skips_records_marked_console_false(tmp_path, capsys):
    setup_console_logging()
    setup_file_logging(str(tmp_path))
    log.info("H.QUIET saved only", extra={"console": False})
    out, err = capsys.readouterr()
    assert out == "" and err == ""
    assert "H.QUIET saved only" in read(tmp_path / "hunts" / "H.QUIET.log")


def test_a_failed_switch_keeps_saving_to_the_old_dir(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("")
    assert setup_file_logging(str(tmp_path / "a"))
    assert setup_file_logging(str(blocker)) is False
    log.info("H.KEEP still saved")
    assert "H.KEEP still saved" in read(tmp_path / "a" / "hunts" / "H.KEEP.log")


def test_a_field_mismatch_is_red_on_a_terminal_only(capsys, monkeypatch):
    setup_console_logging()
    log.warning("FIELD MISMATCH: x")
    assert capsys.readouterr().err == "LOG: FIELD MISMATCH: x\n"
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    log.warning("FIELD MISMATCH: x")
    log.warning("other")
    assert capsys.readouterr().err == "\033[31mLOG: FIELD MISMATCH: x\033[0m\nLOG: other\n"
