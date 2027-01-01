# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import datetime
import time

import pytest
import yaml

import schedule as sch
from hunt_entries import resolve
from schedule import ScheduleBook, Scheduler, next_run, parse_cron, parse_schedule

D = datetime.datetime
EVTX = "Windows.EventLogs.Evtx"


@pytest.fixture
def berlin(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


def entry(**changes):
    return {"name": "evtx", "cron": "0 6,18 * * *", "artifacts": [EVTX], **changes}


def write(path, *entries):
    path.write_text(yaml.safe_dump({"schedules": list(entries)}))


@pytest.mark.parametrize("cron, after, expected", [
    ("0 * * * *", D(2026, 12, 28, 10, 0), D(2026, 12, 28, 11, 0)),     # strictly later
    ("0 6,18 * * *", D(2026, 12, 28, 7, 0), D(2026, 12, 28, 18, 0)),
    ("0 6,18 * * *", D(2026, 12, 31, 18, 0), D(2027, 1, 1, 6, 0)),
    ("*/20 9-10 * * *", D(2026, 12, 28, 9, 41), D(2026, 12, 28, 10, 0)),
    ("0 2 * * 1-5", D(2026, 12, 25, 3, 0), D(2026, 12, 28, 2, 0)),     # Friday -> Monday
    ("0 3 * * 7", D(2026, 12, 28, 0, 0), D(2027, 1, 3, 3, 0)),         # 7 is Sunday too
    ("0 0 31 * *", D(2027, 1, 31, 0, 0), D(2027, 3, 31, 0, 0)),
    ("0 0 29 2 *", D(2026, 1, 1), D(2028, 2, 29)),
    ("0 0 29 2 *", D(2096, 3, 1), D(2104, 2, 29)),
    ("0 0 13 * 5", D(2026, 12, 12), D(2026, 12, 13)),                  # either day field
    ("0 0 */2 * 1", D(2026, 12, 28, 1, 0), D(2027, 1, 11)),            # a "*" day field: both must match
])
def test_next_run(cron, after, expected):
    assert next_run(parse_cron(cron), after) == expected


@pytest.mark.parametrize("cron", ["", "* * * *", "60 * * * *", "0 24 * * *", "0 0 0 * *", "5-1 * * * *",
                                  "*/0 * * * *", "0 0 * * MON", "@daily", "0 0 31 2 *"])
def test_bad_cron_is_rejected(cron):
    with pytest.raises(ValueError, match="cron"):
        parse_cron(cron)


def test_placeholders_are_utc_and_leave_other_braces_alone(berlin):
    at = D(2026, 12, 28, 18, 0)  # 17:00 UTC
    assert resolve("{now}", at) == "2026-12-28T17:00:00Z"
    assert resolve("{now-12h}", at) == "2026-12-28T05:00:00Z"
    assert resolve("{now+1w}", at) == "2027-01-04T17:00:00Z"
    assert resolve("{now\t }", at) == resolve("{now}", at)
    assert resolve("{now - 12 h}", at) == resolve("{now-12h}", at)
    assert resolve(r"^\d{4}$", at) == r"^\d{4}$"


@pytest.mark.parametrize("text", ["{now-12x}", "{now-h}", "{now 1h}", "{now-1h"])
def test_bad_placeholder_is_rejected(text):
    with pytest.raises(ValueError, match="placeholder"):
        resolve(text, D(2026, 1, 1))


def test_a_run_in_the_hour_the_clock_skips_is_due_after_the_jump(tmp_path):
    write(tmp_path / "s.yaml", entry(cron="30 2 * * *"))
    clock = Clock(D(2027, 3, 28, 1, 59))
    scheduler = Scheduler(ScheduleBook(str(tmp_path / "s.yaml")), clock)
    scheduler.start()
    clock.now = D(2027, 3, 28, 3, 0)
    assert [when for _s, when in scheduler.due()] == [D(2027, 3, 28, 2, 30)]


def test_a_run_in_the_repeated_hour_is_due_once(tmp_path):
    write(tmp_path / "s.yaml", entry(cron="30 2 * * *"))
    clock = Clock(D(2027, 10, 31, 2, 0))
    scheduler = Scheduler(ScheduleBook(str(tmp_path / "s.yaml")), clock)
    scheduler.start()
    clock.now = D(2027, 10, 31, 2, 30)
    assert len(scheduler.due()) == 1
    clock.now = D(2027, 10, 31, 2, 0)
    assert scheduler.due() == []
    clock.now = D(2027, 10, 31, 2, 30)
    assert scheduler.due() == []


def test_schedule_becomes_a_hunt_spec(berlin):
    schedule = parse_schedule(entry(parameters={EVTX: {"StartDate": "{now-12h}", "VSSAnalysisAge": 7}},
                                    os="windows", expires="2h"))
    spec = sch.spec_for(schedule, D(2026, 12, 28, 18, 0), "export_")
    assert spec.description == "export_scheduled_evtx_2026-12-28_1800"
    assert spec.parameters == {EVTX: {"StartDate": "2026-12-28T05:00:00Z", "VSSAnalysisAge": "7"}}
    assert (spec.os, spec.expires_seconds) == ("windows", 7200)


@pytest.mark.parametrize("changes, message", [
    ({"crom": "x"}, "unknown key crom"),
    ({"name": "a b"}, "name must"),
    ({"name": ""}, "give the schedule a name"),
    ({"cron": 5}, "cron must"),
    ({"enabled": "yes"}, "enabled"),
    ({"artifacts": []}, "at least one artifact"),
    ({"artifacts": EVTX}, "list of names"),
    ({"os": "beos"}, "unknown os"),
    ({"os": "windows", "exclude_labels": ["dc"]}, "OS or by labels, not both"),
    ({"expires": "soon"}, "expires"),
    ({"expires": "0m"}, "expiry"),
    ({"parameters": {"Other": {"A": "1"}}}, "not in artifacts"),
    ({"parameters": {EVTX: {"StartDate": {"now-12h": None}}}}, "quotes"),
    ({"parameters": {EVTX: {"StartDate": datetime.date(2026, 12, 29)}}}, "quotes"),
    ({"parameters": {EVTX: {"StartDate": "{now-12x}"}}}, "placeholder"),
])
def test_bad_entry_says_what_is_wrong(changes, message):
    with pytest.raises(ValueError, match=message):
        parse_schedule(entry(**changes))


def test_entries_survive_a_save(tmp_path):
    path = tmp_path / "s.yaml"
    good = parse_schedule(entry(parameters={EVTX: {"StartDate": "{now-12h}", "EndDate": "2026-12-29T00:00:00Z"}}))
    path.write_text("schedules:\n- {name: bad, cron: 5, parameters: {A: {StartDate: {now-12h}}}}\n")
    bad = sch.read_entries(str(path))
    sch.write_entries(str(path), bad + [sch.to_entry(good)])
    entries = sch.read_entries(str(path))
    assert entries[0] == bad[0] and parse_schedule(entries[1]) == good


def test_no_file_means_no_schedules(tmp_path):
    book = ScheduleBook(str(tmp_path / "none.yaml"))
    book.reload()
    assert (book.schedules, book.problem) == ([], "")


def test_duplicate_names_keep_the_first(tmp_path):
    write(tmp_path / "s.yaml", entry(), entry(cron="0 1 * * *"))
    book = ScheduleBook(str(tmp_path / "s.yaml"))
    book.reload()
    assert [s.cron for s in book.schedules] == ["0 6,18 * * *"] and "same name" in book.details


@pytest.mark.parametrize("text", ["schedules: [", "- a", "schedules: 5", "other: []",
                                  "schedules:\n- {name: a, x: 2026-13-45}"])
def test_a_broken_file_keeps_the_previous_version(tmp_path, capsys, text):
    path, clock = tmp_path / "s.yaml", Clock(D(2026, 12, 28, 10, 0))
    write(path, entry())
    book = ScheduleBook(str(path), clock)
    book.reload()
    path.write_text(text)
    book.reload()
    assert [s.name for s in book.schedules] == ["evtx"]
    assert book.problem == "s.yaml is broken: using the previous version"
    book.reload()
    book.remind()
    assert capsys.readouterr().err.count("is broken") == 1
    clock.now += datetime.timedelta(hours=1)
    book.remind()
    book.remind()
    assert capsys.readouterr().err.count("is broken") == 1
    write(path, entry())
    book.reload()
    assert book.problem == "" and "fine again" in capsys.readouterr().out


def test_a_broken_entry_keeps_its_previous_version_only(tmp_path):
    path = tmp_path / "s.yaml"
    write(path, entry(), entry(name="b"))
    book = ScheduleBook(str(path))
    book.reload()
    write(path, entry(cron="bad"), entry(name="b", cron="0 1 * * *"))
    book.reload()
    assert [(s.name, s.cron) for s in book.schedules] == [("evtx", "0 6,18 * * *"), ("b", "0 1 * * *")]
    assert "previous version" in book.problem and "evtx: cron" in book.details


def test_a_broken_entry_without_a_good_version_is_left_out(tmp_path):
    write(tmp_path / "s.yaml", entry(cron="bad"), entry(name="b"))
    book = ScheduleBook(str(tmp_path / "s.yaml"))
    book.reload()
    assert [s.name for s in book.schedules] == ["b"] and "1 schedule not running" in book.problem


def test_overdue_runs_count_as_one_and_reload_keeps_them(tmp_path):
    path = tmp_path / "s.yaml"
    write(path, entry(cron="0 * * * *"), entry(name="off", enabled=False))
    clock = Clock(D(2026, 12, 28, 10, 30))
    scheduler = Scheduler(ScheduleBook(str(path)), clock)
    scheduler.start()
    assert scheduler.upcoming() == ("evtx", D(2026, 12, 28, 11, 0)) and scheduler.due() == []
    clock.now = D(2026, 12, 28, 13, 20)  # a long export
    scheduler.reload()
    assert [when for _s, when in scheduler.due()] == [D(2026, 12, 28, 13, 0)]
    assert scheduler.due() == [] and scheduler.upcoming()[1] == D(2026, 12, 28, 14, 0)


def test_missed_runs_are_logged_and_not_launched(tmp_path, capsys):
    write(tmp_path / "s.yaml", entry())
    sch.save_state(str(tmp_path / "s-schedule_state.json"),
                   {"evtx": {"hunt_id": "H.1", "scheduled": "2026-12-26T06:00"}})
    scheduler = Scheduler(ScheduleBook(str(tmp_path / "s.yaml")), Clock(D(2026, 12, 28, 10, 0)))
    scheduler.start()
    assert scheduler.due() == [] and "missed since" in capsys.readouterr().err


def run(tmp_path, status, launched):
    return sch.run_schedule({}, parse_schedule(entry()), D(2026, 12, 28, 18, 0), "export_",
                            str(tmp_path / "schedule_state.json"),
                            launch=lambda cfg, spec: launched.append(spec.description) or f"H.{len(launched)}",
                            hunt_status=lambda cfg, hunt_id: status)


def test_run_is_skipped_only_while_the_previous_hunt_runs(tmp_path, capsys):
    launched = []
    assert run(tmp_path, None, launched) == "H.1"
    assert run(tmp_path, {"State": "RUNNING"}, launched) == ""
    assert "H.1 is still running" in capsys.readouterr().err
    assert run(tmp_path, {"State": "STOPPED"}, launched) == "H.2"
    assert run(tmp_path, None, launched) == "H.3"  # deleted on the server
    assert sch.load_schedule_state(str(tmp_path / "schedule_state.json"))["evtx"] == {
        "hunt_id": "H.3", "scheduled": "2026-12-28T18:00"}


@pytest.mark.parametrize("text", ["{", "[]", '{"evtx": 5}'])
def test_damaged_state_counts_as_empty(tmp_path, text):
    (tmp_path / "schedule_state.json").write_text(text)
    assert sch.load_schedule_state(str(tmp_path / "schedule_state.json")) == {}


def test_expiry_warning():
    assert sch.expiry_warning(parse_schedule(entry(expires="11h"))) == ""
    assert "12h apart" in sch.expiry_warning(parse_schedule(entry(expires="12h")))


def test_list_schedules(tmp_path):
    path = tmp_path / "s.yaml"
    write(path, entry())
    text, ok = sch.list_schedules(str(path), D(2026, 12, 28, 10, 0))
    assert ok and "Mon 2026-12-28 18:00" in text and len(text.splitlines()) == 6
    write(path, entry(), entry(name="b", cron="bad"))
    text, ok = sch.list_schedules(str(path), D(2026, 12, 28, 10, 0))
    assert not ok and "b: INVALID: cron" in text


def test_the_example_file_is_valid():
    from pathlib import Path
    path = Path(__file__).parent.parent / "schedules.example.yaml"
    checked = sch.check_entries(sch.read_entries(str(path)))
    assert [error for _label, _schedule, error in checked] == [""] * 5
    assert all(sch.expiry_warning(schedule) == "" for _label, schedule, _error in checked)


@pytest.mark.parametrize("schedules, state", [
    ("velastic-schedules.yaml", "velastic-schedule_state.json"),
    ("vopen-schedules.yaml", "vopen-schedule_state.json"),
    ("schedules.yaml", "schedule_state.json"),
    ("mine.yaml", "mine-schedule_state.json"),
])
def test_each_schedules_file_has_its_own_state(schedules, state):
    assert sch.state_path(f"/x/{schedules}") == f"/x/{state}"
