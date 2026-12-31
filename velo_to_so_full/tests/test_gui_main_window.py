# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QRect
from PyQt6.QtWidgets import QMessageBox

import config
from gui.main_window import MainWindow, initial_geometry


def test_initial_geometry_is_centred_at_three_quarters():
    assert initial_geometry(QRect(0, 0, 1920, 1080)) == QRect(240, 135, 1440, 810)
    assert initial_geometry(QRect(1920, 30, 2560, 1410)) == QRect(2240, 206, 1920, 1057)


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    checks = []  # no real network checks from the status dots in tests
    monkeypatch.setattr("gui.main_window.run_in_background",
                        lambda fn, *args, on_done, on_error: checks.append((fn, args, on_done, on_error)))
    values = {**config.defaults(), "es_url": "https://x:9200", "es_user": "u", "es_password": "p",
              "state_file": str(tmp_path / "state.json"), "mappings_dir": str(tmp_path),
              "schedules_file": str(tmp_path / "schedules.yaml"),
              "presets_file": str(tmp_path / "presets.yaml")}
    w = MainWindow(values, str(tmp_path / "velastic.yaml"))
    qtbot.addWidget(w)
    w.health_checks = checks
    yield w
    w._busy = False
    w.close()


def test_nothing_runs_at_startup(window):
    assert window.watch.state == "idle"
    assert window.countdown_label.text() == "Watch off"
    assert window.start_action.isEnabled() and not window.stop_action.isEnabled()
    assert "Nothing runs until you press" in window.log_view.plain_text()


def test_log_gets_most_of_the_width(window, qtbot):
    window.show()
    qtbot.waitExposed(window)
    side, log_width = window.splitter.sizes()
    assert log_width > 2 * side


def test_start_watch_polls_and_shows_the_countdown(window, monkeypatch):
    polls = []
    monkeypatch.setattr(window.worker, "poll", lambda: polls.append(1))
    window.start_action.trigger()
    assert polls == [1] and window.countdown_label.text() == "Syncing now…"
    window._job_finished("poll", "Poll", True)
    assert window.countdown_label.text() == "Next sync in 10:00"
    assert window.mode_label.text() == ""  # the countdown already says it
    window.stop_action.trigger()
    assert window.countdown_label.text() == "Watch off"


def test_a_rejected_login_stops_the_watch_and_asks_again_on_start(window, monkeypatch):
    from gui import main_window as mw
    monkeypatch.setattr(window.worker, "poll", lambda: None)
    window.start_action.trigger()
    window._es_login_rejected("an older password")  # the user has typed another one since: keep it
    assert window.values["es_password"] == "p" and window.watch.state != "idle"
    window._es_login_rejected("p")
    assert window.values["es_password"] is None
    assert "rejected the login" in window.log_view.plain_text()
    window._job_finished("poll", "Poll", False)
    assert window.watch.state == "idle" and window.start_action.isEnabled()

    asked = []

    class Dialog:
        def __init__(self, user, url, parent):
            asked.append(user)

        def exec(self):
            return True

        def credentials(self):
            return "u", "right"

        def deleteLater(self):
            pass

    monkeypatch.setattr(mw, "PasswordDialog", Dialog)
    monkeypatch.setattr(window.worker, "update_settings", lambda values: None)
    window.start_action.trigger()
    assert asked == ["u"] and window.values["es_password"] == "right"


def test_a_rejected_login_in_the_status_check_forgets_the_password(window):
    from es_index import LOGIN_REJECTED
    window.health_checks[1][3](f"{LOGIN_REJECTED} (wrong user or password?): 401")
    assert window.values["es_password"] is None


def test_progress_bar_fills_against_the_known_total(window):
    window._job_started("export", "Export H.1")
    try:
        window._progress("H.1", "Exchange.Windows.NTFS.Timestomp", 7000, 6500, 376.0, 10422)
        bar = window.progress_bar
        assert (bar.minimum(), bar.maximum(), bar.value()) == (0, 10422, 6500)
        stats = window.progress_stats.text()
        assert "6,500 of 10,422 indexed" in stats and "376 rows/s" in stats and "about 10 s left" in stats
        window._progress("H.1", "A", 10, 5, 1.0, None)  # no total: busy indicator, counts only
        assert (bar.minimum(), bar.maximum()) == (0, 0) and "5 indexed" in window.progress_stats.text()
    finally:
        window._job_finished("export", "Export H.1", True)  # a busy window would wait at close


def test_format_duration():
    from gui.main_window import format_duration
    assert [format_duration(s) for s in (0.2, 10.4, 200, 3900)] == ["1 s", "10 s", "3 min 20 s", "1 h 05 min"]


def test_progress_row_shows_while_exporting(window):
    window._job_started("export", "Export H.1")
    window._progress("H.1", "Windows.System.Pslist", 2000, 1500, 750.0, None)
    assert not window.progress_row.isHidden()
    assert "1,500 indexed" in window.progress_stats.text()
    window._job_finished("export", "Export H.1", True)
    assert window.progress_row.isHidden()


def test_closing_during_a_job_gives_up_waiting_after_the_timeout(window, qtbot, monkeypatch):
    window.show()
    qtbot.waitExposed(window)
    window._job_started("export", "Export H.1")
    monkeypatch.setattr("gui.main_window.QMessageBox.question",
                        lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    window.close()
    assert window.isVisible()  # waits for the cancelled job to report back
    window._force_close()
    assert not window.isVisible()


def test_poll_now_twice_queues_only_one_poll(window, monkeypatch):
    polls = []
    monkeypatch.setattr(window.worker, "poll", lambda: polls.append(1))
    window._poll_now()
    window._poll_now()
    assert polls == [1]
    assert not window.poll_action.isEnabled()
    window._job_finished("poll", "Poll", True)
    assert window.poll_action.isEnabled()


def test_start_watch_is_disabled_while_a_manual_poll_is_outstanding(window, monkeypatch):
    monkeypatch.setattr(window.worker, "poll", lambda: None)
    window._poll_now()
    assert window.watch.state == "idle" and not window.start_action.isEnabled()
    window._job_finished("poll", "Poll", True)
    assert window.start_action.isEnabled()


def test_countdown_starts_only_when_the_outstanding_poll_finishes(window, monkeypatch):
    monkeypatch.setattr(window.worker, "poll", lambda: None)
    window._request_poll()  # a manual poll is outstanding
    window.watch.start()    # the watch's own poll follows it
    assert window._polls_outstanding == 2
    window._job_finished("poll", "Poll", True)
    assert window.countdown_label.text() == "Syncing now…"
    window._job_finished("poll", "Poll", True)
    assert window.countdown_label.text() == "Next sync in 10:00"


def test_dialogs_are_deleted_after_use(window, monkeypatch):
    deleted = []

    class FakeDialog:
        persist = False

        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return 0

        def deleteLater(self):
            deleted.append(1)

        def __getattr__(self, name):  # rollover_requested.connect(...) in _open_mappings
            return self

        def connect(self, *args):
            pass

    for name in ("ExportDialog", "LaunchDialog", "MappingsDialog", "SettingsDialog"):
        monkeypatch.setattr(f"gui.main_window.{name}", FakeDialog)
    monkeypatch.setattr(window, "_lookups", lambda: None)
    window._open_export()
    window._open_launch()
    window._open_mappings()
    window._open_settings()
    assert len(deleted) == 4


def test_closing_when_idle_cancels_the_worker(window, monkeypatch):
    cancelled = []
    monkeypatch.setattr(window.worker, "cancel", lambda: cancelled.append(1))
    window.close()
    assert cancelled == [1]


def test_status_dots_are_checked_at_startup_and_every_minute(window):
    from gui.lookups import es_check, velo_check
    from gui.main_window import HEALTH_INTERVAL_MS
    assert [c[0] for c in window.health_checks] == [velo_check, es_check]
    assert window.health_timer.isActive() and window.health_timer.interval() == HEALTH_INTERVAL_MS == 30_000
    window.health_checks[0][2]("connected")
    window.health_checks[1][3]("connection refused")
    assert window.velo_dot.toolTip() == "Velociraptor: connected"
    assert window.es_dot.toolTip() == "Elasticsearch: connection refused"


def test_a_failing_status_check_is_logged_once_and_its_recovery_too(window):
    def es_result(ok, detail):
        window._health_running.clear()
        window.health_checks.clear()
        window._check_health()
        window.health_checks[1][2 if ok else 3](detail)

    es_result(False, "AuthenticationException(401)")
    es_result(False, "AuthenticationException(401)")
    text = window.log_view.plain_text()
    assert text.count("Elasticsearch check failed: AuthenticationException(401)") == 1
    es_result(True, "so 8.14.3")
    es_result(True, "so 8.14.3")
    assert window.log_view.plain_text().count("Elasticsearch reachable again: so 8.14.3") == 1


def test_a_slow_check_is_not_started_twice(window):
    window.health_checks.clear()
    window._check_health()
    assert window.health_checks == []  # both startup checks still running


def test_elasticsearch_is_not_checked_without_a_password(window):
    window.health_checks.clear()
    window.values["es_password"] = None
    window._health_running.clear()
    window._check_health()
    assert [c[1] for c in window.health_checks] == [(window.values["config"],)]
    assert "no URL or password" in window.es_dot.toolTip()


def test_closing_stops_the_health_timer(window):
    window.close()
    assert not window.health_timer.isActive()


def test_launch_offers_the_artifact_of_a_source_mapping(window, monkeypatch, tmp_path):
    (tmp_path / "Windows.Forensics.SRUM@Network Usage.yaml").write_text(
        'artifact: "Windows.Forensics.SRUM/Network Usage"\nfields:\n'
        '  BytesSent: {target: srum.bytes_sent, type: long}\n')
    (tmp_path / "Windows.Forensics.SRUM@Execution Stats.yaml").write_text(
        'artifact: "Windows.Forensics.SRUM/Execution Stats"\nfields:\n'
        '  App: {target: process.executable, type: keyword}\n')
    offered = []

    class FakeLaunch:
        def __init__(self, mapped, *args):
            offered.extend(mapped)

        def exec(self):
            return False

        def deleteLater(self):
            pass

    monkeypatch.setattr("gui.main_window.LaunchDialog", FakeLaunch)
    monkeypatch.setattr(window, "_lookups", lambda: None)
    window._open_launch()

    assert offered == ["Windows.Forensics.SRUM"]


def test_resource_gauges_sit_next_to_the_countdown(window):
    toolbar = window.countdown_label.parentWidget()
    assert window.gauges.parentWidget() is toolbar
    assert window.gauges.system.cpu_value.text().endswith("%")
    assert window.gauges.velastic.ram_value.text().endswith("B")


def _apply_settings(window, monkeypatch, **changes):
    values = {**window.values, **changes}

    class Dialog:
        persist = False

        def __init__(self, *args):
            pass

        def exec(self):
            return True

        def values(self):
            return values

        def deleteLater(self):
            pass

    monkeypatch.setattr("gui.main_window.SettingsDialog", Dialog)
    window._open_settings()


def test_new_settings_take_effect_at_once(window, monkeypatch):
    sent = []
    monkeypatch.setattr(window.worker, "update_settings", lambda values: sent.append(values))
    monkeypatch.setattr(window.worker, "poll", lambda: None)
    window.start_action.trigger()
    window._job_finished("poll", "Poll", True)
    _apply_settings(window, monkeypatch, poll_interval=1800, hunt_prefix="so_")
    assert sent[-1]["poll_interval"] == 1800 and sent[-1]["hunt_prefix"] == "so_"
    assert window.countdown_label.text() == "Next sync in 30:00"
    assert "every 1800 s" in window.prefix_label.text()
    assert "settings applied now (poll interval, hunt prefix)" in window.log_view.plain_text()


def test_settings_changed_during_a_job_say_the_job_keeps_the_old_ones(window, monkeypatch):
    monkeypatch.setattr(window.worker, "update_settings", lambda values: None)
    window._job_started("export", "Export H.1")
    try:
        _apply_settings(window, monkeypatch, chunk_size=1000)
        assert "Export H.1 keeps the previous values until it ends" in window.log_view.plain_text()
    finally:
        window._job_finished("export", "Export H.1", True)  # or closing asks "Stop it and quit?"


def test_changing_the_log_dir_moves_the_saved_log(window, tmp_path, monkeypatch):
    from gui import main_window as mw
    calls = []
    monkeypatch.setattr(mw, "setup_file_logging", calls.append)

    class FakeSettings:
        def __init__(self, values, *_args):
            self._values = {**values, "log_dir": str(tmp_path / "newlogs")}
            self.persist = False

        def exec(self):
            return True

        def values(self):
            return self._values

        def deleteLater(self):
            pass
    monkeypatch.setattr(mw, "SettingsDialog", FakeSettings)
    window._open_settings()
    assert calls == [str(tmp_path / "newlogs")]
    window._open_settings()  # same directory again: nothing to do
    assert calls == [str(tmp_path / "newlogs")]


def test_hunt_log_window_opens_once_per_hunt(window, tmp_path):
    window.values["log_dir"] = str(tmp_path / "logs")
    window.hunts.show_hunt_log.emit("H.ABC", "export_x")
    first = window._hunt_logs["H.ABC"]
    assert first.isVisible() and first.windowTitle() == "Log of H.ABC — export_x"
    window.hunts.show_hunt_log.emit("H.ABC", "export_x")
    assert window._hunt_logs["H.ABC"] is first
    first.close()


def test_a_missing_mapping_opens_the_dialog_and_a_saved_one_exports_the_hunt(window, monkeypatch, tmp_path):
    from exporter import MissingMappings
    from gui import main_window as mw
    exports, opened = [], []
    monkeypatch.setattr(window.worker, "export_hunt", lambda *args: exports.append(args))

    class Editor:
        def __init__(self, mappings_dir, lookups, parent, artifact, hunt_id):
            opened.append((artifact, hunt_id))
            self.rollover_requested = SimpleNamespace(connect=lambda slot: None)

        def exec(self):
            (tmp_path / "New.Artifact.yaml").write_text("saved")

        def deleteLater(self):
            pass

    monkeypatch.setattr(mw, "MappingsDialog", Editor)
    window._mapping_needed(MissingMappings("H.1", "export_x", {"New.Artifact": 3}, False))
    assert window.missing.isVisible() and "(1)" in window.hunts.missing_button.text()
    window.missing.create_requested.emit("New.Artifact", "H.1")
    assert opened == [("New.Artifact", "H.1")] and exports == [("H.1", True)]
    assert not window.missing.isVisible()


def test_the_dialog_does_not_pop_up_again_for_the_same_hunt(window):
    from exporter import MissingMappings
    missing = MissingMappings("H.1", "export_x", {"New": 3}, False)
    window._mapping_needed(missing)
    window.missing.close()
    window._mapping_needed(missing)
    assert not window.missing.isVisible()
    window.hunts.show_missing.emit()
    assert window.missing.isVisible()


def test_undo_skip_exports_the_hunt_again(window, monkeypatch):
    calls = []
    monkeypatch.setattr(window.worker, "undo_skip", lambda hunt_id: calls.append(("undo", hunt_id)))
    monkeypatch.setattr(window.worker, "export_hunt", lambda hunt_id: calls.append(("export", hunt_id)))
    window.hunts.undo_skip_requested.emit("H.1")
    assert calls == [("undo", "H.1"), ("export", "H.1")]


def test_schedules_run_only_while_watching(window, monkeypatch, tmp_path):
    path = tmp_path / "schedules.yaml"
    good = ("schedules:\n- {name: ps, cron: '0 2 * * *', artifacts: [A]}\n"
            "- {name: b, cron: '0 3 * * *', artifacts: [A]}\n"
            "- {name: c, cron: '0 1 * * *', artifacts: [A], enabled: false}\n")
    path.write_text(good)
    window._reload_schedules()
    dot = window.schedule_dot
    label = dot.label
    assert label.text() == "Schedules: 2, off until Start watch" and not window.schedules.running
    assert dot.kind == "unknown"
    monkeypatch.setattr(window.worker, "poll", lambda: None)
    window.start_action.trigger()
    assert window.schedules.running and label.text().startswith("Schedules: 2 active, next: ")
    assert dot.kind == "ok"
    path.write_text(good + "- {name: typo, cron: 5}\n")
    window._reload_schedules()
    assert label.text().startswith("Schedules: 2 active, next: ")
    assert dot.kind == "error" and "typo: cron" in dot.toolTip()
    path.write_text(good)
    window._reload_schedules()
    assert dot.kind == "ok"
    window.stop_action.trigger()
    assert not window.schedules.running and label.text() == "Schedules: 2, off until Start watch"


def test_a_broken_schedules_file_shows_in_red_until_fixed(window, tmp_path):
    path = tmp_path / "schedules.yaml"
    path.write_text("schedules: [")
    window._reload_schedules()
    assert not window.schedule_problem.isHidden()
    assert "schedules.yaml is broken" in window.schedule_problem.text()
    assert "invalid YAML" in window.schedule_problem.toolTip()
    assert window.schedule_dot.label.text() == "Schedules: 0" and window.schedule_dot.kind == "error"
    path.unlink()
    window._reload_schedules()
    assert window.schedule_problem.isHidden() and window.schedule_dot.isHidden()


def test_network_map_opens_once(window, monkeypatch, qtbot):
    loads = []
    monkeypatch.setattr("gui.network_map_dialog.run_in_background",
                        lambda fn, *, on_done, on_error: loads.append(fn))
    window.map_action.trigger()
    dialog = window.network_map
    assert dialog.isVisible() and not dialog.isModal()
    window.map_action.trigger()
    assert window.network_map is dialog and len(loads) == 1
    dialog.close()
    qtbot.waitUntil(lambda: window.network_map is None)
    window.map_action.trigger()
    assert window.network_map is not None and len(loads) == 2


def test_accounts_opens_once(window, monkeypatch, qtbot):
    starts = []
    monkeypatch.setattr("gui.accounts_dialog.run_in_background",
                        lambda fn, *args, on_done, on_error: starts.append(args))
    window.accounts_action.trigger()
    dialog = window.accounts
    assert dialog.isVisible() and not dialog.isModal()
    window.accounts_action.trigger()
    assert window.accounts is dialog and starts == [(True,)]
    dialog.close()
    qtbot.waitUntil(lambda: window.accounts is None)


def test_detection_rules_open_once_and_only_with_a_login(window, monkeypatch, qtbot):
    reads = []
    monkeypatch.setattr("gui.rules_dialog.run_in_background",
                        lambda fn, *args, on_done, on_error: reads.append(args[0]["es_password"]))
    window.rules_action.trigger()
    dialog = window.rules
    window.rules_action.trigger()
    assert window.rules is dialog and reads == ["p"]
    dialog.close()
    qtbot.waitUntil(lambda: window.rules is None)
    monkeypatch.setattr(window, "_ready_for_es", lambda: False)
    window.rules_action.trigger()
    assert window.rules is None and len(reads) == 1


@pytest.mark.parametrize("spec, launches", [("a spec", [("a spec", True)]), (None, [])])
def test_presets_launch_only_what_was_confirmed(window, monkeypatch, spec, launches):
    seen = []
    monkeypatch.setattr("gui.main_window.PresetsDialog",
                        lambda path, *args: SimpleNamespace(exec=lambda: 1, deleteLater=lambda: None, spec=spec))
    monkeypatch.setattr(window.worker, "launch", lambda spec, check: seen.append((spec, check)))
    window.presets_action.trigger()
    assert seen == launches
