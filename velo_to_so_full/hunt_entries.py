# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""What schedules.yaml and presets.yaml have in common: a list of hunts under
one key, their artifact parameters with date placeholders, and expiry. No Qt."""
import datetime
import os
import re
import tempfile
from pathlib import Path

import yaml

EXPIRES_UNITS = {"d": 86400, "h": 3600, "m": 60}
PLACEHOLDER_RE = re.compile(r"\{now[^}]*\}?")
OFFSET_RE = re.compile(r"\{now\s*(?:([+-])\s*(\d{1,4})\s*([mhdw])\s*)?\}")
OFFSET_UNITS = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}


class EntriesError(Exception):
    """The file as a whole can't be used."""


# ---- values -----------------------------------------------------------------

def resolve(text: str, at: datetime.datetime) -> str:
    """Fill in {now}, {now-12h}, ... as UTC, counted from `at` (local time)."""
    now = at.astimezone(datetime.timezone.utc)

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


def resolve_all(parameters: dict, at: datetime.datetime) -> dict:
    return {artifact: {key: resolve(value, at) for key, value in params.items()}
            for artifact, params in parameters.items()}


def format_expires(seconds: int) -> str:
    for unit, size in EXPIRES_UNITS.items():
        if seconds % size == 0:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def parse_expires(value) -> int:
    expires = re.fullmatch(r"(\d+)([mhd])", str(value))
    if not expires:
        raise ValueError("expires must be e.g. 30m, 12h or 1d")
    return int(expires[1]) * EXPIRES_UNITS[expires[2]]


def check_keys(entry, keys, what: str) -> None:
    if not isinstance(entry, dict):
        raise ValueError(f"a {what} must be a list of key: value")
    unknown = [str(key) for key in entry if key not in keys]
    if unknown:
        raise ValueError(f"unknown key {', '.join(unknown)}")


def text_list(entry: dict, key: str) -> list:
    value = entry.get(key) or []
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ValueError(f"{key} must be a list of names")
    return value


def parse_parameters(entry: dict, artifacts: list) -> dict:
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


# ---- the file ---------------------------------------------------------------

def read_entries(path: str, key: str) -> list:
    """The raw entries under `key`, valid or not; [] if there is no file."""
    p = Path(path)
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except yaml.YAMLError as exc:
        raise EntriesError(f"invalid YAML: {' '.join(str(exc).split())}") from exc
    except (OSError, ValueError) as exc:  # ValueError: not UTF-8, or an impossible date
        raise EntriesError(f"cannot read: {exc}") from exc
    if data is None:
        return []
    entries = data.get(key) if isinstance(data, dict) else None
    if not isinstance(data, dict) or set(data) != {key} or not isinstance(entries, (list, type(None))):
        raise EntriesError(f"expected one key, {key}, holding a list")
    return entries or []


def write_entries(path: str, key: str, header: str, entries: list) -> None:
    p = Path(path)
    text = header + yaml.safe_dump({key: entries}, sort_keys=False, allow_unicode=True)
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


def check_entries(entries: list, parse, what: str) -> list:
    """[(label, parsed entry or None, error)] for each entry, in order.
    `parse` returns an object with a name or raises ValueError."""
    result, seen = [], set()
    for index, entry in enumerate(entries):
        label = entry_label(entry, index)
        try:
            parsed = parse(entry)
            if parsed.name in seen:
                raise ValueError(f"another {what} has the same name")
            seen.add(parsed.name)
            result.append((label, parsed, ""))
        except ValueError as exc:
            result.append((label, None, str(exc)))
    return result
