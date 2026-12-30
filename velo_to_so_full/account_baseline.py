# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The account uses the user approved, per computer, in account_baseline.json.
It says who worked where and when: personal data, readable by its owner only."""
import json
import os
from pathlib import Path

from accounts import Snapshot, totals
from mappings import atomic_write

DEFAULT_BASELINE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "account_baseline.json")


class BaselineError(ValueError):
    pass


def _read(path: str) -> dict:
    """{client ID: {"name", "uses": [...]}}. Raises BaselineError for a
    damaged file: taking it as empty would lose it at the next save."""
    if not Path(path).exists():
        return {}
    try:
        computers = json.loads(Path(path).read_text(encoding="utf-8"))["computers"]
        _combos(computers)
        return computers
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise BaselineError(f"cannot read {path}: {type(exc).__name__}: {exc}") from None


def _combos(computers: dict) -> dict:
    return {client_id: {(use["sid"], use["group"], use["outbound"].lower()): int(use["count"])
                        for use in computer["uses"]} for client_id, computer in computers.items()}


def load_baseline(path: str) -> dict:
    """{client ID: {combo: logons when it was approved}}, for accounts.compare()."""
    return _combos(_read(path))


def add_to_baseline(path: str, snapshot: Snapshot, today: str, only: set | None = None) -> dict:
    """Approve the snapshot, or `only` these (client ID, combo). What is in
    the file already stays as it is. Returns the new baseline."""
    computers = _read(path)  # read again: the file may have been edited by hand
    known = _combos(computers)
    shown = {(use.client_id, use.combo): use for use in snapshot.uses}
    for client_id, combos in totals(snapshot).items():
        wanted = {combo: n for combo, n in combos.items() if only is None or (client_id, combo) in only}
        if only is not None and not wanted:
            continue
        # Without any logon a computer still counts as compared from now on.
        entry = computers.setdefault(client_id, {"uses": []})
        entry["name"] = snapshot.computers[client_id].name
        for combo, count in sorted(wanted.items()):
            if combo not in known.get(client_id, {}):
                use = shown[client_id, combo]
                entry["uses"].append({"account": snapshot.labels[use.account], "sid": use.sid, "group": use.group,
                                      "outbound": use.outbound, "count": count, "approved": today})
    _write(path, computers)
    return _combos(computers)


def clear_baseline(path: str) -> dict:
    _read(path)  # a damaged file is left for the user to repair
    _write(path, {})
    return {}


def _write(path: str, computers: dict) -> None:
    atomic_write(Path(path), json.dumps({"computers": computers}, indent=1, ensure_ascii=False) + "\n", new_mode=0o600)
