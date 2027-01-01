# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Logging shared by every VElastic module. The core logs to the "velastic"
logger; per-batch/per-chunk progress goes to its child "velastic.progress"
(the GUI drops those and shows a progress bar instead). The console handler
prints exactly what export.py always printed: INFO lines to stdout as-is,
warnings and errors to stderr prefixed with "LOG: ". setup_file_logging()
also saves the log: every line to <log_dir>/velastic.log (rotated) and each
hunt's lines to <log_dir>/hunts/<hunt ID>.log."""
import contextlib
import contextvars
import logging
import logging.handlers
import os
import re
import sys

import product

LOGGER_NAME = "velastic"
PROGRESS_LOGGER_NAME = "velastic.progress"

log = logging.getLogger(LOGGER_NAME)
progress_log = logging.getLogger(PROGRESS_LOGGER_NAME)
_TRACEBACKS = logging.Formatter()
# A warning starting with this is shown in red, like an error: the hunt was
# exported, but its mapping didn't fully match. Recognised by its text because
# the GUI also colours saved logs, where only the text is left.
FIELD_MISMATCH = "FIELD MISMATCH"
_RED, _RESET = "\033[31m", "\033[0m"
# Set here, not in setup_console_logging(): any handler (the GUI's included)
# must see INFO records even if the console handler is never attached.
log.setLevel(logging.INFO)


class ConsoleHandler(logging.Handler):
    """Writes to whatever sys.stdout/sys.stderr are when a record is emitted,
    so redirections (and pytest's capsys) see the output. A record logged with
    extra={"console": False} is only saved to the files."""

    def emit(self, record: logging.LogRecord) -> None:
        if getattr(record, "console", True) is False:
            return
        try:
            if record.levelno >= logging.WARNING:
                stream, text = sys.stderr, f"LOG: {record.getMessage()}"
                if record.getMessage().startswith(FIELD_MISMATCH) and stream.isatty():
                    text = f"{_RED}{text}{_RESET}"
            else:
                stream, text = sys.stdout, record.getMessage()
            if record.exc_info:
                text += "\n" + _TRACEBACKS.formatException(record.exc_info)
            stream.write(text + "\n")
            stream.flush()
        except Exception:
            self.handleError(record)


def setup_console_logging() -> ConsoleHandler:
    """Attach the console handler once; calling it again is harmless."""
    log.propagate = False
    for handler in log.handlers:
        if isinstance(handler, ConsoleHandler):
            return handler
    handler = ConsoleHandler()
    log.addHandler(handler)
    return handler


# ---- saved logs ------------------------------------------------------------

HUNT_ID_RE = re.compile(r"\bH\.[A-Za-z0-9]+\b")  # same IDs velociraptor.validate_hunt_id accepts
GENERAL_LOG_NAME = product.current().files["log"]
HUNTS_SUBDIR = "hunts"
MAX_LOG_BYTES = 5 * 1024 * 1024
LOG_BACKUPS = 4  # 5 files in all

_current_hunt = contextvars.ContextVar("velastic_current_hunt", default=None)
_file_handlers = []
_file_dir = None


@contextlib.contextmanager
def hunt_context(hunt_id: str):
    """Every line logged inside belongs to this hunt, even one that doesn't
    name it (an Elasticsearch error in the middle of an export). Context
    variables are per thread, so this works in the GUI's worker thread too."""
    token = _current_hunt.set(hunt_id)
    try:
        yield
    finally:
        _current_hunt.reset(token)


def hunts_of(record: logging.LogRecord) -> list:
    """The hunts a record belongs to: the current hunt_context(), then every
    hunt ID its message names. Only well-formed IDs, so a file name built
    from one is always safe."""
    ids = []
    current = _current_hunt.get()
    if current and HUNT_ID_RE.fullmatch(current):
        ids.append(current)
    for hunt_id in HUNT_ID_RE.findall(record.getMessage()):
        if hunt_id not in ids:
            ids.append(hunt_id)
    return ids


def hunt_log_path(log_dir: str, hunt_id: str) -> str:
    return os.path.join(log_dir, HUNTS_SUBDIR, f"{hunt_id}.log")


def _file_formatter() -> logging.Formatter:
    return logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")


def _not_progress(record: logging.LogRecord) -> bool:
    return record.name != PROGRESS_LOGGER_NAME


class HuntFileHandler(logging.Handler):
    """Appends each record to the file of every hunt it belongs to. Opens
    and closes the file per record: no handles stay open, and the volume is
    low once per-batch progress is left out."""

    def __init__(self, log_dir: str):
        super().__init__()
        self.log_dir = log_dir
        self.setFormatter(_file_formatter())
        self.addFilter(_not_progress)

    def emit(self, record: logging.LogRecord) -> None:
        hunt_ids = hunts_of(record)
        if not hunt_ids:
            return
        try:
            line = self.format(record) + "\n"
            for hunt_id in hunt_ids:
                with open(hunt_log_path(self.log_dir, hunt_id), "a", encoding="utf-8") as f:
                    f.write(line)
        except Exception:
            self.handleError(record)


def setup_file_logging(log_dir: str) -> bool:
    """Save the log under log_dir. Calling it again with the same directory
    is harmless; another directory replaces the handlers. If the directory
    can't be used, log one warning and go on (False), still saving to the
    previous directory if there was one."""
    global _file_dir
    log_dir = os.path.abspath(log_dir)
    if _file_handlers and _file_dir == log_dir:
        return True
    try:
        os.makedirs(os.path.join(log_dir, HUNTS_SUBDIR), exist_ok=True)
        general = logging.handlers.RotatingFileHandler(
            os.path.join(log_dir, GENERAL_LOG_NAME), maxBytes=MAX_LOG_BYTES, backupCount=LOG_BACKUPS,
            encoding="utf-8")
    except OSError as exc:
        log.warning(f"not saving the log to {log_dir}: {exc}")
        return False
    general.setFormatter(_file_formatter())
    general.addFilter(_not_progress)
    remove_file_logging()
    _file_handlers.extend([general, HuntFileHandler(log_dir)])
    for handler in _file_handlers:
        log.addHandler(handler)
    _file_dir = log_dir
    return True


def remove_file_logging() -> None:
    global _file_dir
    for handler in _file_handlers:
        log.removeHandler(handler)
        handler.close()
    _file_handlers.clear()
    _file_dir = None
