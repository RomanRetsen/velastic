# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Mapping-driven ECS normalization: every document gets a small baseline
(@timestamp, host.id/host.name, event.dataset, velociraptor.hunt_id), the
host's IP and OS and the flow ID when known, plus only the fields listed in the
artifact's mapping file (see mappings.py), each renamed to its ECS target.
Fields not in the mapping are dropped."""
import datetime

from bulk_index import event_dataset
from mappings import TIMESTAMP, apply_mapping, set_dotted


def _utc_now() -> str:
    """Current UTC time as ISO 8601 with a "Z", e.g. 2026-12-15T10:30:00.123456Z."""
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None).isoformat() + "Z"


def _first(row: dict, *keys: str):
    for key in keys:
        if key in row:
            return row[key]
    return None


def _iso_from_epoch(seconds) -> str:
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).replace(tzinfo=None).isoformat() + "Z"


def _base_doc(row: dict, artifact: str, hunt_id: str) -> dict:
    doc = {
        "event": {"dataset": event_dataset(artifact)},
        "velociraptor": {"hunt_id": hunt_id},
    }

    timestamp = _first(row, "Timestamp", "timestamp", "_ts")
    if isinstance(timestamp, (int, float)):
        doc["@timestamp"] = _iso_from_epoch(timestamp)
    else:
        doc["@timestamp"] = _utc_now()

    client_id = _first(row, "ClientId", "client_id")
    hostname = _first(row, "Hostname", "hostname", "Fqdn", "fqdn")
    if client_id or hostname:
        host = {}
        if client_id:
            host["id"] = client_id
        if hostname:
            host["name"] = hostname
        doc["host"] = host

    return doc


# Velociraptor writes an unset time as Go's zero time (0001-01-01T00:00:00Z) or
# as epoch 0; such a value is no event time.
_FIRST_EVENT_TIME = datetime.datetime(1970, 1, 2)


def _event_time(value):
    """The mapped event time as an ISO 8601 UTC string @timestamp accepts, or
    None when it can't be read or is unset. @timestamp has no epoch_second
    format (see mappings.TIMESTAMP_PROPERTY), so a number of seconds is
    converted here, and a date string is rewritten strictly ("2026-12-15
    10:30:00" isn't accepted)."""
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            parsed = datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=value)
        elif isinstance(value, str) and value.strip():
            text = value.strip()
            if text[-1] in "Zz":
                # fromisoformat() only accepts a "Z" suffix from Python 3.11.
                text = text[:-1] + "+00:00"
            parsed = datetime.datetime.fromisoformat(text)
            if parsed.tzinfo is not None:
                parsed = parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        else:
            return None
    except (ValueError, OverflowError, OSError):
        return None
    if parsed < _FIRST_EVENT_TIME:
        return None
    return parsed.isoformat() + "Z"


def normalize_row_full(row: dict, artifact: str, mapping: dict, hunt_id: str, hosts: dict | None = None,
                       details=()) -> dict:
    """`hosts` is what velociraptor.host_details() returned; `details` names
    the fields to add (mappings.detail_fields())."""
    doc = _base_doc(row, artifact, hunt_id)
    client_id = _first(row, "ClientId", "client_id")
    known = {**(hosts or {}).get(client_id, {}), "velociraptor.flow_id": _first(row, "FlowId", "flow_id")}
    for name in details:
        if known.get(name):
            set_dotted(doc, name, known[name])
    base_timestamp = doc["@timestamp"]
    if TIMESTAMP in apply_mapping(row, mapping, doc):
        event_time = _event_time(doc["@timestamp"])
        if event_time is None:
            # A data stream rejects a document whose @timestamp is missing or
            # unparsable: keep the base timestamp instead.
            doc["@timestamp"] = base_timestamp
        else:
            # The event's own time replaced @timestamp; keep when it was exported.
            doc["@timestamp"] = event_time
            doc["event"]["ingested"] = _utc_now()
    return doc
