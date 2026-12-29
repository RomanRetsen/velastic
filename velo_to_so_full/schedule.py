# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Launch hunts periodically while watch mode is on: schedules.yaml, cron
times, date placeholders in artifact parameters, and which run is due. No Qt
here: velastic_cli.py and the GUI both use it. Times are naive datetimes in
the local time of this machine."""
import datetime
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

from sensitive import sensitive_launch, warn_sensitive
from state import save_state
from velastic_log import log
from velociraptor import HuntSpec, build_hunt_query, get_hunt_status, is_hunt_finished, launch_hunt

SCHEDULED_PART = "scheduled_"  # follows the hunt prefix in the description of every scheduled hunt
REMIND_EVERY = datetime.timedelta(hours=1)
NAME_RE = re.compile(r"[A-Za-z0-9_.-]+")
KEYS = ("name", "enabled", "cron", "artifacts", "parameters", "os", "include_labels", "exclude_labels", "expires")
EXPIRES_UNITS = {"d": 86400, "h": 3600, "m": 60}
PLACEHOLDER_RE = re.compile(r"\{now[^}]*\}?")
OFFSET_RE = re.compile(r"\{now\s*(?:([+-])\s*(\d{1,4})\s*([mhdw])\s*)?\}")
OFFSET_UNITS = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}
SEARCH_DAYS = 366 * 8 + 1  # Feb 29 can be eight years away (1896-1904, 2096-2104)
HEADER = ("# Hunts VElastic launches periodically while watch mode is on; see\n"
          "# schedules.example.yaml. Placeholders and dates need quotes: \"{now-12h}\".\n"
          "# Saving in the GUI rewrites this file and drops other comments.\n")


class ScheduleError(Exception):
    """The schedules file as a whole can't be used."""


# ---- cron times -------------------------------------------------------------

@dataclass(frozen=True)
class Cron:
    minutes: tuple
    hours: tuple
    days: frozenset
    months: frozenset
    weekdays: frozenset  # 0 = Sunday
    either_day: bool     # both day fields are restricted: one match is enough

    def matches_day(self, day: datetime.date) -> bool:
        if day.month not in self.months:
            return False
        by_month, by_week = day.day in self.days, day.isoweekday() % 7 in self.weekdays
        return by_month or by_week if self.either_day else by_month and by_week


def _cron_field(text: str, name: str, low: int, high: int) -> set:
    values = set()
    for part in text.split(","):
        match = re.fullmatch(r"(?:\*|(\d+)(?:-(\d+))?)(?:/(\d+))?", part)
        if not match:
            raise ValueError(f"cron: bad {name} {part!r}")
        first, last, step = match.groups()
        if first is None:
            start, end = low, high
        else:
            start = int(first)
            end = int(last) if last else high if step else start
        if not low <= start <= end <= high or step and int(step) < 1:
            raise ValueError(f"cron: {name} {part!r} is outside {low}-{high}")
        values.update(range(start, end + 1, int(step or 1)))
    return values


@lru_cache(maxsize=256)
def parse_cron(text: str) -> Cron:
    fields = text.split()
    if len(fields) != 5:
        raise ValueError("cron: five fields are needed: minute hour day-of-month month day-of-week")
    minutes, hours, days, months, weekdays = (
        _cron_field(value, *limits) for value, limits in zip(fields, (
            ("minute", 0, 59), ("hour", 0, 23), ("day of month", 1, 31), ("month", 1, 12), ("day of week", 0, 7))))
    cron = Cron(tuple(sorted(minutes)), tuple(sorted(hours)), frozenset(days), frozenset(months),
                frozenset(day % 7 for day in weekdays),
                not fields[2].startswith("*") and not fields[4].startswith("*"))
    if next_run(cron, datetime.datetime(2026, 1, 1)) is None:
        raise ValueError(f"cron: {text!r} never matches a date")
    return cron


def next_run(cron: Cron, after: datetime.datetime):
    """The first matching time later than `after`, or None if there is none."""
    day = after.date()
    for _ in range(SEARCH_DAYS):
        if cron.matches_day(day):
            for hour in cron.hours:
                for minute in cron.minutes:
                    when = datetime.datetime.combine(day, datetime.time(hour, minute))
                    if when > after:
                        return when
        day += datetime.timedelta(days=1)
    return None


def next_runs(cron: Cron, after: datetime.datetime, count: int) -> list:
    runs = []
    while len(runs) < count:
        after = next_run(cron, after)
        runs.append(after)
    return runs


# ---- one schedule -----------------------------------------------------------

@dataclass(frozen=True)
class Schedule:
    name: str
    cron: str
    artifacts: list
    parameters: dict = field(default_factory=dict)  # artifact -> {parameter: text, may hold placeholders}
    os: str = ""
    include_labels: list = field(default_factory=list)
    exclude_labels: list = field(default_factory=list)
    expires_seconds: int = 3600
    enabled: bool = True


def resolve(text: str, scheduled: datetime.datetime) -> str:
    """Fill in {now}, {now-12h}, ... as UTC, counted from the scheduled time."""
    now = scheduled.astimezone(datetime.timezone.utc)

    def fill(match):
        offset = OFFSET_RE.fullmatch(match[0])
        if not offset:
            raise ValueError(f"bad placeholder {match[0]!r}: use {{now}} or e.g. {{now-12h}} (m, h, d or w)")
        sign, amount, unit = offset.groups()
        when = now
        if sign:
            delta = datetime.timedelta(**{OFFSET_UNITS[unit]: int(amount)})
            when = now + delta if sign == "+" else now - delta
        return when.strftime("%Y-%m-%dT%H:%M:%SZ")

    return PLACEHOLDER_RE.sub(fill, text)


def spec_for(schedule: Schedule, scheduled: datetime.datetime, hunt_prefix: str) -> HuntSpec:
    return HuntSpec(
        description=f"{hunt_prefix}{SCHEDULED_PART}{schedule.name}_{scheduled:%Y-%m-%d_%H%M}",
        artifacts=list(schedule.artifacts),
        parameters={artifact: {key: resolve(value, scheduled) for key, value in params.items()}
                    for artifact, params in schedule.parameters.items()},
        os=schedule.os, include_labels=list(schedule.include_labels),
        exclude_labels=list(schedule.exclude_labels), expires_seconds=schedule.expires_seconds)


def expiry_warning(schedule: Schedule) -> str:
    """Velociraptor keeps a hunt RUNNING until it expires, and a schedule
    whose previous hunt is still running skips its run."""
    runs = next_runs(parse_cron(schedule.cron), datetime.datetime(2026, 1, 1), 100)
    gap = min(later - earlier for earlier, later in zip(runs, runs[1:]))
    if schedule.expires_seconds < gap.total_seconds():
        return ""
    return (f"the hunt expires after {format_expires(schedule.expires_seconds)}, but runs can be only "
            f"{format_expires(int(gap.total_seconds()))} apart: a run is skipped while the previous hunt "
            "is still running")


def format_expires(seconds: int) -> str:
    for unit, size in EXPIRES_UNITS.items():
        if seconds % size == 0:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def _text_list(entry: dict, key: str) -> list:
    value = entry.get(key) or []
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ValueError(f"{key} must be a list of names")
    return value


def _parameters(entry: dict, artifacts: list) -> dict:
    value = entry.get("parameters") or {}
    if not isinstance(value, dict) or not all(isinstance(params, dict) for params in value.values()):
        raise ValueError("parameters must be artifact: {parameter: value}")
    result = {}
    for artifact, params in value.items():
        if artifact not in artifacts:
            raise ValueError(f"parameters are given for {artifact}, which is not in artifacts")
        for key, item in params.items():
            if isinstance(item, bool) or not isinstance(item, (str, int, float)):
                raise ValueError(f"parameter {key} must be text or a number: put the value in quotes, "
                                 'e.g. "{now-12h}", "2026-12-29T00:00:00Z" or "Y"')
            resolve(str(item), datetime.datetime(2026, 1, 1))  # reject a bad placeholder now
        if params:
            result[artifact] = {str(key): str(item) for key, item in params.items()}
    return result


def parse_schedule(entry) -> Schedule:
    """One entry of the file; raises ValueError saying what is wrong with it."""
    if not isinstance(entry, dict):
        raise ValueError("a schedule must be a list of key: value")
    unknown = [str(key) for key in entry if key not in KEYS]
    if unknown:
        raise ValueError(f"unknown key {', '.join(unknown)}")
    name, cron, enabled = entry.get("name"), entry.get("cron"), entry.get("enabled", True)
    if name in (None, ""):
        raise ValueError("give the schedule a name, e.g. evtx_logons")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise ValueError("name must consist of letters, digits, '_', '.' and '-'")
    if not isinstance(cron, str):
        raise ValueError('cron must be text in quotes, e.g. "0 2 * * *"')
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be true or false")
    parse_cron(cron)
    expires = re.fullmatch(r"(\d+)([mhd])", str(entry.get("expires", "1h")))
    if not expires:
        raise ValueError("expires must be e.g. 30m, 12h or 1d")
    artifacts = _text_list(entry, "artifacts")
    schedule = Schedule(name, cron, artifacts, _parameters(entry, artifacts), entry.get("os") or "",
                        _text_list(entry, "include_labels"), _text_list(entry, "exclude_labels"),
                        int(expires[1]) * EXPIRES_UNITS[expires[2]], enabled)
    build_hunt_query(spec_for(schedule, datetime.datetime(2026, 1, 1), ""))  # artifacts, OS, expiry
    return schedule


def to_entry(schedule: Schedule) -> dict:
    entry = {"name": schedule.name, "enabled": schedule.enabled, "cron": schedule.cron,
             "artifacts": list(schedule.artifacts)}
    for key in ("parameters", "os", "include_labels", "exclude_labels"):
        if getattr(schedule, key):
            entry[key] = getattr(schedule, key)
    entry["expires"] = format_expires(schedule.expires_seconds)
    return entry


# ---- the file ---------------------------------------------------------------

def read_entries(path: str) -> list:
    """The file's raw entries, valid or not; [] if there is no file."""
    p = Path(path)
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except yaml.YAMLError as exc:
        raise ScheduleError(f"invalid YAML: {' '.join(str(exc).split())}") from exc
    except (OSError, ValueError) as exc:  # ValueError: not UTF-8, or an impossible date
        raise ScheduleError(f"cannot read: {exc}") from exc
    if data is None:
        return []
    entries = data.get("schedules") if isinstance(data, dict) else None
    if not isinstance(data, dict) or set(data) != {"schedules"} or not isinstance(entries, (list, type(None))):
        raise ScheduleError("expected one key, schedules, holding a list")
    return entries or []


def write_entries(path: str, entries: list) -> None:
    p = Path(path)
    text = HEADER + yaml.safe_dump({"schedules": entries}, sort_keys=False, allow_unicode=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(p.parent), prefix=p.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp_path, p)
    except BaseException:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


def entry_label(entry, index: int) -> str:
    name = entry.get("name") if isinstance(entry, dict) else None
    return name if isinstance(name, str) and name else f"entry {index + 1}"


def check_entries(entries: list) -> list:
    """[(label, Schedule or None, error)] for each entry, in order."""
    result, seen = [], set()
    for index, entry in enumerate(entries):
        label = entry_label(entry, index)
        try:
            schedule = parse_schedule(entry)
            if schedule.name in seen:
                raise ValueError("another schedule has the same name")
            seen.add(schedule.name)
            result.append((label, schedule, ""))
        except ValueError as exc:
            result.append((label, None, str(exc)))
    return result


class ScheduleBook:
    """The schedules in use. When the file, or one entry, is broken, its last
    good version stays in use (in memory only)."""

    def __init__(self, path: str, clock=datetime.datetime.now):
        self.path = path
        self.schedules = []
        self.problem = ""  # one line for the status bar; "" when the file is fine
        self.details = ""
        self._clock = clock
        self._reminded = None

    def reload(self) -> None:
        previous = {schedule.name: schedule for schedule in self.schedules}
        try:
            checked = check_entries(read_entries(self.path))
        except ScheduleError as exc:
            self._report(str(exc), "using the previous version" if previous else "no schedule is running")
            return
        valid = {schedule.name for _label, schedule, _error in checked if schedule}
        self.schedules, errors, stopped = [], [], 0
        for label, schedule, error in checked:
            if schedule is None:
                errors.append(f"{label}: {error}")
                if label in valid:  # a duplicate: the other one runs
                    continue
                schedule = previous.get(label)
                valid.add(label)
            if schedule is None:
                stopped += 1
            else:
                self.schedules.append(schedule)
        self._report("; ".join(errors), f"{stopped} schedule{'s' * (stopped != 1)} not running" if stopped
                     else "using the previous version")

    def _report(self, details: str, effect: str) -> None:
        file_name = os.path.basename(self.path)
        problem = f"{file_name} is broken: {effect}" if details else ""
        if (problem, details) == (self.problem, self.details):
            return
        self.problem, self.details = problem, details
        if problem:
            self._log_problem()
        else:
            log.info(f"{file_name} is fine again")

    def _log_problem(self) -> None:
        self._reminded = self._clock()
        log.error(f"{self.problem} ({self.details})")

    def remind(self) -> None:
        """Call often while watch mode is on: repeats the problem every hour."""
        if self.problem and self._clock() - self._reminded >= REMIND_EVERY:
            self._log_problem()


# ---- running ----------------------------------------------------------------

class Scheduler:
    """Knows each enabled schedule's next run. Only decides; run_schedule() launches."""

    def __init__(self, book: ScheduleBook, clock=datetime.datetime.now):
        self.book = book
        self._clock = clock
        self._next = {}  # name -> (cron text, next run)

    def start(self) -> None:
        self._next = {}
        self.reload()
        now = self._clock()
        last_runs = load_schedule_state(state_path(self.book.path))
        for schedule in self._enabled():
            if warning := expiry_warning(schedule):
                log.warning(f"schedule {schedule.name}: {warning}")
            try:
                last = datetime.datetime.fromisoformat(last_runs[schedule.name]["scheduled"])
                missed = next_run(parse_cron(schedule.cron), last) < now
            except (KeyError, TypeError, ValueError):  # never ran, or a damaged state file
                continue
            if missed:
                log.warning(f"schedule {schedule.name}: last launched for {last:%Y-%m-%d %H:%M}; the runs "
                            "missed since then are skipped")
        if upcoming := self.upcoming():
            log.info(f"scheduler on: {len(self._next)} enabled, next {upcoming[0]} at {upcoming[1]:%Y-%m-%d %H:%M}")

    def reload(self) -> None:
        """Re-read the file. A schedule whose times didn't change keeps its next run."""
        self.book.reload()
        now, planned = self._clock(), {}
        for schedule in self._enabled():
            cron, when = self._next.get(schedule.name, (None, None))
            if cron != schedule.cron:
                when = next_run(parse_cron(schedule.cron), now)
            planned[schedule.name] = (schedule.cron, when)
        self._next = planned

    def due(self) -> list:
        """[(schedule, scheduled time)] to launch now. Several overdue runs of
        one schedule count as one, the latest."""
        now, runs = self._clock(), []
        for schedule in self._enabled():
            cron_text, when = self._next[schedule.name]
            if when > now:
                continue
            cron = parse_cron(cron_text)
            while (following := next_run(cron, when)) <= now:
                when = following
            self._next[schedule.name] = (cron_text, following)
            runs.append((schedule, when))
        return runs

    @property
    def active(self) -> int:
        """How many enabled schedules are in use."""
        return len(self._next)

    def upcoming(self):
        """(name, time) of the next launch, or None."""
        return min(((name, when) for name, (_cron, when) in self._next.items()),
                   key=lambda item: item[1], default=None)

    def _enabled(self) -> list:
        return [schedule for schedule in self.book.schedules if schedule.enabled]


def state_path(schedules_path: str) -> str:
    return os.path.join(os.path.dirname(schedules_path), "schedule_state.json")


def load_schedule_state(path: str) -> dict:
    """{schedule: {"hunt_id", "scheduled"}} of each last launch; {} if missing or damaged."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def run_schedule(velo_config: dict, schedule: Schedule, scheduled: datetime.datetime, hunt_prefix: str,
                 state_file: str, launch=launch_hunt, hunt_status=get_hunt_status,
                 allow_sensitive: bool = False) -> str:
    """Launch the hunt and record it; "" if the previous one still runs.
    Raises if the server can't be asked or refuses: the caller logs it."""
    state = load_schedule_state(state_file)
    previous = state.get(schedule.name, {}).get("hunt_id")
    if previous:
        status = hunt_status(velo_config, previous)
        if status and not is_hunt_finished(status):
            log.warning(f"schedule {schedule.name}: the {scheduled:%H:%M} run is skipped, its previous hunt "
                        f"{previous} is still running")
            return ""
    spec = spec_for(schedule, scheduled, hunt_prefix)
    hunt_id = launch(velo_config, spec)
    log.info(f"launched hunt {hunt_id} ({spec.description})")
    warn_sensitive(hunt_id, sensitive_launch(spec.artifacts), "launched", allow_sensitive)
    state[schedule.name] = {"hunt_id": hunt_id, "scheduled": scheduled.isoformat(timespec="minutes")}
    save_state(state_file, state)
    return hunt_id


def list_schedules(path: str, now: datetime.datetime) -> tuple:
    """(text, ok) for --list-schedules."""
    try:
        checked = check_entries(read_entries(path))
    except ScheduleError as exc:
        return f"{path}: {exc}", False
    if not checked:
        return f"no schedules in {path}", True
    lines = []
    for label, schedule, error in checked:
        if error:
            lines.append(f"{label}: INVALID: {error}")
            continue
        lines.append(f"{label}: {'enabled' if schedule.enabled else 'disabled'}, {schedule.cron}, "
                     f"{', '.join(schedule.artifacts)}")
        lines += [f"    {when:%a %Y-%m-%d %H:%M}" for when in next_runs(parse_cron(schedule.cron), now, 5)]
        if warning := expiry_warning(schedule):
            lines.append(f"    warning: {warning}")
    return "\n".join(lines), all(schedule for _label, schedule, _error in checked)
