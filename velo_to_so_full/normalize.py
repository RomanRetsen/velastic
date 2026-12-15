# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Mapping-driven ECS normalization: every document gets a small baseline
(@timestamp, host.id/host.name, event.dataset, velociraptor.hunt_id) plus only the fields listed in the artifact's
mapping file (see mappings.py), each renamed to its ECS target. Fields not in
the mapping are dropped."""
import datetime

from es_index import event_dataset
from mappings import TIMESTAMP, apply_mapping



def _utc_now() -> str:
    """Current UTC time as ISO 8601 with a "Z", e.g. 2026-12-15T10:30:00.123456Z."""
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None).isoformat() + "Z"

def _first(row: dict, *keys: str):
    for key in keys:
        if key in row:
            return row[key]
    return None


def _iso_from_epoch(seconds) -> str:
    return datetime.datetime.utcfromtimestamp(seconds).isoformat() + "Z"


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


def normalize_row_full(row: dict, artifact: str, mapping: dict, hunt_id: str) -> dict:
    doc = _base_doc(row, artifact, hunt_id)
    if TIMESTAMP in apply_mapping(row, mapping, doc):
        # The event's own time replaced @timestamp; keep when it was exported.
        doc["event"]["ingested"] = _utc_now()
        # @timestamp has no epoch_second format (see mappings.TIMESTAMP_PROPERTY),
        # so Elasticsearch would read a number as milliseconds.
        value = doc["@timestamp"]
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            doc["@timestamp"] = _iso_from_epoch(value)
    return doc
