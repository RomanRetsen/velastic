# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Local persistence of which hunts have already been exported, for --watch mode."""
import datetime
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path


def load_state(path: str) -> dict:
    p = Path(path)
    if not p.exists():
        return {"exported_hunts": []}
    try:
        return json.loads(p.read_text())
    except json.JSONDecodeError:
        return {"exported_hunts": []}


def save_state(path: str, state: dict) -> None:
    p = Path(path)
    fd, tmp_path = tempfile.mkstemp(dir=str(p.parent) or ".", prefix=p.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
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


@dataclass(frozen=True)
class ProcessedHunt:
    hunt_id: str
    status: str            # "exported" | "mismatch" (exported, mapped fields missing)
                           # | "retrying" | "failed" (the GUI adds "pending")
    description: str = ""
    when: str = ""         # ISO time of the export or last attempt; "" if unknown
    attempts: int = 0
    reason: str = ""


def processed_hunts(state: dict) -> list:
    """Every hunt the state file knows about, newest first. Hunts exported
    before times were recorded come last, by hunt ID, newest-looking first."""
    meta = state.get("exported_meta", {})
    hunts = [
        ProcessedHunt(hunt_id, "mismatch" if meta.get(hunt_id, {}).get("field_warning") else "exported",
                      meta.get(hunt_id, {}).get("description", ""), meta.get(hunt_id, {}).get("exported_at", ""),
                      reason=meta.get(hunt_id, {}).get("field_warning", ""))
        for hunt_id in state.get("exported_hunts", [])
    ]
    for hunt_id, entry in state.get("failed_hunts", {}).items():
        hunts.append(ProcessedHunt(hunt_id, entry.get("status", "retrying"), entry.get("description", ""),
                                   entry.get("last_attempt", ""), entry.get("attempts", 0),
                                   entry.get("reason", "")))
    timed = sorted((h for h in hunts if h.when), key=lambda h: h.when, reverse=True)
    untimed = sorted((h for h in hunts if not h.when), key=lambda h: h.hunt_id, reverse=True)
    return timed + untimed
