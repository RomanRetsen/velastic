# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Run a short blocking call (a Velociraptor lookup, a connection test) on
Qt's thread pool and deliver its result or error text back on the UI
thread, so a dialog never freezes while it waits."""
from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal

from velastic_log import log

# Keeps each task (and its signal object) alive until it has reported.
_running = set()


class _Signals(QObject):
    done = pyqtSignal(object)
    failed = pyqtSignal(str)


class _Task(QRunnable):
    def __init__(self, fn, args):
        super().__init__()
        self.setAutoDelete(False)
        self.fn, self.args = fn, args
        self.signals = _Signals()  # created on the UI thread, so its signals are delivered there

    def run(self):
        try:
            value = self.fn(*self.args)
        except BaseException as exc:  # nothing may escape QRunnable.run: PyQt would abort
            self.signals.failed.emit(str(exc) or type(exc).__name__)
        else:
            self.signals.done.emit(value)


def _guarded(callback):
    """The callback, but an exception in it is logged instead of aborting
    the app; one about a dialog closed meanwhile is ignored."""
    def call(value):
        try:
            callback(value)
        except RuntimeError as exc:
            if "has been deleted" not in str(exc):
                log.error(f"background task callback failed: {exc}")
        except Exception as exc:
            log.error(f"background task callback failed: {type(exc).__name__}: {exc}")
    return call


def run_in_background(fn, *args, on_done, on_error):
    """Call fn(*args) on the thread pool; then on_done(result) or
    on_error(message) runs on the UI thread. The callbacks may refer to a
    dialog that has been closed by then: that is handled."""
    task = _Task(fn, args)
    _running.add(task)
    task.signals.done.connect(_guarded(on_done))
    task.signals.failed.connect(_guarded(on_error))
    task.signals.done.connect(lambda _value: _running.discard(task))
    task.signals.failed.connect(lambda _message: _running.discard(task))
    QThreadPool.globalInstance().start(task)
    return task
