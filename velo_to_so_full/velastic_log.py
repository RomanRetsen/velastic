# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Logging shared by every VElastic module. The core logs to the "velastic"
logger; per-batch/per-chunk progress goes to its child "velastic.progress"
(the GUI drops those and shows a progress bar instead). The console handler
prints exactly what export.py always printed: INFO lines to stdout as-is,
warnings and errors to stderr prefixed with "LOG: "."""
import logging
import sys

LOGGER_NAME = "velastic"
PROGRESS_LOGGER_NAME = "velastic.progress"

log = logging.getLogger(LOGGER_NAME)
progress_log = logging.getLogger(PROGRESS_LOGGER_NAME)
_TRACEBACKS = logging.Formatter()
# Set here, not in setup_console_logging(): any handler (the GUI's included)
# must see INFO records even if the console handler is never attached.
log.setLevel(logging.INFO)


class ConsoleHandler(logging.Handler):
    """Writes to whatever sys.stdout/sys.stderr are when a record is emitted,
    so redirections (and pytest's capsys) see the output."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if record.levelno >= logging.WARNING:
                stream, text = sys.stderr, f"LOG: {record.getMessage()}"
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
