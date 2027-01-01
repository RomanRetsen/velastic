# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import pytest

import cli as velastic_cli
from instance_lock import acquire
from velociraptor import HuntSpec


def parse(argv):
    return velastic_cli.build_parser().parse_args(argv)


def files(tmp_path):
    return ["--settings-file", str(tmp_path / "none.yaml"), "--lock-file", str(tmp_path / "velastic.lock"),
            "--log-dir", str(tmp_path / "logs"), "--schedules-file", str(tmp_path / "schedules.yaml"),
            "--presets-file", str(tmp_path / "presets.yaml")]


def test_hunt_spec_from_args():
    spec = velastic_cli.hunt_spec_from_args(parse([
        "--launch", "--launch-artifacts", "A.B, C.D", "--launch-param", "X=1",
        "--launch-include-labels", "lab", "--launch-exclude-labels", "dc", "--launch-expires", "600"]), "export_")
    assert spec == HuntSpec(description="export_cli_hunt", artifacts=["A.B", "C.D"],
                            parameters={"A.B": {"X": "1"}, "C.D": {"X": "1"}},
                            include_labels=["lab"], exclude_labels=["dc"], expires_seconds=600)


def test_hunt_spec_needs_artifacts():
    with pytest.raises(ValueError, match="--launch-artifacts"):
        velastic_cli.hunt_spec_from_args(parse(["--launch"]), "export_")


def test_launch_with_an_os_and_labels_is_a_usage_error(tmp_path, capsys):
    with pytest.raises(SystemExit) as info:
        velastic_cli.main(["--launch", "--launch-artifacts", "A.B", "--launch-os", "windows",
                           "--launch-exclude-labels", "dc"] + files(tmp_path))
    assert info.value.code == 2
    assert "OS or by labels, not both" in capsys.readouterr().err


def test_main_requires_a_mode(capsys):
    with pytest.raises(SystemExit) as info:
        velastic_cli.main([])
    assert info.value.code == 2
    assert "--hunt" in capsys.readouterr().err


def test_main_requires_es_url_for_export(tmp_path, capsys):
    with pytest.raises(SystemExit) as info:
        velastic_cli.main(["--watch"] + files(tmp_path))
    assert info.value.code == 2
    assert "Elasticsearch URL is required" in capsys.readouterr().err


def test_main_refuses_to_run_while_another_instance_holds_the_lock(tmp_path, capsys):
    held = acquire(str(tmp_path / "velastic.lock"), "gui")
    try:
        with pytest.raises(SystemExit) as info:
            velastic_cli.main(["--watch", "--es-url", "https://x:9200", "--es-user", "u",
                               "--es-password", "p"] + files(tmp_path))
    finally:
        held.release()
    assert info.value.code == 2
    assert "already running" in capsys.readouterr().err


def test_main_launch_does_not_need_elasticsearch(tmp_path, monkeypatch, capsys):
    launched = []
    monkeypatch.setattr(velastic_cli, "load_api_config", lambda path: {"path": path})
    monkeypatch.setattr(velastic_cli, "launch_hunt", lambda cfg, spec: launched.append(spec) or "H.NEW")

    velastic_cli.main(["--launch", "--launch-artifacts", "A.B"] + files(tmp_path))

    assert launched[0].artifacts == ["A.B"]
    out, err = capsys.readouterr()
    assert out == "H.NEW\n" and "launched hunt H.NEW" in err


def test_main_launch_warns_about_sensitive_data_on_stderr_only(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(velastic_cli, "load_api_config", lambda path: {})
    monkeypatch.setattr(velastic_cli, "launch_hunt", lambda cfg, spec: "H.NEW")

    velastic_cli.main(["--launch", "--launch-artifacts", "Linux.Ssh.PrivateKeys"] + files(tmp_path))

    out, err = capsys.readouterr()
    assert out == "H.NEW\n"
    assert "LOG: launched H.NEW, which holds sensitive data: Linux.Ssh.PrivateKeys" in err


def test_main_hunt_exports_and_records(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(velastic_cli, "load_api_config", lambda path: {})
    monkeypatch.setattr(velastic_cli, "make_es_client", lambda *a, **k: "es")
    monkeypatch.setattr(velastic_cli, "es_info", lambda es, timeout: "so 8.14.3")
    monkeypatch.setattr(velastic_cli, "export_and_record",
                        lambda velo, es, state_path, hunt_id, mappings, settings:
                        calls.append((hunt_id, state_path, settings.chunk_size)))

    velastic_cli.main(["--hunt", "H.ABC", "--es-url", "https://x:9200", "--es-user", "u", "--es-password", "p",
                       "--chunk-size", "7", "--state-file", str(tmp_path / "s.json")] + files(tmp_path))

    assert calls == [("H.ABC", str(tmp_path / "s.json"), 7)]


@pytest.mark.parametrize("mode", [["--hunt", "H.ABC"], ["--watch"]])
def test_rejected_elasticsearch_login_stops_at_startup(tmp_path, monkeypatch, capsys, mode):
    def rejected(es, timeout):
        assert timeout == 10  # one quick attempt, not the export's long timeout and retries
        raise RuntimeError("AuthenticationException(401, 'security_exception')")

    monkeypatch.setattr(velastic_cli, "load_api_config", lambda path: {})
    monkeypatch.setattr(velastic_cli, "make_es_client", lambda *a, **k: "es")
    monkeypatch.setattr(velastic_cli, "es_info", rejected)
    monkeypatch.setattr(velastic_cli, "export_and_record", lambda *a, **k: pytest.fail("exported"))
    monkeypatch.setattr(velastic_cli, "watch", lambda *a, **k: pytest.fail("watched"))

    with pytest.raises(SystemExit) as info:
        velastic_cli.main(mode + ["--es-url", "https://x:9200", "--es-user", "u", "--es-password", "wrong"]
                          + files(tmp_path))
    assert info.value.code == 1
    err = capsys.readouterr().err
    assert "cannot connect to Elasticsearch at https://x:9200" in err and "401" in err
    assert "wrong" not in err


def test_bad_launch_spec_is_a_usage_error(tmp_path, capsys):
    with pytest.raises(SystemExit) as info:
        velastic_cli.main(["--launch", "--launch-artifacts", "A.B", "--launch-expires", "10"] + files(tmp_path))
    assert info.value.code == 2 and "at least 60" in capsys.readouterr().err


def test_runtime_failure_is_one_line_and_releases_the_lock(tmp_path, monkeypatch, capsys):
    def down(path):
        raise ConnectionError("tunnel down")

    monkeypatch.setattr(velastic_cli, "load_api_config", down)
    with pytest.raises(SystemExit) as info:
        velastic_cli.main(["--launch", "--launch-artifacts", "A.B"] + files(tmp_path))
    assert info.value.code == 1
    err = capsys.readouterr().err
    assert "LOG: ConnectionError: tunnel down" in err and "Traceback" not in err
    acquire(str(tmp_path / "velastic.lock"), "test").release()  # the lock was released


def test_watch_survives_a_failed_poll(monkeypatch, tmp_path, capsys):
    polls = []

    def flaky_poll(*args, **kwargs):
        polls.append(1)
        if len(polls) == 1:
            raise ConnectionError("server unreachable")
        raise KeyboardInterrupt  # ends the test's loop

    monkeypatch.setattr(velastic_cli, "poll_once", flaky_poll)
    monkeypatch.setattr(velastic_cli.time, "sleep", lambda s: None)
    values = {"state_file": str(tmp_path / "s.json"), "hunt_prefix": "export_", "max_attempts": 3,
              "poll_interval": 1, "mappings_dir": str(tmp_path)}
    with pytest.raises(KeyboardInterrupt):
        velastic_cli.watch({}, "es", values, {}, None)
    assert len(polls) == 2
    assert "poll failed, will retry next poll: ConnectionError: server unreachable" in capsys.readouterr().err


def test_the_cli_saves_its_log_and_detaches_on_exit(tmp_path):
    import logging.handlers
    from velastic_log import log
    with pytest.raises(SystemExit):  # the API config doesn't exist (load_api_config raises SystemExit)
        velastic_cli.main(["--hunt", "H.ABC", "--es-url", "https://x:9200", "--es-user", "u",
                           "--es-password", "p", "--config", str(tmp_path / "missing.yaml")] + files(tmp_path))
    assert (tmp_path / "logs" / "velastic.log").exists()  # created when file logging is set up
    assert (tmp_path / "logs" / "hunts").is_dir()
    assert not any(isinstance(h, logging.handlers.RotatingFileHandler) for h in log.handlers)


def test_a_failed_hunt_export_is_saved_in_the_hunt_log(tmp_path, monkeypatch, capsys):
    def failing(*args, **kwargs):
        raise SystemExit("failed to prepare index template/mapping for A.B: boom")  # doesn't name the hunt

    monkeypatch.setattr(velastic_cli, "load_api_config", lambda path: {})
    monkeypatch.setattr(velastic_cli, "make_es_client", lambda *a, **k: "es")
    monkeypatch.setattr(velastic_cli, "es_info", lambda *a, **k: "ok")
    monkeypatch.setattr(velastic_cli, "export_and_record", failing)
    with pytest.raises(SystemExit) as info:
        velastic_cli.main(["--hunt", "H.ABC", "--es-url", "https://x:9200", "--es-user", "u",
                           "--es-password", "p"] + files(tmp_path))
    assert info.value.code == 1
    assert "LOG: failed to prepare index template/mapping for A.B: boom" in capsys.readouterr().err
    for name in ("hunts/H.ABC.log", "velastic.log"):
        assert "failed to prepare index template/mapping for A.B: boom" in (tmp_path / "logs" / name).read_text()


def test_the_launch_line_is_saved_in_the_hunt_log(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(velastic_cli, "load_api_config", lambda path: {})
    monkeypatch.setattr(velastic_cli, "launch_hunt", lambda cfg, spec: "H.NEW")
    velastic_cli.main(["--launch", "--launch-artifacts", "A.B"] + files(tmp_path))
    out, err = capsys.readouterr()
    assert out == "H.NEW\n" and err == "launched hunt H.NEW (export_cli_hunt)\n"  # printed once
    assert "launched hunt H.NEW (export_cli_hunt)" in (tmp_path / "logs" / "hunts" / "H.NEW.log").read_text()


HOURLY = ("schedules:\n- {name: ps, cron: '0 * * * *', artifacts: [A.B]}\n")


def test_watch_launches_between_polls_without_moving_the_next_poll(tmp_path, monkeypatch):
    import datetime
    from types import SimpleNamespace
    from schedule import ScheduleBook, Scheduler
    (tmp_path / "schedules.yaml").write_text(HOURLY)
    start, elapsed, events = datetime.datetime(2026, 12, 28, 10, 55), [0.0], []

    def poll(*args):
        events.append(("poll", elapsed[0]))
        if len(events) == 3:
            raise KeyboardInterrupt

    def sleep(seconds):
        assert seconds > 0
        elapsed[0] += seconds

    monkeypatch.setattr(velastic_cli, "poll_once", poll)
    monkeypatch.setattr(velastic_cli, "time", SimpleNamespace(monotonic=lambda: elapsed[0], sleep=sleep))
    monkeypatch.setattr(velastic_cli, "run_schedule", lambda cfg, schedule, scheduled, prefix, state, **_k:
                        events.append((schedule.name, elapsed[0])))
    scheduler = Scheduler(ScheduleBook(str(tmp_path / "schedules.yaml")),
                          lambda: start + datetime.timedelta(seconds=elapsed[0]))
    values = {"state_file": str(tmp_path / "state.json"), "hunt_prefix": "export_", "allow_sensitive": False,
              "max_attempts": 3,
              "poll_interval": 600, "mappings_dir": str(tmp_path)}
    with pytest.raises(KeyboardInterrupt):
        velastic_cli.watch({}, "es", values, {}, None, scheduler)
    assert events == [("poll", 0.0), ("ps", 300.0), ("poll", 600.0)]


def test_a_failed_scheduled_launch_is_logged(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace
    monkeypatch.setattr(velastic_cli, "run_schedule", lambda *a, **_k: (_ for _ in ()).throw(RuntimeError("refused")))
    scheduler = SimpleNamespace(due=lambda: [(SimpleNamespace(name="ps"), None)],
                                book=SimpleNamespace(path=str(tmp_path / "s.yaml"), remind=lambda: None))
    velastic_cli.launch_due({}, {"hunt_prefix": "export_", "allow_sensitive": False}, scheduler)
    assert "schedule ps: launch failed: RuntimeError: refused" in capsys.readouterr().err


@pytest.mark.parametrize("text, code", [(HOURLY, 0), (HOURLY + "- {name: b}\n", 1), ("schedules: [", 1)])
def test_list_schedules_needs_no_server_or_lock(tmp_path, capsys, text, code):
    (tmp_path / "schedules.yaml").write_text(text)
    held = acquire(str(tmp_path / "velastic.lock"), "gui")
    try:
        with pytest.raises(SystemExit) as info:
            velastic_cli.main(["--list-schedules"] + files(tmp_path))
    finally:
        held.release()
    assert info.value.code == code
    out = capsys.readouterr().out
    assert "INVALID" in out if "name: b" in text else "ps: enabled" in out if code == 0 else "invalid YAML" in out


def test_no_schedule_needs_watch(tmp_path, capsys):
    with pytest.raises(SystemExit) as info:
        velastic_cli.main(["--hunt", "H.ABC", "--no-schedule"] + files(tmp_path))
    assert info.value.code == 2 and "--no-schedule" in capsys.readouterr().err


@pytest.mark.parametrize("flags, expected", [([], True), (["--no-auto-stop"], False)])
def test_watch_gets_the_auto_stop_option(tmp_path, monkeypatch, flags, expected):
    seen = []
    monkeypatch.setattr(velastic_cli, "load_api_config", lambda path: {})
    monkeypatch.setattr(velastic_cli, "make_es_client", lambda *a, **k: "es")
    monkeypatch.setattr(velastic_cli, "es_info", lambda es, timeout: "so 9")
    monkeypatch.setattr(velastic_cli, "watch", lambda cfg, es, values, mappings, settings, scheduler:
                        seen.append(settings.auto_stop))
    velastic_cli.main(["--watch", "--no-schedule", "--es-url", "https://x:9200", "--es-user", "u",
                       "--es-password", "p", "--mappings-dir", str(tmp_path)] + flags + files(tmp_path))
    assert seen == [expected]


PRESETS = "presets:\n- {name: My sweep, artifacts: [A.B, C.D], os: windows, cpu_limit: 40}\n"


@pytest.fixture
def launched(tmp_path, monkeypatch):
    """Specs that reach the (fake) server, which has the artifacts A.B and C.D."""
    (tmp_path / "presets.yaml").write_text(PRESETS)
    specs = []
    monkeypatch.setattr(velastic_cli, "load_api_config", lambda path: {})
    monkeypatch.setattr("velociraptor.list_artifacts", lambda config, _run=None: ["A.B", "C.D"])
    monkeypatch.setattr(velastic_cli, "launch_hunt", lambda cfg, spec: specs.append(spec) or "H.NEW")
    return specs


def test_launch_preset_prints_only_the_hunt_id(tmp_path, launched, capsys):
    velastic_cli.main(["--launch-preset", "My sweep"] + files(tmp_path))
    out, err = capsys.readouterr()
    assert out == "H.NEW\n" and "launched hunt H.NEW (export_preset_My sweep_" in err
    assert (launched[0].artifacts, launched[0].os, launched[0].cpu_limit) == (["A.B", "C.D"], "windows", 40)


@pytest.mark.parametrize("flags, target", [
    (["--launch-include-labels", "lab"], ("", ["lab"], [])),
    (["--launch-include-labels", ""], ("", [], [])),  # all machines
    (["--launch-os", "linux"], ("linux", [], [])),
])
def test_target_flags_replace_the_presets_target(tmp_path, launched, flags, target):
    velastic_cli.main(["--launch-preset", "My sweep"] + flags + files(tmp_path))
    assert (launched[0].os, launched[0].include_labels, launched[0].exclude_labels) == target


@pytest.mark.parametrize("flags, message", [
    (["--launch-artifacts", "A.B"], "--launch-artifacts"), (["--launch-param", "A=1"], "--launch-param"),
    (["--launch-expires", "600"], "--launch-expires"), (["--launch-description", "x"], "--launch-description"),
    (["--launch-os", "linux", "--launch-include-labels", "lab"], "not both"),
])
def test_what_a_preset_already_says_is_refused(tmp_path, launched, capsys, flags, message):
    with pytest.raises(SystemExit) as info:
        velastic_cli.main(["--launch-preset", "My sweep"] + flags + files(tmp_path))
    assert info.value.code == 2 and message in capsys.readouterr().err.splitlines()[-1] and not launched


@pytest.mark.parametrize("name, text, message", [
    ("x", PRESETS, "no preset 'x'"), ("", PRESETS, "no preset ''"), ("My sweep", "presets: [", "invalid YAML")])
def test_an_unusable_preset_is_a_usage_error(tmp_path, launched, capsys, name, text, message):
    (tmp_path / "presets.yaml").write_text(text)
    with pytest.raises(SystemExit) as info:
        velastic_cli.main(["--launch-preset", name] + files(tmp_path))
    assert info.value.code == 2 and message in capsys.readouterr().err and not launched


def test_a_missing_artifact_stops_the_launch(tmp_path, launched, monkeypatch, capsys):
    monkeypatch.setattr("velociraptor.list_artifacts", lambda config, _run=None: ["A.B"])
    with pytest.raises(SystemExit) as info:
        velastic_cli.main(["--launch-preset", "My sweep"] + files(tmp_path))
    out, err = capsys.readouterr()
    assert info.value.code == 1 and "not on the server: C.D" in err and out == "" and not launched


@pytest.mark.parametrize("text, code", [(PRESETS, 0), (PRESETS + "- {name: b}\n", 1)])
def test_list_presets_needs_no_server_or_lock(tmp_path, capsys, text, code):
    (tmp_path / "presets.yaml").write_text(text)
    held = acquire(str(tmp_path / "velastic.lock"), "gui")
    try:
        with pytest.raises(SystemExit) as info:
            velastic_cli.main(["--list-presets"] + files(tmp_path))
    finally:
        held.release()
    assert info.value.code == code and "My sweep: windows, CPU limit 40 %" in capsys.readouterr().out
