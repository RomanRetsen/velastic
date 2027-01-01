# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Hunt presets: named sets of artifacts in presets.yaml, each launched as one
hunt whenever the user asks. No Qt here: velastic_cli.py and the GUI both use
it."""
import datetime
import re
from dataclasses import dataclass, field

import hunt_entries
import product
from hunt_entries import (EntriesError, check_keys, format_expires, parse_expires, parse_parameters, resolve_all,
                          text_list)
from velociraptor import HuntSpec, build_hunt_query

PRESET_PART = "preset_"  # follows the hunt prefix in the description of every hunt launched from a preset
DEFAULT_CPU_LIMIT = 75   # percent of all cores, for the whole client: Velociraptor doesn't add up its queries
NAME_RE = re.compile(r"[A-Za-z0-9_.-]+(?: +[A-Za-z0-9_.-]+)*")
KEYS = ("name", "artifacts", "parameters", "os", "include_labels", "exclude_labels", "cpu_limit", "expires")
HEADER = (f"# Hunt presets: sets of artifacts {product.current().name} launches as one hunt when you ask;\n"
          "# see presets.example.yaml. Placeholders and dates need quotes: \"{now-12h}\".\n"
          "# Saving in the GUI rewrites this file and drops other comments.\n")


@dataclass(frozen=True)
class Preset:
    name: str
    artifacts: list
    parameters: dict = field(default_factory=dict)  # artifact -> {parameter: text, may hold placeholders}
    os: str = ""
    include_labels: list = field(default_factory=list)
    exclude_labels: list = field(default_factory=list)
    cpu_limit: int = DEFAULT_CPU_LIMIT
    expires_seconds: int = 3600


def parse_preset(entry) -> Preset:
    """One entry of the file; raises ValueError saying what is wrong with it."""
    check_keys(entry, KEYS, "preset")
    name, cpu_limit = entry.get("name"), entry.get("cpu_limit", DEFAULT_CPU_LIMIT)
    if name in (None, ""):
        raise ValueError("give the preset a name, e.g. Persistence")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise ValueError("name must consist of letters, digits, '_', '.', '-' and spaces between them")
    if isinstance(cpu_limit, bool) or not isinstance(cpu_limit, int) or not 1 <= cpu_limit <= 100:
        raise ValueError("cpu_limit must be a whole number from 1 to 100 (percent)")
    artifacts = text_list(entry, "artifacts")
    preset = Preset(name, artifacts, parse_parameters(entry, artifacts), entry.get("os") or "",
                    text_list(entry, "include_labels"), text_list(entry, "exclude_labels"), cpu_limit,
                    parse_expires(entry.get("expires", "1h")))
    build_hunt_query(spec_for(preset, datetime.datetime(2026, 1, 1), ""))  # artifacts, OS and labels, expiry
    return preset


def to_entry(preset: Preset) -> dict:
    entry = {"name": preset.name, "artifacts": list(preset.artifacts)}
    for key in ("parameters", "os", "include_labels", "exclude_labels"):
        if getattr(preset, key):
            entry[key] = getattr(preset, key)
    return {**entry, "cpu_limit": preset.cpu_limit, "expires": format_expires(preset.expires_seconds)}


def spec_for(preset: Preset, now: datetime.datetime, hunt_prefix: str, target: tuple | None = None) -> HuntSpec:
    """The hunt to launch. `target`: (os, include labels, exclude labels) to
    use instead of the preset's, for this launch only."""
    os_name, include_labels, exclude_labels = target or (preset.os, preset.include_labels, preset.exclude_labels)
    return HuntSpec(description=f"{hunt_prefix}{PRESET_PART}{preset.name}_{now:%Y-%m-%d_%H%M}",
                    artifacts=list(preset.artifacts), parameters=resolve_all(preset.parameters, now), os=os_name,
                    include_labels=list(include_labels), exclude_labels=list(exclude_labels),
                    expires_seconds=preset.expires_seconds, cpu_limit=preset.cpu_limit)


def target_text(preset: Preset) -> str:
    parts = [preset.os] if preset.os else []
    if preset.include_labels:
        parts.append(f"labels {', '.join(preset.include_labels)}")
    if preset.exclude_labels:
        parts.append(f"not {', '.join(preset.exclude_labels)}")
    return "; ".join(parts) or "all machines"


# ---- the file ---------------------------------------------------------------

def read_entries(path: str) -> list:
    """The file's raw entries, valid or not; [] if there is no file."""
    return hunt_entries.read_entries(path, "presets")


def write_entries(path: str, entries: list) -> None:
    hunt_entries.write_entries(path, "presets", HEADER, entries)


def check_entries(entries: list) -> list:
    """[(label, Preset or None, error)] for each entry, in order."""
    return hunt_entries.check_entries(entries, parse_preset, "preset")


def find_preset(path: str, name: str) -> Preset:
    """Raises ValueError if there is no such preset or it can't be used."""
    try:
        checked = check_entries(read_entries(path))
    except EntriesError as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if not checked:
        raise ValueError(f"{path}: no presets")
    errors = []
    for label, preset, error in checked:
        if label == name:
            if preset:
                return preset
            errors.append(error)
    if errors:
        raise ValueError(f"preset {name}: {errors[0]}")
    raise ValueError(f"no preset {name!r} in {path}; it has: {', '.join(label for label, _p, _e in checked)}")


def list_presets(path: str) -> tuple:
    """(text, ok) for --list-presets."""
    try:
        checked = check_entries(read_entries(path))
    except EntriesError as exc:
        return f"{path}: {exc}", False
    if not checked:
        return f"no presets in {path}", True
    lines = [f"{label}: INVALID: {error}" if error else
             f"{label}: {target_text(preset)}, CPU limit {preset.cpu_limit} %, {', '.join(preset.artifacts)}"
             for label, preset, error in checked]
    return "\n".join(lines), all(preset for _label, preset, _error in checked)
