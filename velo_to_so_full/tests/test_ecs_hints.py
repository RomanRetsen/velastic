# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import pytest

from ecs_hints import (DEFAULT_HINTS_PATH, Hint, HintsError, hints_to_yaml, load_hints, load_hints_or_none, parse_hints,
                       save_text, suggest)
from mappings import validate_fields

TEXT = """# head
hints:
  - {field: Name, artifact: "*Pslist*", target: process.name, type: keyword}
  - {field: OSPath, target: file.path, type: keyword}
  - {field: Command Line, target: process.command_line, type: keyword}
  - {field: Hash.MD5, target: file.hash.md5, type: keyword}
  - {field: Hash.MD5, artifact: "*pslist*", target: process.hash.md5, type: keyword}
  - {field: ClientIP, target: source.ip, type: ip}
"""


@pytest.mark.parametrize("name, source, value, expected", [
    ("Linux.Sys.Pslist", "Name", "x", ("process.name", "keyword")),
    ("Windows.Other", "Name", "x", None),                      # only known for process lists
    ("Windows.Other", "os_path", "/x", ("file.path", "keyword")),
    ("Windows.Other", "commandline", "x", ("process.command_line", "keyword")),
    ("Windows.Other", "Hash.MD5", "x", ("file.hash.md5", "keyword")),
    ("Windows.System.Pslist", "Hash.MD5", "x", ("process.hash.md5", "keyword")),  # the pattern wins
    ("Windows.Other", "MD5", "x", None),                       # part of a path is not enough
    ("Windows.Other", "Details.OSPath", "x", None),
    ("Windows.Other", "ClientIP", "10.0.0.1", ("source.ip", "ip")),
    ("Windows.Other", "ClientIP", "host-7", None),             # the value doesn't fit the type
    ("Windows.Other", "ClientIP", None, ("source.ip", "ip")),
    ("Windows.Other", "ClientIP", "", ("source.ip", "ip")),
])
def test_suggest(name, source, value, expected):
    assert suggest(parse_hints(TEXT), name, source, value) == expected


@pytest.mark.parametrize("entry, message", [
    ("{field: A, target: x}", "type"),
    ("{field: A, target: x..y, type: keyword}", "target"),
    ("{field: A, target: x, type: string}", "unknown type"),
    ("{field: A, target: x, type: keyword, extra: 1}", "extra"),
    ("{field: '', target: x, type: keyword}", "field"),
    ("{field: A, target: '@timestamp', type: keyword}", "date"),
    ("{field: A, artifact: 3, target: x, type: keyword}", "artifact"),
    ("oops", "expected"),
])
def test_bad_entries_are_rejected_with_their_line(entry, message):
    with pytest.raises(HintsError, match=message) as error:
        parse_hints(f"hints:\n  - {{field: Ok, target: ok, type: keyword}}\n  - {entry}\n")
    assert "line 3" in str(error.value)


def test_duplicates_and_bad_yaml_are_rejected():
    with pytest.raises(HintsError, match="line 3.*twice"):
        parse_hints("hints:\n  - {field: os_path, target: a, type: keyword}\n"
                    "  - {field: OSPath, target: b, type: keyword}\n")
    with pytest.raises(HintsError, match="line 2"):
        parse_hints("hints:\n  - {field: [}\n")
    with pytest.raises(HintsError, match="hints"):
        parse_hints("other: 1\n")


def test_an_empty_list_is_valid():
    assert parse_hints("hints:\n") == [] == parse_hints("hints: []\n") == parse_hints(hints_to_yaml([]))


def test_round_trip_and_save(tmp_path):
    hints = parse_hints(TEXT) + [Hint("yes", "a.b", "boolean"), Hint("a: b", "a.c", "text", "x[y]*")]
    path = tmp_path / "ecs_hints.yaml"
    save_text(str(path), hints_to_yaml(hints, "# head\n"))
    assert load_hints(str(path)) == hints and path.read_text().startswith("# head\nhints:\n")
    before = path.read_text()
    with pytest.raises(HintsError):
        save_text(str(path), "hints: [oops]\n")
    assert path.read_text() == before


def test_a_missing_or_broken_file_only_means_no_hints(tmp_path, capsys):
    assert load_hints_or_none(str(tmp_path / "none.yaml")) == []
    (tmp_path / "bad.yaml").write_text("hints: [oops]\n")
    assert load_hints_or_none(str(tmp_path / "bad.yaml")) == []
    assert capsys.readouterr().err.count("no ECS suggestions") == 2


def test_the_shipped_hints_are_valid():
    hints = load_hints(DEFAULT_HINTS_PATH)
    assert len(hints) > 80
    for hint in hints:
        validate_fields("Some.Artifact", {"x": {"target": hint.target, "type": hint.type}})
    assert suggest(hints, "Windows.System.Pslist", "Name", "x") == ("process.name", "keyword")
    assert suggest(hints, "Custom.Unknown", "Name", "x") is None
