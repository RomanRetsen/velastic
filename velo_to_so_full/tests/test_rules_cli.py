import json

import pytest

import rules_cli
import cli as velastic_cli
from kibana import KibanaError, KibanaUnreachable
from tests.test_rule_sync import add_folder, kibana_rule


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Runs the CLI against rules held in a list, in place of a Kibana."""
    root = tmp_path / "rules"
    add_folder(root, "confirmed/01-a", "[VElastic] A")
    add_folder(root, "confirmed/02-b", "[VElastic] B", kibana_rule("[VElastic] B", "r2", query="old"))

    class FakeKibana:
        rules = [kibana_rule(), kibana_rule("[VElastic] B", "r2")]
        sent = []

        def __init__(self, url, user, password, verify_certs):
            assert (url, user, password) == ("https://so.example/kibana", "u", "pw")

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            pass

        def find_rules(self):
            return self.rules

        def data_view(self, view_id):
            return ["logs-view*"], False

        def create_rule(self, rule):
            self.sent.append(("create", rule))
            return {**kibana_rule(), **rule}

        def change_rule(self, rule):
            self.sent.append(("change", rule))
            old = next(r for r in self.rules if r["rule_id"] == rule["rule_id"])
            return {**old, **rule}

    add_folder(root, "proposed/03-c", "[VElastic] C", kibana_rule("[VElastic] C", "r3"))
    add_folder(root, "proposed/04-d", "[VElastic] D", kibana_rule("[VElastic] D", "r4"))
    monkeypatch.setattr(rules_cli, "Kibana", FakeKibana)
    monkeypatch.setattr(velastic_cli, "load_api_config", lambda path: pytest.fail("Velociraptor isn't needed"))

    def run(*argv):
        velastic_cli.main([*argv, "--rules-dir", str(root), "--es-url", "https://so.example:9200", "--es-user", "u",
                           "--es-password", "pw", "--settings-file", str(tmp_path / "none.yaml"),
                           "--lock-file", str(tmp_path / "velastic.lock"), "--log-dir", str(tmp_path / "logs")])
    run.kibana = FakeKibana
    run.a = root / "confirmed/01-a/rule.ndjson"
    run.b = root / "confirmed/02-b/rule.ndjson"
    return run


def answer(monkeypatch, text):
    monkeypatch.setattr(rules_cli.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda question: text)


def test_list_shows_states_and_changes_and_writes_nothing(run, capsys):
    run("--rules-list")
    out = capsys.readouterr().out
    assert "only in Kibana          [VElastic] A  confirmed/01-a" in out
    assert "different               [VElastic] B  confirmed/02-b" in out and '- "old"' in out
    assert not run.a.exists()


def test_export_saves_new_files_and_skips_different_ones(run, capsys):
    run("--rules-export", "--yes")
    assert json.loads(run.a.read_text())["query"] == "a: 1"
    assert json.loads(run.b.read_text())["query"] == "old"
    assert "1 rule(s) differ and are skipped" in capsys.readouterr().out


def test_a_rule_on_a_data_view_is_saved_with_its_patterns(run, monkeypatch, capsys):
    monkeypatch.setattr(run.kibana, "rules", [kibana_rule(data_view_id="dv", index=None)])
    run("--rules-export", "--yes", "--rule", "1")
    assert json.loads(run.a.read_text())["index"] == ["logs-view*"]
    run("--rules-list", "--rule", "1")
    assert "same" in capsys.readouterr().out.splitlines()[-2]


def test_overwrite_replaces_different_files(run):
    run("--rules-export", "--rules-overwrite", "--yes")
    assert json.loads(run.b.read_text())["query"] == "a: 1"


def test_match_limits_the_export(run):
    run("--rules-export", "--rules-overwrite", "--yes", "--rules-match", "B$")
    assert not run.a.exists() and json.loads(run.b.read_text())["query"] == "a: 1"


@pytest.mark.parametrize("rule", ["1", "01", "[VElastic] A", "A"])
def test_one_rule_by_number_or_name(run, capsys, rule):
    run("--rules-export", "--rules-overwrite", "--yes", "--rule", rule)
    assert run.a.exists() and json.loads(run.b.read_text())["query"] == "old"
    assert "[VElastic] B" not in capsys.readouterr().out


def test_several_rules_by_number(run):
    run("--rules-export", "--rules-overwrite", "--yes", "--rule", "1", "--rule", "2")
    assert run.a.exists() and json.loads(run.b.read_text())["query"] == "a: 1"


@pytest.mark.parametrize("rule, message", [("9", "no rule folder with number 9"), ("Typo", "[VElastic] Typo")])
def test_an_unknown_rule_is_an_error(run, capsys, rule, message):
    with pytest.raises(SystemExit) as info:
        run("--rules-export", "--yes", "--rule", "1", "--rule", rule)
    assert info.value.code == 1 and message in capsys.readouterr().err and not run.a.exists()


@pytest.mark.parametrize("text, written", [("y", True), ("", False), ("n", False)])
def test_export_asks_first(run, monkeypatch, text, written):
    answer(monkeypatch, text)
    run("--rules-export")
    assert run.a.exists() is written


def test_without_a_terminal_nothing_is_written(run, monkeypatch, capsys):
    monkeypatch.setattr(rules_cli.sys.stdin, "isatty", lambda: False, raising=False)
    with pytest.raises(SystemExit) as info:
        run("--rules-export")
    assert info.value.code == 1 and "add --yes" in capsys.readouterr().err and not run.a.exists()


def test_a_problem_with_one_rule_saves_the_others_and_exits_1(run):
    run.b.write_text("{broken")
    with pytest.raises(SystemExit) as info:
        run("--rules-export", "--yes")
    assert info.value.code == 1 and run.a.exists() and run.b.read_text() == "{broken"


def test_a_kibana_error_is_one_line(run, monkeypatch, capsys):
    def down(self):
        raise KibanaError("cannot connect to https://so.example: refused")
    monkeypatch.setattr(run.kibana, "find_rules", down)
    with pytest.raises(SystemExit) as info:
        run("--rules-list")
    err = capsys.readouterr().err
    assert info.value.code == 1 and "cannot connect to https://so.example" in err and "Traceback" not in err


@pytest.mark.parametrize("argv", [
    ("--rules-list", "--rules-match", "("), ("--rules-list", "--yes"), ("--rules-list", "--rules-overwrite"),
    ("--rules-list", "--rules-export"), ("--list-schedules", "--rules-match", "x"),
    ("--list-schedules", "--rule", "1"), ("--rules-list", "--rule", "1", "--rules-match", "x")])
def test_wrong_options_are_usage_errors(run, argv):
    with pytest.raises(SystemExit) as info:
        run(*argv)
    assert info.value.code == 2


# ---- import ----

def sent(run):
    return [(what, rule["name"][-1]) for what, rule in run.kibana.sent]


def test_import_creates_new_rules_and_skips_different_ones(run, capsys):
    run("--rules-import", "--yes")
    assert sent(run) == [("create", "C"), ("create", "D")]
    assert all(rule["enabled"] is False for _, rule in run.kibana.sent)
    out = capsys.readouterr().out
    assert "1 rule(s) differ and are skipped; --rules-overwrite replaces Kibana's version" in out
    assert "created in Kibana, switched off: [VElastic] C" in out and not run.a.exists()


def test_import_one_rule_and_overwrite(run):
    run("--rules-import", "--yes", "--rule", "3")
    run("--rules-import", "--yes", "--rule", "2", "--rules-overwrite")
    assert sent(run) == [("create", "C"), ("change", "B")] and run.kibana.sent[1][1]["query"] == "old"


@pytest.mark.parametrize("text, count", [("y", 3), ("", 0)])
def test_import_asks_first(run, monkeypatch, text, count):
    asked = []
    answer(monkeypatch, text)
    monkeypatch.setattr("builtins.input", lambda question: asked.append(question) or text)
    run("--rules-import", "--rules-overwrite")
    assert asked == ["In Kibana: create 2 rule(s), switched off and change 1 existing rule(s)? [y/N] "]
    assert len(run.kibana.sent) == count


def test_a_refused_rule_does_not_stop_the_others(run, monkeypatch, capsys):
    real = run.kibana.create_rule

    def create(self, rule):
        if rule["name"].endswith("C"):
            raise KibanaError("Kibana answered 400: unknown type")
        return real(self, rule)
    monkeypatch.setattr(run.kibana, "create_rule", create)
    with pytest.raises(SystemExit) as info:
        run("--rules-import", "--yes")
    assert info.value.code == 1 and sent(run) == [("create", "D")]
    assert "[VElastic] C: Kibana answered 400: unknown type" in capsys.readouterr().err


def test_after_no_answer_nothing_more_is_sent(run, monkeypatch, capsys):
    def create(self, rule):
        raise KibanaUnreachable("cannot connect to https://so.example: timed out")
    monkeypatch.setattr(run.kibana, "create_rule", create)
    with pytest.raises(SystemExit):
        run("--rules-import", "--yes")
    err = capsys.readouterr().err
    assert "[VElastic] C: cannot connect" in err and "may or may not" in err and "[VElastic] D: not sent" in err


def test_a_setting_that_kibana_keeps_is_reported(run, monkeypatch, capsys):
    monkeypatch.setattr(run.kibana, "rules", [kibana_rule("[VElastic] B", "r2", timestamp_override="event.ingested")])
    with pytest.raises(SystemExit):
        run("--rules-import", "--yes", "--rules-overwrite", "--rule", "2")
    assert sent(run) == [("change", "B")]
    assert "still differs" in (err := capsys.readouterr().err) and "timestamp_override" in err
