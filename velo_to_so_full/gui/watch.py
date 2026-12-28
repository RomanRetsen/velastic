# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Watch mode's schedule, on the UI thread: ask for a poll; once that poll
has finished, count down `interval` seconds and ask again. The interval is
counted from the end of the previous poll, as in the CLI's --watch. The
worker does the polling; this only decides when. ScheduleController does the
same for the hunts in schedules.yaml."""
import math
import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from velastic_log import log

IDLE, POLLING, WAITING, STOPPING = "idle", "polling", "waiting", "stopping"
MIN_INTERVAL = 10  # seconds; never hammer the server


def format_countdown(state: str, remaining: int) -> str:
    if state == POLLING:
        return "Syncing now…"
    if state == WAITING:
        minutes, seconds = divmod(max(remaining, 0), 60)
        return f"Next sync in {minutes:02d}:{seconds:02d}"
    if state == STOPPING:
        return "Stopping…"
    return "Watch off"


class WatchController(QObject):
    changed = pyqtSignal(str, int)  # state, seconds remaining (0 unless waiting)

    def __init__(self, request_poll, interval: int, parent=None, clock=time.monotonic):
        super().__init__(parent)
        self._request_poll = request_poll
        self.interval = max(interval, MIN_INTERVAL)
        self._clock = clock
        self.state = IDLE
        self._deadline = 0.0
        self._waited_for = 0  # the interval the current countdown was started with
        self._timer = QTimer(self)
        self._timer.setInterval(250)  # a few ticks per second keep the label on time
        self._timer.timeout.connect(self._tick)

    @property
    def watching(self) -> bool:
        return self.state in (POLLING, WAITING)

    @property
    def remaining(self) -> int:
        if self.state != WAITING:
            return 0
        return max(0, math.ceil(self._deadline - self._clock()))

    def start(self) -> None:
        if self.state == IDLE:
            self._poll()

    def poll_now(self) -> None:
        if self.state == WAITING:
            self._timer.stop()
            self._poll()

    def stop(self) -> None:
        if self.state in (IDLE, STOPPING):  # a second Stop must not forget the running poll
            return
        self._timer.stop()
        self._set(STOPPING if self.state == POLLING else IDLE)

    def poll_finished(self) -> None:
        """Call when a poll job ends, whether it succeeded, failed or was stopped."""
        if self.state == POLLING:
            self._deadline = self._clock() + self.interval
            self._waited_for = self.interval
            self._set(WAITING)
            self._timer.start()
        elif self.state == STOPPING:
            self._set(IDLE)

    def set_interval(self, seconds: int) -> None:
        """Takes effect at once: a running countdown is recounted from the end
        of the last poll (longer or shorter), and polls now if that is past."""
        self.interval = max(seconds, MIN_INTERVAL)
        if self.state == WAITING:
            self._deadline = self._deadline - self._waited_for + self.interval
            self._waited_for = self.interval
            self._tick()

    def _poll(self) -> None:
        self._set(POLLING)
        self._request_poll()

    def _tick(self) -> None:
        if self.state != WAITING:
            self._timer.stop()
            return
        if self.remaining <= 0:
            self._timer.stop()
            self._poll()
        else:
            self._emit()

    def _set(self, state: str) -> None:
        self.state = state
        self._emit()

    def _emit(self) -> None:
        self.changed.emit(self.state, self.remaining)


class ScheduleController(QObject):
    """Asks for scheduled launches while watch mode is on, once a check of
    both servers has passed: a hunt that can't be exported isn't launched."""
    changed = pyqtSignal()

    def __init__(self, scheduler, request_launch, busy=lambda: False, parent=None):
        super().__init__(parent)
        self.scheduler = scheduler
        self._request_launch = request_launch  # (schedule, scheduled time)
        self._busy = busy
        self.running = False
        self._armed = False
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)

    def start(self) -> None:
        self.running, self._armed = True, False
        self.scheduler.start()
        self._timer.start()
        self.changed.emit()

    def arm(self) -> None:
        self._armed = self.running

    def stop(self) -> None:
        self.running = self._armed = False
        self._timer.stop()
        self.changed.emit()

    def _tick(self) -> None:
        if not self.running:
            return
        self.scheduler.book.remind()
        if self._busy():  # ask when the job is done: runs overdue by then count as one
            return
        runs = self.scheduler.due()
        for schedule, scheduled in runs:
            if self._armed:
                self._request_launch(schedule, scheduled)
            else:
                log.warning(f"schedule {schedule.name}: the {scheduled:%H:%M} run is skipped, the servers have "
                            "not passed a check since watch mode was started")
        if runs:
            self.changed.emit()
