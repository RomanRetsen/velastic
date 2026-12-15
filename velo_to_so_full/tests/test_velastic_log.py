# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
from velastic_log import ConsoleHandler, log, progress_log, setup_console_logging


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
