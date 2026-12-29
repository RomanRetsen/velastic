# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""What VElastic knows about ECS: ecs_hints.yaml says which ECS field (and
type) a Velociraptor field usually belongs in, so the mapping editor can
suggest it. Only the GUI reads the file; the exporter never does.

A field name is compared without case, spaces, "_" and "-"; a dotted one has
to match as a whole (Hash.MD5, not just MD5). `artifact` limits an entry to
mapping names matching a wildcard; such an entry beats one without."""
import fnmatch
import ipaddress
import os
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from mappings import DATE_RE, TIMESTAMP, VALID_TYPES, atomic_write, is_dotted_name, yaml_scalar
from velastic_log import log

DEFAULT_HINTS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ecs_hints.yaml")
DEFAULT_HEADER = "# Which ECS field a Velociraptor field usually belongs in; see USAGE.md, \"ECS hints\".\n"
_SEPARATORS = re.compile(r"[\s_\-]+")


class HintsError(Exception):
    """The hints file can't be read or an entry in it is invalid."""


@dataclass(frozen=True)
class Hint:
    field: str
    target: str
    type: str
    artifact: str = ""  # wildcard on the mapping name; "" is any


def _key(field: str) -> str:
    return _SEPARATORS.sub("", field.lower())


def _entry(data) -> Hint:
    if not isinstance(data, dict):
        raise HintsError("expected {field: ..., target: ..., type: ...}")
    extra = set(data) - {"field", "artifact", "target", "type"}
    if extra:
        raise HintsError(f"unexpected keys {sorted(map(str, extra))}")
    field, artifact, target, field_type = (data.get(k) for k in ("field", "artifact", "target", "type"))
    if not isinstance(field, str) or not _key(field):
        raise HintsError("'field' must be a Velociraptor field name")
    if artifact is not None and not isinstance(artifact, str):
        raise HintsError(f"{field}: 'artifact' must be a name or a wildcard such as \"*Pslist*\"")
    if not is_dotted_name(target):
        raise HintsError(f"{field}: 'target' must be a dotted field name")
    if field_type not in VALID_TYPES:
        raise HintsError(f"{field}: unknown type {field_type!r} (valid: {', '.join(VALID_TYPES)})")
    if target == TIMESTAMP and field_type != "date":
        raise HintsError(f"{field}: only a date field can be written to {TIMESTAMP}")
    return Hint(field, target, field_type, artifact or "")


def parse_hints(text: str) -> list:
    """The entries of a hints file; HintsError names the first bad line."""
    try:
        data = yaml.safe_load(text)
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f"line {mark.line + 1}: " if mark else ""
        raise HintsError(f"{where}invalid YAML: {getattr(exc, 'problem', None) or exc}") from exc
    if not isinstance(data, dict) or set(data) != {"hints"}:
        raise HintsError("expected a single list named 'hints'")
    if data["hints"] is None:
        return []
    if not isinstance(data["hints"], list):
        raise HintsError("'hints' must be a list")
    nodes = root.value[0][1].value
    hints, seen = [], set()
    for entry, node in zip(data["hints"], nodes):
        line = node.start_mark.line + 1
        try:
            hint = _entry(entry)
        except HintsError as exc:
            raise HintsError(f"line {line}: {exc}") from None
        key = (_key(hint.field), hint.artifact.lower())
        if key in seen:
            raise HintsError(f"line {line}: {hint.field} is listed twice"
                             + (f" for {hint.artifact}" if hint.artifact else ""))
        seen.add(key)
        hints.append(hint)
    return hints


def load_hints(path: str) -> list:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise HintsError(f"cannot read {path}: {exc}") from exc
    return parse_hints(text)


def load_hints_or_none(path: str) -> list:
    """For callers that only want suggestions: a bad file means no hints."""
    try:
        return load_hints(path)
    except HintsError as exc:
        log.warning(f"no ECS suggestions: {exc}")
        return []


def _fits(value, field_type: str) -> bool:
    """Whether a sample value can be indexed as the type; unknown (null, "") counts as yes."""
    if value is None or value == "" or value == []:
        return True
    if isinstance(value, list) and field_type != "object":
        return all(_fits(v, field_type) for v in value)
    if field_type == "object":
        return isinstance(value, dict)
    if isinstance(value, dict):
        return False
    if field_type == "boolean":
        return isinstance(value, bool) or value in ("true", "false")
    if field_type in ("long", "double"):
        if isinstance(value, bool):
            return False
        try:
            int(value) if field_type == "long" else float(value)
        except (TypeError, ValueError, OverflowError):
            return False
        return True
    if field_type == "ip":
        try:
            ipaddress.ip_address(value)
        except ValueError:
            return False
        return isinstance(value, str)
    if field_type == "date":
        return bool(DATE_RE.match(value)) if isinstance(value, str) else not isinstance(value, bool)
    return True


def suggest(hints: list, name: str, source: str, value=None):
    """(target, type) for a source field of the mapping `name`, or None if
    nothing is known or the sample value doesn't fit the known type."""
    key = _key(source)
    general = None
    for hint in hints:
        if _key(hint.field) != key:
            continue
        if hint.artifact:
            if fnmatch.fnmatchcase(name.lower(), hint.artifact.lower()):
                break
        elif general is None:
            general = hint
    else:
        hint = general
    if hint is None or not _fits(value, hint.type):
        return None
    return hint.target, hint.type


def hints_to_yaml(hints: list, header: str | None = None) -> str:
    lines = []
    for hint in hints:
        artifact = f"artifact: {yaml_scalar(hint.artifact)}, " if hint.artifact else ""
        lines.append(f"  - {{field: {yaml_scalar(hint.field)}, {artifact}target: {yaml_scalar(hint.target)}, "
                     f"type: {hint.type}}}")
    return (DEFAULT_HEADER if header is None else header) + "hints:\n" + "".join(line + "\n" for line in lines)


def save_text(path: str, text: str) -> None:
    """Write the file as given; nothing is written if it isn't valid."""
    parse_hints(text)
    atomic_write(Path(path), text)
