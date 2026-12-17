# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import datetime

import pytest

from normalize import normalize_row_full

PSLIST_MAPPING = {
    "Pid": {"target": "process.pid", "type": "long"},
    "Name": {"target": "process.name", "type": "keyword"},
    "CommandLine": {"target": "process.command_line", "type": "keyword"},
    "Ppid": {"target": "process.parent.pid", "type": "long"},
}


def test_normalize_adds_base_timestamp_and_host():
    ts = 1700000000
    row = {"Timestamp": ts, "ClientId": "C.abc123", "Hostname": "WIN-01"}
    doc = normalize_row_full(row, "Windows.System.Pslist", PSLIST_MAPPING, "H.111")

    expected_ts = datetime.datetime.utcfromtimestamp(ts).isoformat() + "Z"
    assert doc["@timestamp"] == expected_ts
    assert doc["host"] == {"id": "C.abc123", "name": "WIN-01"}


def test_normalize_indexes_only_mapped_fields():
    row = {
        "Pid": 4321,
        "Name": "svchost.exe",
        "CommandLine": "svchost.exe -k netsvcs",
        "Ppid": 4,
        "Exe": "C:\\Windows\\System32\\svchost.exe",
        "IP": "10.0.0.5",
    }
    doc = normalize_row_full(row, "Windows.System.Pslist", PSLIST_MAPPING, "H.111")

    assert doc["process"] == {
        "pid": 4321,
        "name": "svchost.exe",
        "command_line": "svchost.exe -k netsvcs",
        "parent": {"pid": 4},
    }
    assert doc["velociraptor"] == {"hunt_id": "H.111"}
    assert "source" not in doc
    assert set(doc) == {"@timestamp", "event", "process", "velociraptor"}


def test_normalize_handles_missing_optional_fields():
    doc = normalize_row_full({"Pid": 4321}, "Windows.System.Pslist", PSLIST_MAPPING, "H.111")

    assert doc["process"] == {"pid": 4321}


def test_normalize_sets_event_dataset_from_artifact():
    doc = normalize_row_full({"Pid": 1}, "Linux.Sys.Pslist", PSLIST_MAPPING, "H.111")

    assert doc["event"] == {"dataset": "velociraptor.linux_sys_pslist"}


def test_normalize_uses_mapped_event_time_and_keeps_export_time_in_event_ingested():
    mapping = {"TimeCreated": {"target": "@timestamp", "type": "date"}}

    doc = normalize_row_full({"TimeCreated": "2026-11-10T17:17:50Z"}, "Windows.EventLogs.Evtx", mapping, "H.1")

    assert doc["@timestamp"] == "2026-11-10T17:17:50Z"
    assert doc["event"]["ingested"].endswith("Z")
    assert doc["event"]["dataset"] == "velociraptor.windows_eventlogs_evtx"


def test_normalize_falls_back_to_export_time_without_event_ingested():
    mapping = {"TimeCreated": {"target": "@timestamp", "type": "date"}}

    doc = normalize_row_full({}, "Windows.EventLogs.Evtx", mapping, "H.1")

    assert doc["@timestamp"].endswith("Z")
    assert "ingested" not in doc["event"]


def test_normalize_turns_a_numeric_mapped_timestamp_into_iso():
    # @timestamp is mapped without epoch_second (it breaks EQL sequences), so
    # a number would be read as milliseconds: convert epoch seconds here.
    mapping = {"Created": {"target": "@timestamp", "type": "date"}}

    doc = normalize_row_full({"Created": 1700000000}, "Windows.Forensics.Prefetch", mapping, "H.1")

    assert doc["@timestamp"] == "2023-11-14T22:13:20Z"


@pytest.mark.parametrize("value", [None, "", "  ", "not a date", "1700000000", [1], {"a": 1}, 10 ** 20,
                                   "0001-01-01T00:00:00Z", "1970-01-01T00:00:00Z", 0, True])
def test_normalize_keeps_the_base_timestamp_when_the_event_time_is_unusable(value):
    # A data stream rejects a document with a missing or unparsable @timestamp.
    mapping = {"Created": {"target": "@timestamp", "type": "date"}}
    ts = 1700000000

    doc = normalize_row_full({"Created": value, "Timestamp": ts}, "A.B", mapping, "H.1")

    assert doc["@timestamp"] == "2023-11-14T22:13:20Z"
    assert "ingested" not in doc["event"]


@pytest.mark.parametrize("value, expected", [
    ("2026-12-15 10:30:00", "2026-12-15T10:30:00Z"),
    ("2026-12-15T10:30:00.123456Z", "2026-12-15T10:30:00.123456Z"),
    ("2026-12-15T12:30:00+02:00", "2026-12-15T10:30:00Z"),
    ("2026-12-15", "2026-12-15T00:00:00Z"),
])
def test_normalize_writes_the_event_time_as_strict_iso_utc(value, expected):
    mapping = {"Created": {"target": "@timestamp", "type": "date"}}

    doc = normalize_row_full({"Created": value}, "A.B", mapping, "H.1")

    assert doc["@timestamp"] == expected
    assert doc["event"]["ingested"].endswith("Z")
