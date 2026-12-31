import json

import pytest

import rule_sync
from rule_sync import (DIFFERENT, KIBANA_ONLY, NOT_READY, PROBLEM, REPOSITORY_ONLY, SAME, RuleError, changes,
                       clean_rule, compare, load_folders, save_rule, to_send, use_index_patterns)


def kibana_rule(name="[VElastic] A", rule_id="r1", **more):
    """A rule as Kibana 9 returns it."""
    return {"id": "x", "rule_id": rule_id, "name": name, "description": "d", "type": "query", "language": "kuery",
            "query": "a: 1", "index": ["logs-*"], "severity": "low", "risk_score": 21, "interval": "1h",
            "from": "now-2h", "to": "now", "enabled": True, "immutable": False, "rule_source": {"type": "internal"},
            "created_by": "me@corp.example", "updated_by": "me@corp.example", "created_at": "t", "updated_at": "t",
            "revision": 3, "version": 4, "meta": {"kibana_siem_app_url": "https://10.1.2.3/"}, "actions": [],
            "exceptions_list": [], "threat": [], "setup": "", "license": "", "related_integrations": [],
            "required_fields": [{"name": "a"}], "max_signals": 100, **more}


def add_folder(root, folder, name, rule=None):
    path = root / folder
    path.mkdir(parents=True)
    (path / "README.md").write_text(f"# 1. X\n\n| Kibana rule name | `{name}` |\n")
    if rule is not None:
        (path / "rule.ndjson").write_text(json.dumps(rule) + "\n")
    return path


def only(kibana_rules, root):
    entries = compare(kibana_rules, load_folders(root))
    assert len(entries) == 1
    return entries[0]


# ---- cleaning ----

def test_only_fields_an_old_kibana_knows_are_kept():
    rule, warnings = clean_rule(kibana_rule())
    assert rule == {"rule_id": "r1", "name": "[VElastic] A", "description": "d", "type": "query", "language": "kuery",
                    "query": "a: 1", "index": ["logs-*"], "severity": "low", "risk_score": 21, "interval": "1h",
                    "from": "now-2h", "to": "now", "max_signals": 100, "enabled": False}
    assert warnings == []


def test_settings_that_are_left_out_are_named():
    _, warnings = clean_rule(kibana_rule(alert_suppression={"group_by": ["host.name"]}, actions=[{"id": "mail"}],
                                         brand_new_field="x", timestamp_override_fallback_disabled=False))
    assert warnings == ["left out: actions, alert_suppression, brand_new_field"]


def test_newer_rule_types_say_which_version_they_need():
    rule, warnings = clean_rule(kibana_rule(type="esql", language="esql"))
    assert rule["type"] == "esql" and warnings == ["rule type esql needs Elastic 8.11 or later"]
    rule, _ = clean_rule(kibana_rule(type="new_terms", new_terms_fields=["a"], history_window_start="now-7d"))
    assert rule["new_terms_fields"] == ["a"] and rule["history_window_start"] == "now-7d"


def test_private_looking_text_is_reported():
    _, warnings = clean_rule(kibana_rule(query="ip: 10.1.2.3 or ip: 127.0.0.1", note="ask bob@corp.example",
                                         tags=["WIN-AB12CD3"]))
    assert warnings == ["check before publishing, IP address: 10.1.2.3",
                        "check before publishing, e-mail address: bob@corp.example",
                        "check before publishing, computer name: WIN-AB12CD3"]


def test_a_data_view_becomes_its_index_patterns():
    rules = [kibana_rule(data_view_id="dv", index=["ignored-*"]), kibana_rule(data_view_id="dv", index=None),
             kibana_rule(data_view_id="runtime"), kibana_rule()]
    asked = []

    def data_view(view_id):
        asked.append(view_id)
        return ["logs-a*", "logs-b*"], view_id == "runtime"
    use_index_patterns(rules, data_view)
    assert asked == ["dv", "runtime"]
    cleaned = [clean_rule(rule) for rule in rules]
    assert [rule["index"] for rule, _ in cleaned] == [["logs-a*", "logs-b*"]] * 3 + [["logs-*"]]
    assert "data_view_id" not in cleaned[0][0]
    replaced = "data view saved as its index patterns: logs-a*, logs-b*"
    assert [warnings for _, warnings in cleaned] == [
        [replaced], [replaced], ["left out: data_view_runtime_fields", replaced], []]


# ---- states ----

def test_states(tmp_path):
    add_folder(tmp_path, "confirmed/01-a", "[VElastic] A", kibana_rule())
    add_folder(tmp_path, "confirmed/02-b", "[VElastic] B", kibana_rule("[VElastic] B", "r2", query="old"))
    add_folder(tmp_path, "confirmed/03-c", "[VElastic] C")
    add_folder(tmp_path, "proposed/04-d", "[VElastic] D", kibana_rule("[VElastic] D", "r4"))
    add_folder(tmp_path, "proposed/05-e", "[VElastic] E")
    rules = [kibana_rule(), kibana_rule("[VElastic] B", "r2"), kibana_rule("[VElastic] C", "r3"),
             kibana_rule("[VElastic] F", "r6"), kibana_rule("Other", "r7")]
    entries = compare(rules, load_folders(tmp_path), lambda name: name.startswith("[VElastic]"))
    assert [(e.name[-1], e.state, e.can_save) for e in entries] == [
        ("A", SAME, False), ("B", DIFFERENT, True), ("C", KIBANA_ONLY, True), ("D", REPOSITORY_ONLY, False),
        ("E", NOT_READY, False), ("F", KIBANA_ONLY, False)]
    assert entries[1].changes == ["- repository, + Kibana", "query:", '  - "old"', '  + "a: 1"']


@pytest.mark.parametrize("old, new, shown", [
    ("a: (\n *x* or\n *y*\n)", "a: (\n *x* or\n *y* or\n *evil*\n)", ["  - *y*", "  + *y* or", "  + *evil*"]),
    ("a\nb", "a \n  b", ["  only spaces or line breaks differ"]),
    ("a\nb", "a\nb\n", ["  only spaces or line breaks differ"]),
    ("a b", "a\nb", ["  only spaces or line breaks differ"]),
    (["logs-a*", "x-*"], ["logs-a*"], ['  - "x-*"']),
    (None, ["t"], ['  + "t"']),
    (5, None, ["  - 5", "  + (not set)"]),
    ({"value": 2}, {"value": 3}, ['  - {"value": 2}', '  + {"value": 3}'])])
def test_only_the_changed_lines_are_shown(old, new, shown):
    rules = [{"same": "a\nb", **({} if value is None else {"field": value})} for value in (old, new)]
    assert changes(*rules) == ["- repository, + Kibana", "field:", *shown]


def test_a_renamed_rule_is_still_found_by_its_id(tmp_path):
    add_folder(tmp_path, "confirmed/01-a", "[VElastic] A", kibana_rule())
    entry = only([kibana_rule("Renamed")], tmp_path)
    assert entry.state == DIFFERENT and "its name in Kibana is Renamed" in entry.warnings


def test_two_rules_with_one_name_are_not_guessed(tmp_path):
    add_folder(tmp_path, "confirmed/01-a", "[VElastic] A")
    entry = only([kibana_rule(), kibana_rule(rule_id="r2")], tmp_path)
    assert entry.state == PROBLEM and "several rules" in entry.problem and not entry.can_save


def test_two_folders_with_one_rule_id_are_a_problem(tmp_path):
    add_folder(tmp_path, "confirmed/01-a", "[VElastic] A", kibana_rule())
    add_folder(tmp_path, "confirmed/02-b", "[VElastic] B", kibana_rule())
    entries = compare([kibana_rule()], load_folders(tmp_path))
    assert [e.state for e in entries] == [PROBLEM, PROBLEM]


@pytest.mark.parametrize("more, message", [
    ({"data_view_id": "dv", "index": []}, "data view"), ({"type": "saved_query", "saved_id": "s"}, "query saved")])
def test_rules_that_only_work_on_this_server_are_not_saved(tmp_path, more, message):
    add_folder(tmp_path, "confirmed/01-a", "[VElastic] A")
    entry = only([kibana_rule(**more)], tmp_path)
    assert entry.state == PROBLEM and message in entry.problem and not entry.can_save


@pytest.mark.parametrize("text", ["{broken", "", '{"rule_id": "a"}\n{"rule_id": "b"}\n'])
def test_a_damaged_file_is_a_problem_and_is_not_overwritten(tmp_path, text):
    (add_folder(tmp_path, "confirmed/01-a", "[VElastic] A") / "rule.ndjson").write_text(text)
    entry = only([kibana_rule()], tmp_path)
    assert entry.state == PROBLEM and not entry.can_save


def test_a_wrong_directory_is_an_error(tmp_path):
    with pytest.raises(RuleError, match="no rule folders"):
        load_folders(tmp_path)


# ---- saving ----

def test_save_writes_one_line_that_then_compares_as_same(tmp_path):
    path = add_folder(tmp_path, "confirmed/01-a", "[VElastic] A")
    entry = only([kibana_rule()], tmp_path)
    saved = save_rule(entry)
    assert saved == path / "rule.ndjson"
    assert entry.state == SAME and not entry.can_save
    assert saved.read_text().count("\n") == 1 and json.loads(saved.read_text())["enabled"] is False
    assert only([kibana_rule()], tmp_path).state == SAME
    assert sorted(p.name for p in path.iterdir()) == ["README.md", "rule.ndjson"]


def test_a_failed_save_keeps_the_old_file(tmp_path, monkeypatch):
    path = add_folder(tmp_path, "confirmed/01-a", "[VElastic] A", kibana_rule(query="old"))
    before = (path / "rule.ndjson").read_text()
    entry = only([kibana_rule()], tmp_path)
    monkeypatch.setattr(rule_sync.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("full")))
    with pytest.raises(OSError):
        save_rule(entry)
    assert (path / "rule.ndjson").read_text() == before
    assert sorted(p.name for p in path.iterdir()) == ["README.md", "rule.ndjson"]


def test_an_export_from_kibana_itself_can_be_read(tmp_path):
    path = add_folder(tmp_path, "confirmed/01-a", "[VElastic] A")
    (path / "rule.ndjson").write_text(json.dumps(kibana_rule()) + '\n{"exported_count": 1}\n')
    assert only([kibana_rule()], tmp_path).state == SAME


# ---- sending ----

def test_a_new_rule_is_sent_switched_off(tmp_path):
    add_folder(tmp_path, "proposed/01-a", "[VElastic] A", kibana_rule())
    entry = only([], tmp_path)
    assert entry.can_send and not entry.can_save
    body = to_send(entry, [])
    assert body["enabled"] is False and body["rule_id"] == "r1" and "actions" not in body


def test_a_change_leaves_out_what_kibana_must_keep(tmp_path):
    add_folder(tmp_path, "confirmed/01-a", "[VElastic] A", kibana_rule(query="new"))
    entry = only([kibana_rule()], tmp_path)
    body = to_send(entry, [kibana_rule(actions=[{"id": "mail"}])])
    assert body["query"] == "new" and body["index"] == ["logs-*"]
    assert not {"enabled", "actions", "exceptions_list"} & body.keys()


@pytest.mark.parametrize("now, message", [
    ([], "deleted"), ([kibana_rule(query="someone else")], "changed in Kibana")])
def test_a_change_in_kibana_meanwhile_is_not_overwritten(tmp_path, now, message):
    add_folder(tmp_path, "confirmed/01-a", "[VElastic] A", kibana_rule(query="new"))
    with pytest.raises(RuleError, match=message):
        to_send(only([kibana_rule()], tmp_path), now)


@pytest.mark.parametrize("now, message", [
    (kibana_rule(), "created in Kibana"), (kibana_rule(rule_id="r9"), "another rule with this name")])
def test_a_new_rule_never_makes_a_duplicate(tmp_path, now, message):
    add_folder(tmp_path, "proposed/01-a", "[VElastic] A", kibana_rule())
    with pytest.raises(RuleError, match=message):
        to_send(only([], tmp_path), [now])


def test_a_rule_type_cannot_be_changed(tmp_path):
    add_folder(tmp_path, "confirmed/01-a", "[VElastic] A", kibana_rule(type="eql", language="eql"))
    with pytest.raises(RuleError, match="type"):
        to_send(only([kibana_rule()], tmp_path), [kibana_rule()])


def test_a_rule_on_a_data_view_keeps_it(tmp_path):
    add_folder(tmp_path, "confirmed/01-a", "[VElastic] A", kibana_rule(query="new"))
    now = kibana_rule(data_view_id="dv")  # with the view's patterns, see use_index_patterns()
    assert "index" not in to_send(only([now], tmp_path), [now])
    now = kibana_rule(data_view_id="dv", index=["other-*"])
    with pytest.raises(RuleError, match="data view"):
        to_send(only([now], tmp_path), [now])
