# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Local persistence of which hunts have already been exported, for --watch mode."""
import datetime
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path


class StateError(Exception):
    pass


def load_state(path: str) -> dict:
    """Raises StateError if the file is damaged (e.g. a slip while editing it):
    taking it as empty would export every hunt again, forget the skipped
    results, and overwrite the file."""
    p = Path(path)
    if not p.exists():
        return {"exported_hunts": []}
    try:
        state = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StateError(f"cannot read the state file {path}: {exc}. Nothing is exported until it is "
                         "corrected (or deleted, which exports every hunt again)") from exc
    if not isinstance(state, dict):
        raise StateError(f"the state file {path} is not a JSON object. Nothing is exported until it is "
                         "corrected (or deleted, which exports every hunt again)")
    return state


def save_state(path: str, state: dict) -> None:
    p = Path(path)
    fd, tmp_path = tempfile.mkstemp(dir=str(p.parent) or ".", prefix=p.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        os.replace(tmp_path, p)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


def is_exported(state: dict, hunt_id: str) -> bool:
    return hunt_id in state.get("exported_hunts", [])


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def mark_exported(state: dict, hunt_id: str, description: str = "", field_warning: str = "") -> dict:
    """`field_warning` says which mapped fields the results didn't have, if any."""
    hunts = set(state.get("exported_hunts", []))
    hunts.add(hunt_id)
    state["exported_hunts"] = sorted(hunts)
    # Kept beside the plain list so older state files and readers still work.
    meta = {"exported_at": _now(), "description": description}
    if field_warning:
        meta["field_warning"] = field_warning
    state.setdefault("exported_meta", {})[hunt_id] = meta
    state.get("failed_hunts", {}).pop(hunt_id, None)
    return state


def is_failed(state: dict, hunt_id: str) -> bool:
    return state.get("failed_hunts", {}).get(hunt_id, {}).get("status") == "failed"


def record_failure(state: dict, hunt_id: str, reason: str, max_attempts: int,
                   description: str = "") -> dict:
    """Count a failed verification; the hunt is "failed" (no more retries) once
    max_attempts is reached, "retrying" until then."""
    failures = state.setdefault("failed_hunts", {})
    attempts = failures.get(hunt_id, {}).get("attempts", 0) + 1
    failures[hunt_id] = {
        "status": "failed" if attempts >= max_attempts else "retrying",
        "attempts": attempts,
        "reason": reason,
        "last_attempt": _now(),
        "description": description,
    }
    return state


def reset_failure(state: dict, hunt_id: str) -> dict:
    """Forget a hunt's failed verifications, so the next poll tries it again."""
    state.get("failed_hunts", {}).pop(hunt_id, None)
    return state


def skip_mapping(state: dict, hunt_id: str, names, complete: bool, description: str = "") -> dict:
    """Remember that the user doesn't want these results (mapping names) of a
    hunt. `complete`: nothing else in the hunt is left to export."""
    entry = state.setdefault("skipped_mappings", {}).setdefault(hunt_id, {"names": []})
    entry["names"] = sorted(set(entry["names"]) | set(names))
    entry.update(complete=complete, description=description, skipped_at=_now())
    return state


def undo_skip(state: dict, hunt_id: str) -> dict:
    state.get("skipped_mappings", {}).pop(hunt_id, None)
    return state


def skipped_names(state: dict, hunt_id: str) -> set:
    return set(state.get("skipped_mappings", {}).get(hunt_id, {}).get("names", []))


def is_skipped(state: dict, hunt_id: str) -> bool:
    """True if the user skipped everything in the hunt."""
    return bool(state.get("skipped_mappings", {}).get(hunt_id, {}).get("complete"))


@dataclass(frozen=True)
class ProcessedHunt:
    hunt_id: str
    # "exported" | "mismatch" (exported, mapped fields missing) | "retrying"
    # | "failed" | "skipped" (the GUI adds "pending")
    status: str
    description: str = ""
    when: str = ""         # ISO time of the export or last attempt; "" if unknown
    attempts: int = 0
    reason: str = ""
    skipped: int = 0       # results the user skipped instead of mapping them


def processed_hunts(state: dict) -> list:
    """Every hunt the state file knows about, newest first. Hunts exported
    before times were recorded come last, by hunt ID, newest-looking first."""
    meta = state.get("exported_meta", {})
    hunts = [
        ProcessedHunt(hunt_id, "mismatch" if meta.get(hunt_id, {}).get("field_warning") else "exported",
                      meta.get(hunt_id, {}).get("description", ""), meta.get(hunt_id, {}).get("exported_at", ""),
                      reason=meta.get(hunt_id, {}).get("field_warning", ""),
                      skipped=len(skipped_names(state, hunt_id)))
        for hunt_id in state.get("exported_hunts", [])
    ]
    for hunt_id, entry in state.get("failed_hunts", {}).items():
        hunts.append(ProcessedHunt(hunt_id, entry.get("status", "retrying"), entry.get("description", ""),
                                   entry.get("last_attempt", ""), entry.get("attempts", 0),
                                   entry.get("reason", "")))
    known = {h.hunt_id for h in hunts}
    for hunt_id, entry in state.get("skipped_mappings", {}).items():
        if entry.get("complete") and hunt_id not in known:
            names = entry.get("names", [])
            hunts.append(ProcessedHunt(hunt_id, "skipped", entry.get("description", ""), entry.get("skipped_at", ""),
                                       reason=f"skipped, no mapping: {', '.join(names)}", skipped=len(names)))
    timed = sorted((h for h in hunts if h.when), key=lambda h: h.when, reverse=True)
    untimed = sorted((h for h in hunts if not h.when), key=lambda h: h.hunt_id, reverse=True)
    return timed + untimed
