# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import argparse
import os
import subprocess
import sys

import pytest

import config


def parse(argv):
    parser = argparse.ArgumentParser()
    config.add_options(parser)
    return parser.parse_args(argv)


def test_defaults_when_nothing_is_given(tmp_path):
    values = config.load_settings(parse(["--settings-file", str(tmp_path / "none.yaml")]), environ={})
    assert values["poll_interval"] == 600
    assert values["hunt_prefix"] == "export_"
    assert values["es_url"] is None
    assert values["es_verify_certs"] is True


def test_file_overrides_defaults_and_flags_override_file(tmp_path):
    path = tmp_path / "velastic.yaml"
    path.write_text("es_url: https://file:9200\npoll_interval: 120\nhunt_prefix: so_\n")
    values = config.load_settings(parse(["--settings-file", str(path), "--poll-interval", "30"]), environ={})
    assert (values["es_url"], values["poll_interval"], values["hunt_prefix"]) == ("https://file:9200", 30, "so_")


def test_environment_overrides_file_for_credentials(tmp_path):
    path = tmp_path / "v.yaml"
    path.write_text("es_user: fromfile\n")
    values = config.load_settings(parse(["--settings-file", str(path)]),
                                  environ={"VELO_ES_USER": "fromenv", "VELO_ES_PASSWORD": "pw"})
    assert (values["es_user"], values["es_password"]) == ("fromenv", "pw")


def test_flag_overrides_environment(tmp_path):
    values = config.load_settings(parse(["--settings-file", str(tmp_path / "n.yaml"), "--es-user", "flag"]),
                                  environ={"VELO_ES_USER": "env"})
    assert values["es_user"] == "flag"


def test_verify_certs_flags(tmp_path):
    none = str(tmp_path / "n.yaml")
    assert config.load_settings(parse(["--settings-file", none, "--es-no-verify-certs"]),
                                environ={})["es_verify_certs"] is False
    path = tmp_path / "v.yaml"
    path.write_text("es_verify_certs: false\n")
    assert config.load_settings(parse(["--settings-file", str(path), "--es-verify-certs"]),
                                environ={})["es_verify_certs"] is True


def test_save_never_writes_the_password(tmp_path):
    path = tmp_path / "velastic.yaml"
    values = config.load_settings(parse(["--settings-file", str(path), "--es-url", "https://x:9200",
                                         "--es-password", "secret"]), environ={})
    config.save_settings(str(path), values)
    text = path.read_text()
    assert "secret" not in text and "es_password" not in text
    assert config.load_settings_file(str(path))["es_url"] == "https://x:9200"


def test_saved_file_round_trips(tmp_path):
    path = tmp_path / "v.yaml"
    values = config.load_settings(parse(["--settings-file", str(path), "--es-url", "https://x:9200",
                                         "--chunk-size", "250", "--es-no-verify-certs"]), environ={})
    config.save_settings(str(path), values)
    again = config.load_settings(parse(["--settings-file", str(path)]), environ={})
    assert again == {**values, "es_password": None}


@pytest.mark.parametrize("text, message", [
    ("es_password: x\n", "never stored"),
    ("bogus: 1\n", "unknown option 'bogus'"),
    ("poll_interval: soon\n", "poll_interval must be int"),
    ("es_verify_certs: maybe\n", "true or false"),
    ("- a\n", "expected a mapping"),
    ("a: [\n", "invalid YAML"),
])
def test_bad_settings_files_are_rejected(tmp_path, text, message):
    path = tmp_path / "v.yaml"
    path.write_text(text)
    with pytest.raises(config.SettingsError, match=message):
        config.load_settings_file(str(path))


def test_validate_reports_each_problem():
    errors = config.validate({**config.defaults(), "poll_interval": 0, "chunk_size": -1})
    assert any("Elasticsearch URL is required" in e for e in errors)
    assert any("poll_interval" in e for e in errors)
    assert any("chunk_size" in e for e in errors)


def test_validate_without_elasticsearch_skips_the_url():
    assert config.validate(config.defaults(), need_es=False) == []


def test_missing_credentials():
    assert config.missing_credentials({"es_user": "u", "es_password": None})
    assert not config.missing_credentials({"es_user": "u", "es_password": "p"})


def test_save_leaves_defaults_out(tmp_path):
    path = tmp_path / "v.yaml"
    config.save_settings(str(path), {**config.defaults(), "es_url": "https://x:9200"})
    assert config.load_settings_file(str(path)) == {"es_url": "https://x:9200"}


def test_default_paths_are_absolute():
    for name in set(config.PATH_OPTIONS) - {"es_ca_file"}:  # which has no default
        assert os.path.isabs(config.defaults()[name]), name


def test_relative_paths_in_the_file_are_relative_to_the_file(tmp_path):
    path = tmp_path / "v.yaml"
    path.write_text("state_file: data/state.json\nconfig: /abs/api.yaml\n")
    values = config.load_settings_file(str(path))
    assert values["state_file"] == str(tmp_path.resolve() / "data" / "state.json")
    assert values["config"] == "/abs/api.yaml"


def test_unreadable_settings_file_is_a_settings_error(tmp_path):
    with pytest.raises(config.SettingsError, match="cannot read"):
        config.load_settings_file(str(tmp_path))  # a directory


@pytest.mark.parametrize("timeout", [True, float("nan"), 0, -1])
def test_validate_rejects_bad_timeouts(timeout):
    errors = config.validate({**config.defaults(), "es_url": "u", "es_timeout": timeout})
    assert any("es_timeout" in e for e in errors)


def test_log_dir_defaults_next_to_the_tool_and_resolves_against_the_file(tmp_path):
    assert config.defaults()["log_dir"] == os.path.join(config.TOOL_DIR, "logs")
    path = tmp_path / "v.yaml"
    path.write_text("log_dir: mylogs\n")
    assert config.load_settings_file(str(path))["log_dir"] == str(tmp_path.resolve() / "mylogs")
    args = argparse.Namespace(settings_file=str(path), log_dir="/flag/logs")
    assert config.load_settings(args)["log_dir"] == "/flag/logs"


def test_schedules_file_is_relative_to_the_settings_file(tmp_path):
    path = tmp_path / "velastic.yaml"
    path.write_text("schedules_file: my.yaml\n")
    assert config.load_settings_file(str(path)) == {"schedules_file": str(tmp_path / "my.yaml")}


def test_sensitive_data_is_off_unless_asked_for():
    assert config.defaults()["allow_sensitive"] is False


def test_auto_stop_is_on_and_can_be_turned_off(tmp_path):
    import argparse
    parser = argparse.ArgumentParser()
    config.add_options(parser)
    path = tmp_path / "velastic.yaml"
    args = ["--settings-file", str(path)]
    assert config.load_settings(parser.parse_args(args))["auto_stop"] is True
    assert config.load_settings(parser.parse_args(args + ["--no-auto-stop"]))["auto_stop"] is False
    path.write_text("auto_stop: false\n")
    assert config.load_settings(parser.parse_args(args))["auto_stop"] is False


def vopen(code: str, **env) -> str:
    """Output of a snippet run as vopen."""
    script = f"import product; product.select(product.VOPEN)\nimport argparse, config\n{code}"
    done = subprocess.run([sys.executable, "-c", script], cwd=config.TOOL_DIR, env={**os.environ, **env},
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def test_vopen_ignores_the_elasticsearch_login():
    out = vopen("v = config.merge_settings(argparse.Namespace(), {}); print(v['es_user'], v['es_password'])",
                VELO_ES_USER="elastic", VELO_ES_PASSWORD="secret", VELO_OS_USER="vopen", VELO_OS_PASSWORD="other")
    assert out == "vopen other"


def test_vopen_options_say_indexer_and_have_no_kibana(tmp_path):
    path = tmp_path / "vopen.yaml"
    path.write_text("indexer_url: https://w:9200\n")
    out = vopen(f"print(sorted(o.flag for o in config.OPTIONS)); print(config.load_settings_file({str(path)!r}));"
                f"config.save_settings({str(path)!r}, {{**config.defaults(), 'es_url': 'https://x:9200'}})")
    assert "--indexer-url" in out and "--indexer-ca-file" in out
    assert "--es-" not in out and "kibana" not in out and "rules" not in out
    assert "'es_url': 'https://w:9200'" in out
    assert "indexer_url: https://x:9200" in path.read_text()


def test_new_velastic_file_names():
    names = {k: os.path.basename(v) for k, v in config.defaults().items() if k.endswith("_file") and v}
    assert names == {"state_file": "velastic-state.json", "schedules_file": "velastic-schedules.yaml",
                     "presets_file": "velastic-presets.yaml"}
