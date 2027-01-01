# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import threading

import pytest
from PyQt6.QtCore import QThread

import gui.worker as worker_module
from exporter import ExportCancelled
from gui.worker import Backend, Worker
from state import load_state, record_failure, save_state
from velociraptor import HuntSpec

VALUES = {
    "config": "x.yaml", "es_url": "https://x:9200", "es_user": "u", "es_password": "p",
    "es_verify_certs": True, "es_timeout": 1.0, "es_ca_file": None, "hunt_prefix": "export_", "max_attempts": 3,
    "chunk_size": 10, "es_workers": 1, "velo_timeout": 10, "mappings_dir": "unused", "poll_interval": 600,
    "allow_sensitive": False, "auto_stop": True,
}


@pytest.fixture
def worker(qtbot, monkeypatch, tmp_path):
    backend = Backend(dict(VALUES, state_file=str(tmp_path / "state.json")))
    monkeypatch.setattr(backend, "velo_config", lambda: {"fake": True})
    monkeypatch.setattr(backend, "es", lambda: "fake-es")
    monkeypatch.setattr(backend, "check_velo", lambda: "connected")
    monkeypatch.setattr(backend, "check_es", lambda: "so 8")
    monkeypatch.setattr(backend, "mappings", lambda: {"A1": {}})
    w = Worker(backend)
    thread = QThread()
    w.moveToThread(thread)
    thread.start()
    yield w
    w.cancel()
    thread.quit()
    thread.wait(5000)


def test_poll_reports_pending_hunts_and_finishes(qtbot, worker, monkeypatch):
    def fake_poll(velo_config, es, state, state_path, mappings, prefix, reported, max_attempts, settings,
                  observer, cancel, ask_unmapped):
        observer.hunt_pending("H.RUN", "export_run", "not finished")
        return state

    monkeypatch.setattr(worker_module, "poll_once", fake_poll)
    with qtbot.waitSignal(worker.pending_hunts, timeout=3000) as pending, \
            qtbot.waitSignal(worker.job_finished, timeout=3000) as finished:
        worker.poll()
    assert pending.args == [[("H.RUN", "export_run", "not finished")]]
    assert finished.args == ["poll", "Poll", True]


def test_each_processed_hunt_updates_the_panel_before_the_poll_ends(qtbot, worker, monkeypatch):
    go_on = threading.Event()

    def fake_poll(*args, observer, cancel, **_kwargs):
        observer.hunt_exported("H.1", "export_x")
        assert go_on.wait(5)
        observer.hunt_failed("H.2", "export_y", "bad", False)

    monkeypatch.setattr(worker_module, "poll_once", fake_poll)
    changes = []
    worker.state_changed.connect(lambda: changes.append(1))
    worker.poll()
    try:
        qtbot.waitUntil(lambda: len(changes) == 1, timeout=3000)  # the poll is still running
    finally:
        go_on.set()
    qtbot.waitUntil(lambda: len(changes) == 3, timeout=3000)  # H.2, then the end of the poll


def test_stop_cancels_the_running_job_and_drops_queued_ones(qtbot, worker, monkeypatch):
    started = threading.Event()
    calls = []

    def slow_poll(*args, observer, cancel, **_kwargs):
        calls.append(1)
        started.set()
        while not cancel.wait(0.01):
            pass
        raise ExportCancelled("export cancelled")

    monkeypatch.setattr(worker_module, "poll_once", slow_poll)
    finished = []
    worker.job_finished.connect(lambda kind, label, ok: finished.append(ok))
    worker.poll()
    worker.poll()
    assert started.wait(3)
    worker.cancel()
    qtbot.waitUntil(lambda: len(finished) == 2, timeout=3000)
    assert calls == [1]           # the queued poll never ran...
    assert finished == [False, False]  # ...but was reported, so the UI never waits for it


def test_job_error_is_logged_not_raised(qtbot, worker, monkeypatch, capsys):
    def broken(*args, **kwargs):
        raise RuntimeError("velociraptor unreachable")

    monkeypatch.setattr(worker_module, "poll_once", broken)
    monkeypatch.setattr(worker_module, "ping", lambda cfg: None)
    monkeypatch.setattr(worker_module, "es_info", lambda es: "so 8")
    with qtbot.waitSignal(worker.job_finished, timeout=3000) as finished:
        worker.poll()
    assert finished.args[2] is False
    assert "Poll failed: velociraptor unreachable" in capsys.readouterr().err


def test_reset_failure_updates_the_state_file(qtbot, worker):
    path = worker.backend.state_path
    save_state(path, record_failure({"exported_hunts": []}, "H.1", "bad", 1))
    with qtbot.waitSignal(worker.state_changed, timeout=3000):
        worker.reset_failure("H.1")
    assert load_state(path)["failed_hunts"] == {}


def test_launch_emits_the_new_hunt_id(qtbot, worker, monkeypatch):
    monkeypatch.setattr(worker_module, "launch_hunt", lambda cfg, spec: "H.NEW")
    with qtbot.waitSignal(worker.launched, timeout=3000) as got:
        worker.launch(HuntSpec("export_x", ["A1"]))
    assert got.args == ["H.NEW"]


def test_a_preset_with_a_missing_artifact_is_not_launched(qtbot, worker, monkeypatch):
    def missing(cfg, names):
        raise RuntimeError(f"not on the server: {names}")

    launched = []
    monkeypatch.setattr(worker_module, "check_artifacts", missing)
    monkeypatch.setattr(worker_module, "launch_hunt", lambda cfg, spec: launched.append(spec) or "H.NEW")
    with qtbot.waitSignal(worker.job_finished, timeout=3000) as done:
        worker.launch(HuntSpec("export_preset_x", ["A1"]), check=True)
    assert done.args[-1] is False and not launched


def test_settings_survive_a_stop(qtbot, worker, monkeypatch):
    started = threading.Event()

    def slow_poll(*args, observer, cancel, **_kwargs):
        started.set()
        while not cancel.wait(0.01):
            pass
        raise ExportCancelled("export cancelled")

    monkeypatch.setattr(worker_module, "poll_once", slow_poll)
    worker.poll()
    assert started.wait(3)
    worker.update_settings(dict(VALUES, hunt_prefix="so_", state_file=worker.backend.state_path))
    worker.cancel()  # queued before the Stop, but settings are never dropped
    qtbot.waitUntil(lambda: worker.backend.values["hunt_prefix"] == "so_", timeout=3000)


def test_failed_poll_keeps_the_last_pending_list(qtbot, worker, monkeypatch):
    def broken(*args, observer, cancel, **_kwargs):
        observer.hunt_pending("H.PART", "export_part", "not finished")
        raise RuntimeError("down")

    monkeypatch.setattr(worker_module, "poll_once", broken)
    monkeypatch.setattr(worker_module, "ping", lambda cfg: None)
    monkeypatch.setattr(worker_module, "es_info", lambda es: "so")
    pending = []
    worker.pending_hunts.connect(pending.append)
    with qtbot.waitSignal(worker.job_finished, timeout=3000):
        worker.poll()
    assert pending == []


def test_backend_checks_are_quick_and_name_the_server(monkeypatch):
    seen = {}

    def info(es, timeout):
        seen["es"] = timeout
        raise RuntimeError("AuthenticationException(401, 'security_exception')")

    def ping(config, timeout):
        seen["velo"] = timeout
        raise RuntimeError("DEADLINE_EXCEEDED: Deadline Exceeded")

    monkeypatch.setattr(worker_module, "make_es_client", lambda *a, **k: "client")
    monkeypatch.setattr(worker_module, "es_info", info)
    monkeypatch.setattr(worker_module, "ping", ping)
    backend = Backend(dict(VALUES, es_timeout=120))
    monkeypatch.setattr(backend, "velo_config", lambda: {})
    with pytest.raises(ConnectionError, match=r"cannot connect to Elasticsearch at https://x:9200: .*401"):
        backend.check_es()
    with pytest.raises(ConnectionError, match=r"cannot connect to Velociraptor: DEADLINE_EXCEEDED"):
        backend.check_velo()
    assert seen == {"es": 10, "velo": 10}


def test_a_rejected_login_is_signalled_with_the_password_tried(monkeypatch, qtbot, worker):
    def rejected(es, timeout):
        raise worker_module.LoginRejected("login rejected (wrong user or password?): 401")

    monkeypatch.setattr(worker_module, "make_es_client", lambda *a, **k: "client")
    monkeypatch.setattr(worker_module, "es_info", rejected)
    monkeypatch.setattr(worker_module, "poll_once", lambda *a, **k: pytest.fail("polled"))
    backend = worker.backend
    monkeypatch.delattr(backend, "check_es")  # the real check, not the fixture's stub
    monkeypatch.delattr(backend, "es")
    with qtbot.waitSignal(worker.es_login_rejected, timeout=3000) as rejected_signal:
        worker.poll()
    assert rejected_signal.args == ["p"]


def test_poll_fails_fast_when_elasticsearch_rejects_the_login(qtbot, worker, monkeypatch, capsys):
    def rejected():
        raise worker_module.ServerUnreachable("cannot connect to Elasticsearch at https://x:9200: 401")

    monkeypatch.setattr(worker.backend, "check_es", rejected)
    monkeypatch.setattr(worker_module, "poll_once", lambda *a, **k: pytest.fail("polled"))
    monkeypatch.setattr(worker, "_probe", lambda es: pytest.fail("probed: the check already said which side"))
    statuses = []
    worker.connection_status.connect(lambda side, ok, detail: statuses.append((side, ok)))
    with qtbot.waitSignal(worker.job_finished, timeout=3000) as finished:
        worker.poll()
    assert finished.args == ["poll", "Poll", False]
    assert "Poll failed: cannot connect to Elasticsearch at https://x:9200: 401" in capsys.readouterr().err
    assert statuses == [("velo", True), ("es", False)]


def test_rollover_puts_the_saved_mapping_s_template_first(qtbot, worker, monkeypatch, capsys):
    # The template is otherwise only updated at the next export, so a rollover
    # right after a type change would create the new backing index with the old type.
    calls = []
    monkeypatch.setattr(worker_module, "ensure_index_template",
                        lambda es, artifact, mapping: calls.append(("template", artifact, mapping)))
    monkeypatch.setattr(worker_module, "rollover",
                        lambda es, artifact: calls.append(("rollover", artifact)) or ".ds-new")
    worker.rollover("A1")
    qtbot.waitUntil(lambda: len(calls) == 2, timeout=3000)
    assert calls == [("template", "A1", {}), ("rollover", "A1")]


def test_skip_and_undo_are_saved_and_survive_a_stop(qtbot, worker):
    from state import is_skipped, skipped_names
    path = worker.backend.state_path
    worker.skip_mapping("H.1", "export_x", ["New"], True)
    worker.cancel()
    qtbot.waitUntil(lambda: is_skipped(load_state(path), "H.1"), timeout=3000)
    worker.undo_skip("H.1")
    qtbot.waitUntil(lambda: not skipped_names(load_state(path), "H.1"), timeout=3000)


def test_poll_asks_about_unmapped_results(qtbot, worker, monkeypatch):
    import exporter
    reads = []
    status = {"HuntId": "H.1", "State": "STOPPED", "hunt_description": "export_x", "Artifacts": ["A1", "New"]}
    monkeypatch.setattr(exporter, "get_all_hunts", lambda config: [status])
    monkeypatch.setattr(worker_module, "hunt_row_stats",
                        lambda config, hunt_id: reads.append(hunt_id) or ({"A1": 1, "New": 2}, set()))
    for _poll in range(2):
        with qtbot.waitSignal(worker.mapping_needed, timeout=3000) as needed, \
                qtbot.waitSignal(worker.job_finished, timeout=3000):
            worker.poll()
        assert needed.args[0].rows == {"New": 2} and needed.args[0].exportable
    assert reads == ["H.1"]  # counted once per session


def test_row_stats_failure_is_not_remembered(monkeypatch, capsys):
    answers = [RuntimeError("down"), ({}, set())]

    def stats(config, hunt_id):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    backend = Backend(VALUES)
    monkeypatch.setattr(backend, "velo_config", lambda: {})
    monkeypatch.setattr(worker_module, "hunt_row_stats", stats)
    assert backend.row_stats("H.1") is None
    assert backend.row_stats("H.1") == ({}, set())


def test_scheduled_launch_runs_on_the_worker(qtbot, worker, monkeypatch):
    calls = []
    monkeypatch.setattr(worker_module, "run_schedule", lambda *args, **_k: calls.append(args) or "H.9")
    schedule = type("S", (), {"name": "ps"})()
    with qtbot.waitSignal(worker.launched, timeout=3000) as launched:
        worker.run_schedule(schedule, "when", "/x/schedule_state.json")
    assert launched.args == ["H.9"]
    assert calls == [({"fake": True}, schedule, "when", "export_", "/x/schedule_state.json")]


def test_poll_reports_that_both_servers_passed(qtbot, worker, monkeypatch):
    monkeypatch.setattr(worker_module, "poll_once", lambda *a, **k: None)
    with qtbot.waitSignal(worker.servers_ok, timeout=3000):
        worker.poll()


def test_poll_with_a_server_down_does_not_report_ok(qtbot, worker, monkeypatch):
    def down():
        raise worker_module.ServerUnreachable("down")

    monkeypatch.setattr(worker.backend, "check_es", down)
    passed = []
    worker.servers_ok.connect(lambda: passed.append(1))
    with qtbot.waitSignal(worker.job_finished, timeout=3000):
        worker.poll()
    assert passed == []


@pytest.mark.parametrize("value", [True, False])
def test_export_settings_carry_auto_stop(value):
    assert Backend(dict(VALUES, auto_stop=value)).export_settings().auto_stop is value
