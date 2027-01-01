# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import datetime
from pathlib import Path

import pytest

import presets
from hunt_entries import EntriesError
from mappings import artifacts_of, mapping_names
from presets import find_preset, list_presets, parse_preset, read_entries, spec_for, to_entry, write_entries
from velociraptor import HuntSpec

EVTX = "Windows.EventLogs.Evtx"
TOOL = Path(presets.__file__).parent


def entry(**changes):
    return {"name": "Persistence sweep", "artifacts": [EVTX, "A.B"], **changes}


def test_defaults_and_round_trip():
    preset = parse_preset(entry())
    assert (preset.cpu_limit, preset.expires_seconds, preset.os) == (75, 3600, "")
    full = parse_preset(entry(parameters={EVTX: {"StartDate": "{now-12h}"}}, include_labels=["lab"],
                              exclude_labels=["dc"], cpu_limit=20, expires="2h"))
    assert parse_preset(to_entry(full)) == full
    assert parse_preset(to_entry(preset)) == preset


@pytest.mark.parametrize("changes, message", [
    ({"name": ""}, "name"), ({"name": " x"}, "name"), ({"name": "x "}, "name"), ({"name": "a/b"}, "name"),
    ({"name": 5}, "name"),
    ({"artifacts": []}, "at least one artifact"), ({"artifacts": "A.B"}, "list of names"),
    ({"cpu_limit": 0}, "cpu_limit"), ({"cpu_limit": 101}, "cpu_limit"), ({"cpu_limit": "75"}, "cpu_limit"),
    ({"cpu_limit": True}, "cpu_limit"), ({"cpu_limit": 7.5}, "cpu_limit"),
    ({"cpu": 5}, "unknown key cpu"), ({"expires": "10"}, "expires"), ({"expires": "0m"}, "at least 60"),
    ({"os": "windows", "include_labels": ["lab"]}, "not both"), ({"os": "beos"}, "unknown os"),
    ({"parameters": {EVTX: {"StartDate": {"now-12h": None}}}}, "quotes"),
    ({"parameters": {EVTX: {"StartDate": "{now-12x}"}}}, "placeholder"),
])
def test_invalid_presets_say_what_is_wrong(changes, message):
    with pytest.raises(ValueError, match=message):
        parse_preset(entry(**changes))


def test_spec_counts_dates_from_the_launch_and_carries_the_prefix():
    preset = parse_preset(entry(parameters={EVTX: {"StartDate": "{now-12h}", "X": "1"}}, os="windows", cpu_limit=30))
    at = datetime.datetime(2026, 12, 31, 14, 30)
    start = (at.astimezone(datetime.timezone.utc) - datetime.timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert spec_for(preset, at, "export_") == HuntSpec(
        "export_preset_Persistence sweep_2026-12-31_1430", [EVTX, "A.B"], {EVTX: {"StartDate": start, "X": "1"}},
        "windows", [], [], 3600, 30)


def test_a_target_replaces_the_whole_target_of_the_preset():
    preset = parse_preset(entry(os="windows"))
    spec = spec_for(preset, datetime.datetime(2026, 1, 1), "export_", ("", ["lab"], ["dc"]))
    assert (spec.os, spec.include_labels, spec.exclude_labels) == ("", ["lab"], ["dc"])
    assert preset.os == "windows"


def test_find_preset(tmp_path):
    path = str(tmp_path / "presets.yaml")
    write_entries(path, [entry(), entry(name="bad", cpu_limit=0), entry(cpu_limit=1)])
    assert find_preset(path, "Persistence sweep").cpu_limit == 75  # the first of two with the same name
    with pytest.raises(ValueError, match="preset bad: cpu_limit"):
        find_preset(path, "bad")
    with pytest.raises(ValueError, match="no preset 'x'.*Persistence sweep"):
        find_preset(path, "x")
    with pytest.raises(ValueError, match="none.yaml: no presets"):
        find_preset(str(tmp_path / "none.yaml"), "x")


def test_list_presets(tmp_path):
    path = tmp_path / "presets.yaml"
    assert list_presets(str(path)) == (f"no presets in {path}", True)
    write_entries(str(path), [entry(os="windows")])
    text, ok = list_presets(str(path))
    assert ok and text == f"Persistence sweep: windows, CPU limit 75 %, {EVTX}, A.B"
    write_entries(str(path), [entry(), entry()])
    text, ok = list_presets(str(path))
    assert not ok and "INVALID: another preset has the same name" in text
    path.write_text("presets: [")
    assert not list_presets(str(path))[1]


def test_another_file_is_not_taken_for_presets(tmp_path):
    path = tmp_path / "presets.yaml"
    path.write_text("schedules: []\n")
    with pytest.raises(EntriesError, match="one key, presets"):
        read_entries(str(path))


def test_the_example_file_is_valid_and_its_artifacts_are_mapped():
    checked = presets.check_entries(read_entries(str(TOOL / "presets.example.yaml")))
    assert [(label, error) for label, _preset, error in checked] == [("Persistence", "")]
    assert set(checked[0][1].artifacts) <= set(artifacts_of(mapping_names(str(TOOL / "mappings" / "elasticsearch"))))
