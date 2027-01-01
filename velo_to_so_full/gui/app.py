# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Start of velastic_gui.py and vopen_gui.py, which only say which tool this is
(product.py) before importing it. Takes the same options as the CLI, and the
same settings file; all of them can be changed in Settings."""
import argparse
import os
import sys

from PyQt6.QtWidgets import QApplication, QMessageBox

import config
from instance_lock import InstanceLocked, acquire
from velastic_log import log, remove_file_logging, setup_console_logging, setup_file_logging


DESCRIPTION = (f"{config.TOOL.name} GUI: watch, export and launch Velociraptor hunts into {config.TOOL.server}, and "
               f"edit artifact mappings. Takes the same options as {config.TOOL.key}_cli.py (and the same "
               f"{config.TOOL.files['settings']}); all of them can be changed in Settings. Nothing runs until you "
               f"press a button. Only one {config.TOOL.name} process, CLI or GUI, may run at a time.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    config.add_options(parser)
    return parser


def show_error(text: str) -> None:
    QMessageBox.critical(None, config.TOOL.name, text)


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    setup_console_logging()  # also echo the log to the terminal it was started from
    # Log unexpected errors instead of letting PyQt abort the process.
    old_hook = sys.excepthook
    sys.excepthook = lambda kind, value, tb: log.error(
        f"unexpected error: {kind.__name__}: {value}", exc_info=(kind, value, tb))
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(config.TOOL.name)
    app.setStyle("Fusion")
    try:
        lock = acquire(args.lock_file, "gui")
    except InstanceLocked as exc:
        sys.excepthook = old_hook
        show_error(str(exc))
        return 2
    stuck = False
    try:
        settings_error = None
        try:
            values = config.load_settings(args)
        except config.SettingsError as exc:
            values = config.merge_settings(args, {})
            settings_error = str(exc)
        setup_file_logging(values["log_dir"])
        from gui.main_window import MainWindow  # after QApplication exists
        window = MainWindow(values, args.settings_file)
        window.show()
        if settings_error:
            QMessageBox.warning(window, config.TOOL.name, f"The settings file was ignored:\n{settings_error}")
        code = app.exec()
        stuck = window.worker_stuck
    finally:
        sys.excepthook = old_hook
        remove_file_logging()
        lock.release()
    if stuck:
        # A worker thread still blocked in a network call would crash or hang
        # interpreter shutdown.
        os._exit(code)
    return code
