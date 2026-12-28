# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
from gui.watch import WatchController, format_countdown


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def make(qtbot, interval=600):
    polls = []
    clock = Clock()
    controller = WatchController(lambda: polls.append(clock.now), interval, clock=clock)
    return controller, polls, clock


def test_start_polls_then_counts_down_from_the_end_of_the_poll(qtbot):
    c, polls, clock = make(qtbot)
    c.start()
    assert polls == [0.0] and c.state == "polling"
    clock.now = 100.0
    c.poll_finished()
    assert c.state == "waiting" and c.remaining == 600
    clock.now = 681.2
    assert c.remaining == 19
    clock.now = 700.0
    c._tick()
    assert polls == [0.0, 700.0] and c.state == "polling"


def test_start_twice_does_not_poll_twice(qtbot):
    c, polls, _ = make(qtbot)
    c.start()
    c.start()
    assert len(polls) == 1


def test_stop_while_waiting_goes_idle(qtbot):
    c, polls, _ = make(qtbot)
    c.start()
    c.poll_finished()
    c.stop()
    assert c.state == "idle"
    c._tick()
    assert len(polls) == 1


def test_stop_while_polling_waits_for_the_poll_to_end(qtbot):
    c, polls, _ = make(qtbot)
    c.start()
    c.stop()
    assert c.state == "stopping"
    c.poll_finished()
    assert c.state == "idle" and len(polls) == 1


def test_poll_now_skips_the_rest_of_the_countdown(qtbot):
    c, polls, clock = make(qtbot)
    c.start()
    c.poll_finished()
    clock.now = 5.0
    c.poll_now()
    assert polls == [0.0, 5.0] and c.state == "polling"


def test_shorter_interval_shortens_the_current_countdown(qtbot):
    c, _, _ = make(qtbot)
    c.start()
    c.poll_finished()
    c.set_interval(60)
    assert c.remaining == 60


def test_longer_interval_lengthens_the_current_countdown(qtbot):
    c, polls, clock = make(qtbot)
    c.start()
    clock.now = 100.0
    c.poll_finished()
    clock.now = 400.0
    c.set_interval(1200)  # counted from the end of the poll, like the old one
    assert c.state == "waiting" and c.remaining == 900 and polls == [0.0]


def test_interval_already_elapsed_polls_right_away(qtbot):
    c, polls, clock = make(qtbot)
    c.start()
    c.poll_finished()
    clock.now = 300.0
    c.set_interval(120)
    assert polls == [0.0, 300.0] and c.state == "polling"


def test_interval_change_while_polling_applies_to_the_next_countdown(qtbot):
    c, _, _ = make(qtbot)
    c.start()
    c.set_interval(30)
    c.poll_finished()
    assert c.remaining == 30


def test_changed_signal_reports_state_and_seconds(qtbot):
    c, _, _ = make(qtbot)
    seen = []
    c.changed.connect(lambda state, remaining: seen.append((state, remaining)))
    c.start()
    c.poll_finished()
    assert seen == [("polling", 0), ("waiting", 600)]


def test_format_countdown():
    assert format_countdown("waiting", 582) == "Next sync in 09:42"
    assert format_countdown("polling", 0) == "Syncing now…"
    assert format_countdown("stopping", 0) == "Stopping…"
    assert format_countdown("idle", 0) == "Watch off"


def test_real_timer_triggers_the_next_poll(qtbot):
    polls = []
    c = WatchController(lambda: polls.append(1), 60)
    c.interval = 1  # below MIN_INTERVAL, to keep the test short
    c.start()
    c.poll_finished()
    qtbot.waitUntil(lambda: len(polls) == 2, timeout=3000)


def test_second_stop_while_stopping_keeps_waiting_for_the_poll(qtbot):
    c, polls, _ = make(qtbot)
    c.start()
    c.stop()
    c.stop()
    assert c.state == "stopping"
    c.start()  # ignored until the running poll has ended
    assert len(polls) == 1


def test_interval_has_a_floor(qtbot):
    c, _, _ = make(qtbot, interval=0)
    c.start()
    c.poll_finished()
    assert c.remaining == 10


class FakeScheduler:
    def __init__(self):
        self.runs, self.calls = [], []
        self.book = type("Book", (), {"remind": lambda _self: self.calls.append("remind")})()

    def start(self):
        self.calls.append("start")

    def due(self):
        runs, self.runs = self.runs, []
        return runs


def test_scheduled_runs_wait_for_the_server_check(qtbot, capsys):
    import datetime
    from types import SimpleNamespace
    from gui.watch import ScheduleController
    scheduler, launched = FakeScheduler(), []
    run = (SimpleNamespace(name="ps"), datetime.datetime(2026, 12, 28, 18, 0))
    c = ScheduleController(scheduler, lambda *args: launched.append(args))
    c.arm()  # a check that belongs to no watch
    scheduler.runs = [run]
    c._tick()
    assert launched == [] and scheduler.calls == []  # off until Start watch
    c.start()
    c._tick()
    assert launched == [] and "18:00 run is skipped" in capsys.readouterr().err
    c.arm()
    scheduler.runs = [run]
    c._tick()
    assert launched == [run]
    c.stop()
    scheduler.runs = [run]
    c._tick()
    assert launched == [run]


def test_due_runs_wait_while_a_job_is_running(qtbot):
    from gui.watch import ScheduleController
    scheduler, launched, busy = FakeScheduler(), [], [True]
    c = ScheduleController(scheduler, lambda *args: launched.append(args), lambda: busy[0])
    c.start()
    c.arm()
    scheduler.runs = [("ps", "18:00")]
    c._tick()
    assert launched == [] and scheduler.runs  # still the scheduler's, which merges overdue runs into one
    busy[0] = False
    c._tick()
    assert launched == [("ps", "18:00")]
    c.stop()
