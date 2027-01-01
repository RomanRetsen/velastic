# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
from pathlib import Path

import pytest

from mappings import (
    MAPPING_NAME_RE,
    MappingError,
    apply_mapping,
    delete_mapping,
    existing_header,
    has_inner_comments,
    load_mappings,
    mapping_names,
    mapping_to_yaml,
    missing_fields,
    read_mapping,
    sample_fields,
    save_mapping,
    suggest_type,
    template_properties,
    type_changes,
    validate_fields,
)

REPO_MAPPINGS_DIR = Path(__file__).parent.parent / "mappings" / "elasticsearch"

PSLIST_YAML = """\
artifact: Windows.System.Pslist
fields:
  Pid:         {target: process.pid,          type: long}
  PPid:        {target: process.parent.pid,   type: long}
  Name:        {target: process.name,         type: keyword}
  CommandLine: {target: process.command_line, type: keyword}
"""


def _write(dir_path, name, text):
    (dir_path / name).write_text(text)


def test_load_mappings_keys_by_artifact_name(tmp_path):
    _write(tmp_path, "Windows.System.Pslist.yaml", PSLIST_YAML)

    mappings = load_mappings(str(tmp_path))

    assert list(mappings) == ["Windows.System.Pslist"]
    assert mappings["Windows.System.Pslist"]["Pid"] == {"target": "process.pid", "type": "long"}


def test_load_mappings_accepts_yml_extension_and_ignores_other_files(tmp_path):
    _write(tmp_path, "Windows.System.Pslist.yml", PSLIST_YAML)
    _write(tmp_path, "README.txt", "not a mapping")

    assert list(load_mappings(str(tmp_path))) == ["Windows.System.Pslist"]


def test_load_mappings_empty_dir_returns_no_mappings(tmp_path):
    assert load_mappings(str(tmp_path)) == {}


def test_load_mappings_missing_dir_raises(tmp_path):
    with pytest.raises(MappingError, match="not found"):
        load_mappings(str(tmp_path / "nope"))


def test_load_mappings_rejects_artifact_not_matching_file_name(tmp_path):
    _write(tmp_path, "Windows.System.Other.yaml", PSLIST_YAML)

    with pytest.raises(MappingError, match="does not match file name"):
        load_mappings(str(tmp_path))


def test_load_mappings_rejects_unknown_type(tmp_path):
    _write(tmp_path, "A.B.yaml", "artifact: A.B\nfields:\n  X: {target: x, type: string}\n")

    with pytest.raises(MappingError, match="unknown type 'string'"):
        load_mappings(str(tmp_path))


def test_load_mappings_rejects_missing_target(tmp_path):
    _write(tmp_path, "A.B.yaml", "artifact: A.B\nfields:\n  X: {type: keyword}\n")

    with pytest.raises(MappingError, match="target"):
        load_mappings(str(tmp_path))


def test_load_mappings_rejects_unexpected_field_keys(tmp_path):
    _write(tmp_path, "A.B.yaml", "artifact: A.B\nfields:\n  X: {target: x, type: keyword, tpye: long}\n")

    with pytest.raises(MappingError, match="unexpected keys"):
        load_mappings(str(tmp_path))


def test_load_mappings_rejects_empty_fields(tmp_path):
    _write(tmp_path, "A.B.yaml", "artifact: A.B\nfields: {}\n")

    with pytest.raises(MappingError, match="fields"):
        load_mappings(str(tmp_path))


def test_load_mappings_rejects_invalid_yaml(tmp_path):
    _write(tmp_path, "A.B.yaml", "artifact: [unclosed\n")

    with pytest.raises(MappingError, match="A.B.yaml"):
        load_mappings(str(tmp_path))


def test_a_file_that_is_not_utf8_is_a_mapping_error(tmp_path):
    path = tmp_path / "A.B.yaml"
    path.write_bytes(b"# caf\xe9\nartifact: A.B\nfields:\n  X: {target: x, type: keyword}\n")

    with pytest.raises(MappingError, match="A.B.yaml: cannot read"):
        load_mappings(str(tmp_path))
    with pytest.raises(MappingError, match="A.B.yaml: cannot read"):
        read_mapping(str(tmp_path), "A.B")
    # The mapping editor asks for these right after showing the error above.
    assert existing_header(path) is None
    assert has_inner_comments(path) is False


def test_load_mappings_rejects_duplicate_targets(tmp_path):
    _write(tmp_path, "A.B.yaml",
           "artifact: A.B\nfields:\n  X: {target: a.b, type: keyword}\n  Y: {target: a.b, type: keyword}\n")

    with pytest.raises(MappingError, match="more than one field"):
        load_mappings(str(tmp_path))


def test_load_mappings_rejects_conflicting_object_and_leaf_targets(tmp_path):
    _write(tmp_path, "A.B.yaml",
           "artifact: A.B\nfields:\n  X: {target: process, type: keyword}\n  Y: {target: process.pid, type: long}\n")

    with pytest.raises(MappingError, match="conflicts"):
        load_mappings(str(tmp_path))


def test_load_mappings_rejects_targets_conflicting_with_base_fields(tmp_path):
    _write(tmp_path, "A.B.yaml", "artifact: A.B\nfields:\n  X: {target: host, type: keyword}\n")

    with pytest.raises(MappingError, match="conflicts"):
        load_mappings(str(tmp_path))


def test_apply_mapping_copies_only_listed_fields_to_dotted_targets():
    mapping = {
        "Pid": {"target": "process.pid", "type": "long"},
        "PPid": {"target": "process.parent.pid", "type": "long"},
    }
    doc = {}
    apply_mapping({"Pid": 10, "PPid": 4, "Secret": "drop me"}, mapping, doc)

    assert doc == {"process": {"pid": 10, "parent": {"pid": 4}}}


def test_apply_mapping_skips_fields_missing_from_row():
    mapping = {
        "Pid": {"target": "process.pid", "type": "long"},
        "Name": {"target": "process.name", "type": "keyword"},
    }
    doc = {}
    apply_mapping({"Pid": 10}, mapping, doc)

    assert doc == {"process": {"pid": 10}}


def test_missing_fields_lists_sources_whose_column_is_in_no_row():
    mapping = {name: {"target": f"t.{i}", "type": "keyword"}
               for i, name in enumerate(["Pid", "Null", "Second", "Gone", "Data.Rare", "Old.Key", "a.b"])}
    rows = [{"Pid": 1, "Null": None, "Data": {"Other": 1}, "a.b": 1, "Extra": 1}, {"Pid": 2, "Second": 2}]

    # Null counts as present, and so does a nested key whose column exists.
    assert missing_fields(mapping, rows) == ["Gone", "Old.Key"]


def test_template_properties_nests_targets_and_includes_base_fields():
    mapping = {
        "Pid": {"target": "process.pid", "type": "long"},
        "Started": {"target": "process.start", "type": "date"},
    }
    props = template_properties(mapping)

    # No custom format on @timestamp: with epoch_second in it, EQL sequences
    # find nothing (Elasticsearch 9.0.8).
    assert props["@timestamp"] == {"type": "date"}
    assert props["host"]["properties"]["name"] == {"type": "keyword"}
    assert props["event"]["properties"]["dataset"] == {"type": "keyword"}
    assert props["process"]["properties"]["pid"] == {"type": "long"}
    assert props["process"]["properties"]["start"]["type"] == "date"
    assert "epoch_second" in props["process"]["properties"]["start"]["format"]


def test_template_keyword_fields_ignore_values_too_long_to_index():
    # A keyword term over 32,766 bytes would get the whole row rejected.
    props = template_properties({"Name": {"target": "process.name", "type": "keyword"}})

    assert props["process"]["properties"]["name"] == {"type": "keyword", "ignore_above": 8191}
    assert 8191 * 4 <= 32766


def test_apply_mapping_indexes_nested_values_of_keyword_and_text_fields_as_json():
    mapping = {
        "Info": {"target": "a.info", "type": "keyword"},
        "Items": {"target": "a.items", "type": "text"},
        "Tags": {"target": "a.tags", "type": "keyword"},
    }
    doc = {}
    apply_mapping({"Info": {"b": 1, "c": "ü"}, "Items": [{"x": 1}], "Tags": ["p", "q"]}, mapping, doc)

    assert doc == {"a": {"info": '{"b": 1, "c": "ü"}', "items": '[{"x": 1}]', "tags": ["p", "q"]}}


def test_apply_mapping_lowercases_the_json_of_a_nested_value():
    mapping = {"Info": {"target": "a.info", "type": "keyword", "lowercase": True}}
    doc = {}
    apply_mapping({"Info": {"Name": "CMD.EXE"}}, mapping, doc)

    assert doc == {"a": {"info": '{"name": "cmd.exe"}'}}


@pytest.mark.parametrize("field_type", ["long", "double", "date", "ip", "boolean"])
@pytest.mark.parametrize("value", ["", None, {"a": 1}, [{"a": 1}]])
def test_apply_mapping_leaves_out_values_a_typed_field_cannot_parse(field_type, value):
    mapping = {"X": {"target": "a.x", "type": field_type}}
    doc = {}

    assert apply_mapping({"X": value}, mapping, doc) == set()
    assert doc == {}


def test_apply_mapping_leaves_out_null_values():
    mapping = {"X": {"target": "@timestamp", "type": "date"}, "Y": {"target": "a.y", "type": "keyword"}}
    doc = {}

    assert apply_mapping({"X": None, "Y": None}, mapping, doc) == set()
    assert doc == {}


def test_apply_mapping_keeps_empty_strings_of_keyword_fields():
    mapping = {"Y": {"target": "a.y", "type": "keyword"}}
    doc = {}
    apply_mapping({"Y": ""}, mapping, doc)

    assert doc == {"a": {"y": ""}}


def test_shipped_mappings_dir_is_valid():
    mappings = load_mappings(str(REPO_MAPPINGS_DIR))
    assert {"Windows.System.Pslist", "Linux.Sys.Pslist",
            "Windows.Applications.Firefox.History"} <= set(mappings)


def test_load_mappings_rejects_target_overwriting_event_dataset(tmp_path):
    _write(tmp_path, "A.B.yaml", "artifact: A.B\nfields:\n  X: {target: event.dataset, type: keyword}\n")

    with pytest.raises(MappingError, match="conflicts"):
        load_mappings(str(tmp_path))


EVTX_YAML = """\
artifact: Windows.EventLogs.Evtx
fields:
  TimeCreated:          {target: "@timestamp",                     type: date}
  EventID:              {target: [winlog.event_id, event.code],    type: keyword}
  System.Provider.Name: {target: winlog.provider_name,             type: keyword}
  System.Keywords:      {target: winlog.keywords,                  type: keyword}
  EventData:            {target: winlog.event_data,                type: object}
"""

EVTX_4624_ROW = {
    "TimeCreated": "2026-11-10T17:17:50Z",
    "EventID": 4624,
    "System": {
        "Provider": {"Name": "Microsoft-Windows-Security-Auditing"},
        "EventID": {"Value": 4624},
        "Keywords": 9232379236109516800,
    },
    "EventData": {"TargetUserName": "SYSTEM", "TargetLogonId": 999, "LogonType": 0},
}


def _evtx_mapping(tmp_path):
    _write(tmp_path, "Windows.EventLogs.Evtx.yaml", EVTX_YAML)
    return load_mappings(str(tmp_path))["Windows.EventLogs.Evtx"]


def test_apply_mapping_reads_dotted_paths_writes_lists_and_copies_objects(tmp_path):
    doc = {}
    written = apply_mapping(EVTX_4624_ROW, _evtx_mapping(tmp_path), doc)

    assert doc["@timestamp"] == "2026-11-10T17:17:50Z"
    assert doc["winlog"]["event_id"] == 4624
    assert doc["event"]["code"] == 4624
    assert doc["winlog"]["provider_name"] == "Microsoft-Windows-Security-Auditing"
    assert doc["winlog"]["keywords"] == 9232379236109516800
    assert doc["winlog"]["event_data"] == EVTX_4624_ROW["EventData"]
    assert "@timestamp" in written


def test_apply_mapping_skips_missing_paths_and_non_dictionary_objects(tmp_path):
    doc = {}
    apply_mapping({"EventID": 1102, "System": {"Provider": "odd"}, "EventData": None},
                  _evtx_mapping(tmp_path), doc)

    assert doc == {"winlog": {"event_id": 1102}, "event": {"code": 1102}}


def test_template_maps_object_subfields_as_keyword_and_adds_event_ingested(tmp_path):
    from mappings import template_dynamic_templates

    mapping = _evtx_mapping(tmp_path)
    props = template_properties(mapping)
    assert props["winlog"]["properties"]["event_data"] == {"type": "object"}
    assert props["event"]["properties"]["ingested"]["type"] == "date"
    assert props["event"]["properties"]["code"]["type"] == "keyword"
    assert template_dynamic_templates(mapping) == [{f"winlog.event_data.*:{json_type}": {
        "path_match": "winlog.event_data.*",
        "match_mapping_type": json_type,
        "mapping": {"type": "keyword", "ignore_above": 1024},
    }} for json_type in ("string", "long", "double", "boolean", "date")]


def test_load_mappings_rejects_non_date_timestamp(tmp_path):
    _write(tmp_path, "A.B.yaml", 'artifact: A.B\nfields:\n  T: {target: "@timestamp", type: keyword}\n')

    with pytest.raises(MappingError, match="only a date field"):
        load_mappings(str(tmp_path))


def test_load_mappings_rejects_target_repeated_across_lists(tmp_path):
    _write(tmp_path, "A.B.yaml", "artifact: A.B\nfields:\n"
           "  X: {target: [a.x, a.y], type: keyword}\n  Y: {target: a.y, type: keyword}\n")

    with pytest.raises(MappingError, match="more than one field"):
        load_mappings(str(tmp_path))


EDITOR_FIELDS = {
    "Pid": {"target": "process.pid", "type": "long"},
    "System.TimeCreated.SystemTime": {"target": ["@timestamp", "winlog.time_created"], "type": "date"},
    "EventData": {"target": "winlog.event_data", "type": "object"},
}


def test_save_mapping_writes_a_loadable_file(tmp_path):
    path = save_mapping(str(tmp_path), "Windows.Test.Thing", EDITOR_FIELDS)
    assert path.name == "Windows.Test.Thing.yaml"
    assert load_mappings(str(tmp_path))["Windows.Test.Thing"] == validate_fields("Windows.Test.Thing", EDITOR_FIELDS)


def test_mapping_to_yaml_quotes_only_when_needed():
    text = mapping_to_yaml("A.B", EDITOR_FIELDS)
    assert "  Pid:" in text and '"@timestamp"' in text and "artifact: A.B" in text


def test_save_mapping_keeps_an_existing_header(tmp_path):
    (tmp_path / "A.B.yaml").write_text("# my notes\n# more\nartifact: A.B\nfields:\n  X: {target: x, type: keyword}\n")
    save_mapping(str(tmp_path), "A.B", {"Y": {"target": "y", "type": "keyword"}},
                 header=existing_header(tmp_path / "A.B.yaml"))
    assert (tmp_path / "A.B.yaml").read_text().startswith("# my notes\n# more\nartifact: A.B\n")


def test_save_mapping_rejects_invalid_fields_and_writes_nothing(tmp_path):
    with pytest.raises(MappingError, match="unknown type"):
        save_mapping(str(tmp_path), "A.B", {"X": {"target": "x", "type": "nope"}})
    assert not (tmp_path / "A.B.yaml").exists()


@pytest.mark.parametrize("name", ["../evil", "A B", "", "a/../b", "A/", "A/ x", "A/b/c", "A/b\n",
                                  "A/.b", "A/b.", "A/b,"])
def test_save_mapping_rejects_unsafe_artifact_names(tmp_path, name):
    with pytest.raises(MappingError, match="artifact name"):
        save_mapping(str(tmp_path), name, {"X": {"target": "x", "type": "keyword"}})


def test_read_and_list_and_delete_mappings(tmp_path):
    save_mapping(str(tmp_path), "A.B", {"X": {"target": "x", "type": "keyword"}})
    assert mapping_names(str(tmp_path)) == ["A.B"]
    assert read_mapping(str(tmp_path), "A.B") == {"X": {"target": "x", "type": "keyword"}}
    delete_mapping(str(tmp_path), "A.B")
    assert mapping_names(str(tmp_path)) == []


def test_mapping_names_of_missing_directory(tmp_path):
    assert mapping_names(str(tmp_path / "nope")) == []


def test_type_changes_lists_retyped_targets():
    old = {"X": {"target": "x", "type": "keyword"}, "Y": {"target": "y", "type": "long"}}
    new = {"X": {"target": "x", "type": "text"}, "Y": {"target": "y", "type": "long"},
           "Z": {"target": "z", "type": "ip"}}
    assert type_changes(old, new) == ["x"]


def test_sample_fields_flattens_nested_dicts():
    rows = [{"Pid": 4, "System": {"Provider": {"Name": "Sec"}, "EventID": 4624}}, {"Extra": "e"}]
    assert sample_fields(rows) == {
        "Pid": 4,
        "System": {"Provider": {"Name": "Sec"}, "EventID": 4624},
        "System.Provider": {"Name": "Sec"},
        "System.Provider.Name": "Sec",
        "System.EventID": 4624,
        "Extra": "e",
    }


@pytest.mark.parametrize("value, expected", [
    (True, "boolean"), (3, "long"), (2.5, "double"), ({"a": 1}, "object"), ("10.0.0.1", "ip"),
    ("2026-11-29T10:00:00Z", "date"), ("svchost.exe", "keyword"),
    ("C:\\Windows\\system32\\svchost.exe -k netsvcs -p", "text"), (None, "keyword"), ([1], "keyword"),
])
def test_suggest_type(value, expected):
    assert suggest_type(value) == expected


@pytest.mark.parametrize("name", ["123", "1.5", "A.B\n", ".A"])
def test_save_mapping_rejects_names_that_are_not_artifact_names(tmp_path, name):
    with pytest.raises(MappingError, match="artifact name"):
        save_mapping(str(tmp_path), name, {"X": {"target": "x", "type": "keyword"}})


@pytest.mark.parametrize("name", ["true", "null", "Yes"])
def test_names_yaml_would_misread_are_quoted_and_load_back(tmp_path, name):
    save_mapping(str(tmp_path), name, {"X": {"target": "x", "type": "keyword"}})
    assert list(load_mappings(str(tmp_path))) == [name]


def test_save_mapping_rejects_a_header_that_is_not_comments(tmp_path):
    with pytest.raises(MappingError, match="faithfully"):
        save_mapping(str(tmp_path), "A.B", {"X": {"target": "x", "type": "keyword"}}, header="oops: [\n")
    assert not (tmp_path / "A.B.yaml").exists()


def test_save_mapping_keeps_file_permissions(tmp_path):
    import os
    path = save_mapping(str(tmp_path), "A.B", {"X": {"target": "x", "type": "keyword"}})
    assert path.stat().st_mode & 0o777 == 0o644
    os.chmod(path, 0o640)
    save_mapping(str(tmp_path), "A.B", {"Y": {"target": "y", "type": "keyword"}})
    assert path.stat().st_mode & 0o777 == 0o640


def test_save_mapping_handles_non_ascii_names(tmp_path):
    save_mapping(str(tmp_path), "A.B", {"Ключ 😀": {"target": "x", "type": "keyword"}})
    assert "Ключ 😀" in load_mappings(str(tmp_path))["A.B"]


def test_delete_missing_mapping_is_a_mapping_error(tmp_path):
    with pytest.raises(MappingError, match="no mapping file"):
        delete_mapping(str(tmp_path), "A.B")


def test_has_inner_comments(tmp_path):
    from mappings import has_inner_comments
    plain = tmp_path / "a.yaml"
    plain.write_text("# header\nartifact: A.B\nfields:\n  Pid: {target: process.pid, type: long}\n")
    inner = tmp_path / "b.yaml"
    inner.write_text("# header\nartifact: A.B\nfields:\n  # the pid\n  Pid: {target: process.pid, type: long}\n")
    assert not has_inner_comments(plain)
    assert has_inner_comments(inner)
    assert not has_inner_comments(tmp_path / "missing.yaml")


def test_lowercase_lowercases_strings_and_string_lists(tmp_path):
    _write(tmp_path, "A.B.yaml", """
artifact: A.B
fields:
  Name:  {target: process.name, type: keyword, lowercase: true}
  Files: {target: files, type: keyword, lowercase: true}
  Path:  {target: file.path, type: keyword}
""")
    mapping = load_mappings(str(tmp_path))["A.B"]
    doc = {}
    apply_mapping({"Name": "CMD.EXE", "Files": ["C:\\X.DLL", None], "Path": "C:\\Keep"}, mapping, doc)
    assert doc == {"process": {"name": "cmd.exe"}, "files": ["c:\\x.dll", None], "file": {"path": "C:\\Keep"}}


@pytest.mark.parametrize("spec, message", [
    ("{target: n, type: long, lowercase: true}", "only keyword and text"),
    ("{target: n, type: keyword, lowercase: yes please}", "true or false"),
])
def test_load_mappings_rejects_invalid_lowercase(tmp_path, spec, message):
    _write(tmp_path, "A.B.yaml", f"artifact: A.B\nfields:\n  N: {spec}\n")
    with pytest.raises(MappingError, match=message):
        load_mappings(str(tmp_path))


def test_lowercase_survives_save_and_load(tmp_path):
    fields = {"Name": {"target": "process.name", "type": "keyword", "lowercase": True},
              "Pid": {"target": "process.pid", "type": "long"}}
    save_mapping(str(tmp_path), "A.B", fields)
    assert "lowercase: true" in (tmp_path / "A.B.yaml").read_text()
    assert read_mapping(str(tmp_path), "A.B") == fields


# ---- multi-source artifacts: one mapping per source, named Artifact/Source ----

SRUM_NET = "Windows.Forensics.SRUM/Network Usage"
SRUM_NET_YAML = """\
artifact: Windows.Forensics.SRUM/Network Usage
fields:
  BytesSent: {target: srum.bytes_sent, type: long}
"""


def test_load_mappings_keys_a_source_file_by_its_full_name(tmp_path):
    _write(tmp_path, "Windows.Forensics.SRUM@Network Usage.yaml", SRUM_NET_YAML)

    mappings = load_mappings(str(tmp_path))

    assert mappings == {SRUM_NET: {"BytesSent": {"target": "srum.bytes_sent", "type": "long"}}}


def test_load_mappings_rejects_a_source_file_whose_name_does_not_match(tmp_path):
    _write(tmp_path, "Windows.Forensics.SRUM@Execution Stats.yaml", SRUM_NET_YAML)

    with pytest.raises(MappingError, match="does not match file name"):
        load_mappings(str(tmp_path))


def test_source_mapping_save_list_read_and_delete(tmp_path):
    path = save_mapping(str(tmp_path), SRUM_NET, {"BytesSent": {"target": "srum.bytes_sent", "type": "long"}})

    assert path.name == "Windows.Forensics.SRUM@Network Usage.yaml"
    assert 'artifact: "Windows.Forensics.SRUM/Network Usage"' in path.read_text()
    assert mapping_names(str(tmp_path)) == [SRUM_NET]
    assert read_mapping(str(tmp_path), SRUM_NET) == {"BytesSent": {"target": "srum.bytes_sent", "type": "long"}}
    assert list(load_mappings(str(tmp_path))) == [SRUM_NET]
    delete_mapping(str(tmp_path), SRUM_NET)
    assert mapping_names(str(tmp_path)) == []


@pytest.mark.parametrize("name", ["Generic.Client.Info/BasicInformation",
                                  "Windows.Forensics.SRUM/Application Resource Usage",
                                  "A.B/Source-1 (x)",
                                  # Real source names with dots and commas.
                                  "Exchange.Linux.Detection.BruteForce/btmp.logs",
                                  "Generic.Collectors.SQLECmd/Windows Update Store.db",
                                  "Generic.Collectors.SQLECmd/Order payment type and amount, ordered",
                                  "Exchange.MacOS.Forensics.KnockKnock/Dir. Services Plugins"])
def test_mapping_name_accepts_artifact_and_source(name):
    assert MAPPING_NAME_RE.fullmatch(name)


def test_source_name_with_dots_round_trips_through_its_file(tmp_path):
    name = "Generic.Collectors.SQLECmd/Windows Update Store.db"
    path = save_mapping(str(tmp_path), name, {"X": {"target": "x", "type": "keyword"}})
    assert path.name == "Generic.Collectors.SQLECmd@Windows Update Store.db.yaml"
    assert mapping_names(str(tmp_path)) == [name]
    assert name in load_mappings(str(tmp_path))


def test_artifacts_of_mapping_names_drops_sources_and_duplicates():
    from mappings import artifacts_of

    assert artifacts_of(["W.SRUM/Network Usage", "A.B", "W.SRUM/Execution Stats"]) == ["A.B", "W.SRUM"]


def test_numbers_too_large_for_a_long_are_left_out():
    mapping = {"n": {"target": "n", "type": "long"}}

    def indexed(value):
        doc = {}
        apply_mapping({"n": value}, mapping, doc)
        return doc.get("n")

    assert indexed(14627691589708103744) is None  # from a corrupt USN record
    assert indexed("14627691589708103744") is None
    assert indexed(float("inf")) is None
    assert indexed([1, 2**63]) == [1]
    for value in (2**63 - 1, -2**63, 0, "12", 1.5, True):
        assert indexed(value) == value


def test_optional_is_loaded_and_kept_when_saving(tmp_path):
    fields = {"A": {"target": "t.a", "type": "object", "optional": True}, "B": {"target": "t.b", "type": "long"}}
    save_mapping(str(tmp_path), "Some.Artifact", fields)
    assert load_mappings(str(tmp_path))["Some.Artifact"] == fields


def test_optional_must_be_a_boolean():
    with pytest.raises(MappingError, match="'optional' must be true or false"):
        validate_fields("Some.Artifact", {"A": {"target": "t.a", "type": "long", "optional": "maybe"}})


def test_detail_fields_are_typed_unless_the_mapping_uses_them():
    from mappings import detail_fields, template_properties
    host = template_properties({})["host"]["properties"]
    assert host["ip"] == {"type": "ip"}
    assert host["os"]["properties"] == {"type": {"type": "keyword"}, "name": {"type": "keyword"}}

    # The same field, or one around it, is the mapping's own.
    mapping = {"a": {"target": ["host.ip", "x.y"], "type": "keyword"}, "b": {"target": "host.os", "type": "object"}}
    assert set(detail_fields(mapping)) == {"velociraptor.flow_id"}
    assert template_properties(mapping)["host"]["properties"]["os"] == {"type": "object"}
