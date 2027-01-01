# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Per-artifact field mappings, loaded from one YAML file per artifact in a
mappings directory (e.g. mappings/Windows.System.Pslist.yaml). A mapping is an
allowlist: only the fields it lists are indexed, each renamed to its dotted ECS
`target` and typed via an Elasticsearch index template.

A source may be a dotted path into a nested value (System.Provider.Name), a
`target` may be a list (one value written to several fields), and the type
`object` copies a whole dictionary, indexing each of its subfields as keyword.
`lowercase: true` (keyword and text fields only) lowercases the value, or each
string of a list, before it is indexed. `optional: true` marks a field that
results normally may not have, so the field check before an export
(exporter.check_fields()) doesn't report it as missing."""
import ipaddress
import itertools
import json
import os
import re
import tempfile
from pathlib import Path

import yaml

VALID_TYPES = ("keyword", "text", "ip", "long", "double", "date", "boolean", "object")
LOWERCASE_TYPES = ("keyword", "text")

# Subfields of an `object` field are indexed as keyword, whatever their JSON
# type, so a name that is a number in one event and a string in another never
# clashes. Longer values stay in _source but aren't indexed (a keyword term over
# 32 KB would get the whole document rejected).
OBJECT_SUBFIELD_MAPPING = {"type": "keyword", "ignore_above": 1024}
OBJECT_SUBFIELD_JSON_TYPES = ["string", "long", "double", "boolean", "date"]

# A mapping may write a field of the row to @timestamp (type date). The export
# time then goes to event.ingested.
TIMESTAMP = "@timestamp"
INGESTED = "event.ingested"

DATE_FORMAT = "strict_date_optional_time||epoch_second||epoch_millis"
# @timestamp keeps Elasticsearch's default format: with epoch_second in it, EQL
# sequences find nothing (seen on Elasticsearch 9.0.8; single-event queries
# still work). normalize.py writes @timestamp as an ISO string.
TIMESTAMP_PROPERTY = {"type": "date"}

# A keyword term over 32,766 bytes gets the whole document rejected. Longer
# values of a mapped keyword field stay in _source but aren't indexed; 8,191
# characters are at most 32,764 bytes in UTF-8.
KEYWORD_IGNORE_ABOVE = 8191

# Fields normalize.py adds to every document regardless of the mapping.
BASE_FIELDS = {
    "@timestamp": "date",
    "host.id": "keyword",
    "host.name": "keyword",
    "event.dataset": "keyword",
    "velociraptor.hunt_id": "keyword",
}

# Also added to every document when known: where the row came from. Unlike the
# base fields a mapping may use these targets itself (Windows.Sys.Interfaces
# writes host.ip); its own field then wins, see detail_fields().
DETAIL_FIELDS = {
    "host.ip": "ip",
    "host.os.type": "keyword",
    "host.os.name": "keyword",
    "velociraptor.flow_id": "keyword",
}


class MappingError(Exception):
    pass


# libyaml's loader when PyYAML has it: the ~1,000 mapping files are re-read
# before every poll, in 0.1 s instead of 1.1 s.
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def _load_yaml(text: str):
    return yaml.load(text, Loader=_YAML_LOADER)


def _read_yaml(path: Path):
    """The file's contents. Every problem is a MappingError, so that one bad
    file never ends watch mode (see exporter.reload_mappings())."""
    try:
        return _load_yaml(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise MappingError(f"{path.name}: invalid YAML: {exc}") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise MappingError(f"{path.name}: cannot read: {exc}") from exc


def targets_of(spec: dict) -> list:
    target = spec["target"]
    return target if isinstance(target, list) else [target]


def _es_type(field_type: str) -> dict:
    if field_type == "object":
        return {"type": "object"}
    if field_type == "date":
        return {"type": "date", "format": DATE_FORMAT}
    if field_type == "keyword":
        return {"type": "keyword", "ignore_above": KEYWORD_IGNORE_ABOVE}
    return {"type": field_type}


def _add_property(props: dict, target: str, field_type: str, prop: dict | None = None) -> None:
    parts = target.split(".")
    node = props
    for i, part in enumerate(parts[:-1]):
        child = node.setdefault(part, {"properties": {}})
        if "properties" not in child:
            raise MappingError(f"target '{target}' conflicts with field '{'.'.join(parts[:i + 1])}': it would "
                               "lie inside that field. Map a dictionary either whole (type object) or by "
                               "its subfields, not both")
        node = child["properties"]
    if parts[-1] in node:
        raise MappingError(f"target '{target}' conflicts with another target")
    node[parts[-1]] = prop if prop is not None else _es_type(field_type)


def _overlap(a: str, b: str) -> bool:
    """True if the dotted names are equal or one lies inside the other."""
    return f"{a}.".startswith(f"{b}.") or f"{b}.".startswith(f"{a}.")


def detail_fields(mapping: dict) -> dict:
    """The DETAIL_FIELDS that no target of the mapping uses."""
    targets = [target for spec in mapping.values() for target in targets_of(spec)]
    return {name: field_type for name, field_type in DETAIL_FIELDS.items()
            if not any(_overlap(name, target) for target in targets)}


def field_properties(fields: dict) -> dict:
    """Elasticsearch properties for {dotted name: type}."""
    props = {}
    for target, field_type in fields.items():
        _add_property(props, target, field_type, {"type": field_type})
    return props


def template_properties(mapping: dict) -> dict:
    props = field_properties({**BASE_FIELDS, **detail_fields(mapping)})
    props[TIMESTAMP] = dict(TIMESTAMP_PROPERTY)
    for spec in mapping.values():
        for target in targets_of(spec):
            if target == TIMESTAMP:
                _add_property(props, INGESTED, "date")
            else:
                _add_property(props, target, spec["type"])
    return props


def template_dynamic_templates(mapping: dict) -> list:
    """Index every subfield of each `object` target as keyword. One template
    per JSON type: OpenSearch refuses a list in match_mapping_type."""
    return [
        {f"{target}.*:{json_type}": {
            "path_match": f"{target}.*",
            "match_mapping_type": json_type,
            "mapping": OBJECT_SUBFIELD_MAPPING,
        }}
        for spec in mapping.values() if spec["type"] == "object"
        for target in targets_of(spec)
        for json_type in OBJECT_SUBFIELD_JSON_TYPES
    ]


def is_dotted_name(name) -> bool:
    return isinstance(name, str) and bool(name) and "" not in name.split(".")


def _validate(path: Path, data) -> tuple:
    if not isinstance(data, dict):
        raise MappingError(f"{path.name}: expected a mapping with 'artifact' and 'fields'")

    artifact = data.get("artifact")
    if artifact != mapping_name_from_stem(path.stem):
        raise MappingError(f"{path.name}: artifact {artifact!r} does not match file name")

    fields = data.get("fields")
    if not isinstance(fields, dict) or not fields:
        raise MappingError(f"{path.name}: 'fields' must be a non-empty mapping")

    mapping = {}
    seen_targets = set()
    for source, spec in fields.items():
        where = f"{path.name}: field {source!r}"
        if not isinstance(spec, dict):
            raise MappingError(f"{where}: expected {{target: ..., type: ...}}")
        extra = set(spec) - {"target", "type", "lowercase", "optional"}
        if extra:
            raise MappingError(f"{where}: unexpected keys {sorted(extra)}")
        target = spec.get("target")
        targets = target if isinstance(target, list) else [target]
        if not targets or not all(is_dotted_name(t) for t in targets):
            raise MappingError(f"{where}: 'target' must be a dotted field name or a list of them")
        field_type = spec.get("type")
        if field_type not in VALID_TYPES:
            raise MappingError(f"{where}: unknown type {field_type!r} (valid: {', '.join(VALID_TYPES)})")
        lowercase = spec.get("lowercase", False)
        if not isinstance(lowercase, bool):
            raise MappingError(f"{where}: 'lowercase' must be true or false")
        if lowercase and field_type not in LOWERCASE_TYPES:
            raise MappingError(f"{where}: only {' and '.join(LOWERCASE_TYPES)} fields can be lowercased")
        optional = spec.get("optional", False)
        if not isinstance(optional, bool):
            raise MappingError(f"{where}: 'optional' must be true or false")
        if TIMESTAMP in targets and field_type != "date":
            raise MappingError(f"{where}: only a date field can be written to {TIMESTAMP}")
        for t in targets:
            if t in seen_targets:
                raise MappingError(f"{where}: target '{t}' used by more than one field")
            seen_targets.add(t)
        if not is_dotted_name(source):
            raise MappingError(f"{where}: field must be a name or a dotted path")
        mapping[str(source)] = {"target": target, "type": field_type}
        if lowercase:
            mapping[str(source)]["lowercase"] = True
        if optional:
            mapping[str(source)]["optional"] = True

    try:
        template_properties(mapping)
    except MappingError as exc:
        raise MappingError(f"{path.name}: {exc}") from exc

    return artifact, mapping


def load_mappings(mappings_dir: str) -> dict:
    """Return {artifact_name: {source_field: {"target": ..., "type": ...}}}
    (plus "lowercase": True and "optional": True on fields that set them)."""
    directory = Path(mappings_dir)
    if not directory.is_dir():
        raise MappingError(f"mappings directory not found: {mappings_dir}")

    mappings = {}
    for path in sorted(directory.iterdir()):
        if path.suffix not in (".yaml", ".yml"):
            continue
        data = _read_yaml(path)
        artifact, mapping = _validate(path, data)
        if artifact in mappings:
            raise MappingError(f"{path.name}: duplicate mapping for {artifact}")
        mappings[artifact] = mapping
    return mappings


def set_dotted(doc: dict, target: str, value) -> None:
    parts = target.split(".")
    node = doc
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value


_MISSING = object()


def _lookup(row: dict, source: str):
    """row[source], or for a dotted source the value at that path in nested
    dictionaries (System.Provider.Name -> row["System"]["Provider"]["Name"])."""
    if source in row:
        return row[source]
    value = row
    for part in source.split("."):
        if not isinstance(value, dict) or part not in value:
            return _MISSING
        value = value[part]
    return value


def missing_fields(mapping: dict, rows: list) -> list:
    """The mapping's sources that no row has. A null counts as present. For a
    dotted source only its column (the first part) has to exist, because the
    keys inside a dictionary vary from row to row (e.g. Evtx's EventData)."""
    columns = {column for row in rows for column in row}
    return [source for source in mapping if source not in columns and source.split(".")[0] not in columns]


def _lowercased(value):
    if isinstance(value, str):
        return value.lower()
    if isinstance(value, list):
        return [v.lower() if isinstance(v, str) else v for v in value]
    return value


def _is_nested(value) -> bool:
    """A dictionary, or a list holding a dictionary or a list."""
    if isinstance(value, dict):
        return True
    return isinstance(value, list) and any(isinstance(v, (dict, list)) for v in value)


def _fits_long(value) -> bool:
    """False for a number (or number in a string) outside a signed 64-bit
    integer, as a corrupt record can hold (seen in a USN journal). Other
    values are left for Elasticsearch to judge."""
    try:
        return -2**63 <= int(value) < 2**63
    except OverflowError:  # infinity
        return False
    except (TypeError, ValueError):
        return True


def _indexable(value, field_type: str):
    """`value` as a field of `field_type` can hold it, or _MISSING to leave it
    out. One value Elasticsearch can't parse gets the whole row rejected."""
    if field_type == "object":
        # A non-dictionary value would clash with the object mapping.
        return value if isinstance(value, dict) else _MISSING
    if field_type in LOWERCASE_TYPES:
        # A dictionary (or a list of them) in a keyword/text field is rejected:
        # index it as its JSON text instead.
        if _is_nested(value):
            return json.dumps(value, ensure_ascii=False, default=str)
        return value
    # long, double, date, ip, boolean: "" or a dictionary can't be parsed.
    if value == "" or _is_nested(value):
        return _MISSING
    if field_type == "long":
        if isinstance(value, list):
            return [v for v in value if _fits_long(v)]
        if not _fits_long(value):
            return _MISSING
    return value


def apply_mapping(row: dict, mapping: dict, doc: dict) -> set:
    """Copy the mapped fields of `row` into `doc`; return the targets written.
    Null values are left out, as are values a field of the mapped type can't
    hold (see _indexable())."""
    written = set()
    for source, spec in mapping.items():
        value = _lookup(row, source)
        if value is _MISSING or value is None:
            continue
        value = _indexable(value, spec["type"])
        if value is _MISSING:
            continue
        if spec.get("lowercase"):
            value = _lowercased(value)
        for target in targets_of(spec):
            set_dotted(doc, target, value)
            written.add(target)
    return written


# Artifact names become file names, so keep them to dotted identifiers.
# A leading letter keeps names like "true" or "123" (YAML booleans/numbers) out.
ARTIFACT_NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)*")
# A mapping is for an artifact or for one source of a multi-source artifact,
# named as Velociraptor names its results: Artifact/Source. A source name may
# hold spaces, dots and commas (Windows.Forensics.SRUM/Network Usage,
# Generic.Collectors.SQLECmd/Windows Update Store.db), but no "/".
SOURCE_NAME_RE = r"[A-Za-z0-9](?:[A-Za-z0-9 _()\-.,]*[A-Za-z0-9_)])?"
MAPPING_NAME_RE = re.compile(ARTIFACT_NAME_RE.pattern + r"(?:/" + SOURCE_NAME_RE + r")?")
# "/" can't be in a file name: Artifact/Source is stored as Artifact@Source.yaml.
_FILE_SOURCE_SEPARATOR = "@"


def mapping_file_stem(name: str) -> str:
    return name.replace("/", _FILE_SOURCE_SEPARATOR, 1)


def mapping_name_from_stem(stem: str) -> str:
    return stem.replace(_FILE_SOURCE_SEPARATOR, "/", 1)


def artifacts_of(names) -> list:
    """The artifacts mappings are for: Artifact/Source counts as Artifact."""
    return sorted({name.split("/", 1)[0] for name in names})


DEFAULT_HEADER = (
    "# Fields of {artifact} to index. Anything not listed here is dropped.\n"
    "# Each entry: <Velociraptor field>: {{target: <dotted ECS field>, type: <ES type>}}\n"
    "# Valid types: " + ", ".join(VALID_TYPES) + "\n"
    "# Add `lowercase: true` to a keyword or text field to index its value in lower case.\n"
    "# Add `optional: true` to a field the results may not have, so it isn't reported as missing.\n"
)

_PLAIN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-]*$")
# Plain words YAML would read as booleans or null.
_YAML_SPECIAL = {"true", "false", "yes", "no", "on", "off", "null", "y", "n"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
SAMPLE_DEPTH = 4


def mapping_path(mappings_dir: str, artifact: str) -> Path:
    if not isinstance(artifact, str) or not MAPPING_NAME_RE.fullmatch(artifact):
        raise MappingError(f"invalid artifact name {artifact!r}")
    directory = Path(mappings_dir)
    stem = mapping_file_stem(artifact)
    yml = directory / f"{stem}.yml"
    yaml_path = directory / f"{stem}.yaml"
    return yml if yml.exists() and not yaml_path.exists() else yaml_path


def mapping_names(mappings_dir: str) -> list:
    directory = Path(mappings_dir)
    if not directory.is_dir():
        return []
    return sorted(mapping_name_from_stem(p.stem) for p in directory.iterdir() if p.suffix in (".yaml", ".yml"))


def read_mapping(mappings_dir: str, artifact: str) -> dict:
    """One artifact's mapping, validated exactly as load_mappings does."""
    path = mapping_path(mappings_dir, artifact)
    data = _read_yaml(path)
    return _validate(path, data)[1]


def validate_fields(artifact: str, fields: dict) -> dict:
    """Validate `fields` as if loaded from <artifact>.yaml; return the mapping."""
    return _validate(Path(f"{mapping_file_stem(artifact)}.yaml"), {"artifact": artifact, "fields": fields})[1]


def yaml_scalar(text: str) -> str:
    if _PLAIN_RE.match(text) and text.lower() not in _YAML_SPECIAL:
        return text
    return json.dumps(text, ensure_ascii=False)  # a JSON string is a valid double-quoted YAML scalar


def mapping_to_yaml(artifact: str, fields: dict, header: str | None = None) -> str:
    """The mapping file text, one flow-style line per field like the shipped files."""
    if header is None:
        header = DEFAULT_HEADER.format(artifact=artifact)
    keys = {source: yaml_scalar(source) + ":" for source in fields}
    width = max(map(len, keys.values()), default=0)
    lines = [f"artifact: {yaml_scalar(artifact)}", "fields:"]
    for source, spec in fields.items():
        target = spec["target"]
        if isinstance(target, list):
            target_text = "[" + ", ".join(yaml_scalar(t) for t in target) + "]"
        else:
            target_text = yaml_scalar(target)
        lowercase = ""
        if spec["type"] in LOWERCASE_TYPES:
            lowercase = f", lowercase: {'true' if spec.get('lowercase') else 'false'}"
        optional = ", optional: true" if spec.get("optional") else ""
        lines.append(f"  {keys[source]:<{width}} {{target: {target_text}, type: {spec['type']}{lowercase}{optional}}}")
    return header + "\n".join(lines) + "\n"


def leading_comments(text: str) -> str | None:
    """The comment lines at the top of a file's text, or None."""
    header = list(itertools.takewhile(lambda line: line.startswith("#"), text.splitlines()))
    return "\n".join(header) + "\n" if header else None


def inner_comments(text: str) -> bool:
    """True if a comment line follows the leading comment block."""
    rest = itertools.dropwhile(lambda line: line.startswith("#"), text.splitlines())
    return any(line.strip().startswith("#") for line in rest)


def existing_header(path) -> str | None:
    """The comment lines at the top of a mapping file, or None."""
    try:
        return leading_comments(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None


def has_inner_comments(path) -> bool:
    """True if a comment line follows the leading comment block; saving drops those."""
    try:
        return inner_comments(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return False


def atomic_write(path: Path, text: str, new_mode: int = 0o644) -> None:
    """Replace the file in one step, so a reader never sees half of it.
    `new_mode`: the permissions of a file that doesn't exist yet."""
    # Keep the file's permissions (mkstemp makes it 0600): the exporter may run as another user.
    mode = path.stat().st_mode & 0o777 if path.exists() else new_mode
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except BaseException:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


def save_mapping(mappings_dir: str, artifact: str, fields: dict, header: str | None = None) -> Path:
    """Validate and write <artifact>.yaml atomically; return its path. Nothing
    is written if the fields are invalid."""
    path = mapping_path(mappings_dir, artifact)
    mapping = validate_fields(artifact, fields)
    text = mapping_to_yaml(artifact, fields, header)
    try:
        loaded = _load_yaml(text)
        faithful = (loaded["artifact"] == artifact and validate_fields(artifact, loaded["fields"]) == mapping)
    except (yaml.YAMLError, TypeError, KeyError, MappingError):
        faithful = False
    if not faithful:
        raise MappingError(f"{path.name}: could not write the mapping faithfully (check the header and names)")
    atomic_write(path, text)
    return path


def delete_mapping(mappings_dir: str, artifact: str) -> None:
    try:
        mapping_path(mappings_dir, artifact).unlink()
    except FileNotFoundError:
        raise MappingError(f"no mapping file for {artifact}") from None


def type_changes(old: dict, new: dict) -> list:
    """Targets whose type differs between two mappings. Existing data streams
    only pick up such a change after a rollover."""
    old_types = {target: spec["type"] for spec in old.values() for target in targets_of(spec)}
    return sorted(target for spec in new.values() for target in targets_of(spec)
                  if target in old_types and old_types[target] != spec["type"])


def sample_fields(rows: list) -> dict:
    """{source path: first value seen} over sample rows: every column, plus
    every key of nested dictionaries as a dotted path (System.Provider.Name).
    A dictionary column itself is listed too, as a candidate for type object."""
    found = {}

    def walk(prefix: str, value, depth: int) -> None:
        if not isinstance(value, dict) or depth >= SAMPLE_DEPTH:
            return
        for key, child in value.items():
            if not isinstance(key, str) or not key:
                continue
            path = f"{prefix}.{key}" if prefix else key
            found.setdefault(path, child)
            walk(path, child, depth + 1)

    for row in rows:
        walk("", row, 0)
    return found


def suggest_type(value) -> str:
    """A reasonable Elasticsearch type for a sample value; the user can change it."""
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "long"
    if isinstance(value, float):
        return "double"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, str):
        try:
            ipaddress.ip_address(value)
            return "ip"
        except ValueError:
            pass
        if DATE_RE.match(value):
            return "date"
        if len(value) > 32 and " " in value:
            return "text"
    return "keyword"
