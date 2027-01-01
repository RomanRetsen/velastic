# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
from PyQt6.QtWidgets import QDialog, QPushButton

import config
from gui.password_dialog import PasswordDialog
from gui.settings_dialog import SettingsDialog

VALUES = {**config.defaults(), "es_url": "https://x:9200", "es_user": "u", "es_password": "p"}


def test_settings_dialog_round_trips_values(qtbot):
    dlg = SettingsDialog(VALUES, "/tmp/velastic.yaml")
    qtbot.addWidget(dlg)
    assert dlg.values() == VALUES


def test_invalid_values_disable_save_and_apply(qtbot):
    dlg = SettingsDialog(VALUES, "/tmp/velastic.yaml")
    qtbot.addWidget(dlg)
    dlg.editors["es_url"].setText("")
    assert "Elasticsearch URL is required" in dlg.error_label.text()
    assert not dlg.save_button.isEnabled() and not dlg.apply_button.isEnabled()


def test_apply_accepts_without_persisting(qtbot):
    dlg = SettingsDialog(VALUES, "/tmp/velastic.yaml")
    qtbot.addWidget(dlg)
    dlg.editors["hunt_prefix"].setText("so_")
    dlg.apply_button.click()
    assert dlg.result() == QDialog.DialogCode.Accepted.value
    assert dlg.persist is False and dlg.values()["hunt_prefix"] == "so_"


def test_save_accepts_and_persists(qtbot):
    dlg = SettingsDialog(VALUES, "/tmp/velastic.yaml")
    qtbot.addWidget(dlg)
    dlg.save_button.click()
    assert dlg.result() == QDialog.DialogCode.Accepted.value and dlg.persist is True


def test_password_dialog_needs_both_fields(qtbot):
    dlg = PasswordDialog("analyst", "https://x:9200")
    qtbot.addWidget(dlg)
    assert not dlg.ok_button.isEnabled()
    dlg.password_edit.setText("pw")
    assert dlg.ok_button.isEnabled()
    assert dlg.credentials() == ("analyst", "pw")


def test_out_of_range_values_are_kept_not_clamped(qtbot):
    values = {**VALUES, "chunk_size": 250_000, "max_attempts": 500, "poll_interval": 3, "es_timeout": 0.5}
    dlg = SettingsDialog(values, "/tmp/velastic.yaml")
    qtbot.addWidget(dlg)
    assert dlg.values() == values


def test_empty_required_paths_disable_save(qtbot):
    dlg = SettingsDialog(VALUES, "/tmp/velastic.yaml")
    qtbot.addWidget(dlg)
    dlg.editors["state_file"].setText("  ")
    assert "State file is required" in dlg.error_label.text()
    assert not dlg.save_button.isEnabled() and not dlg.apply_button.isEnabled()
    dlg.editors["state_file"].setText("state.json")
    dlg.editors["config"].setText("")
    assert "API client config is required" in dlg.error_label.text()


def test_hunt_prefix_keeps_its_trailing_space_but_paths_are_stripped(qtbot):
    dlg = SettingsDialog(VALUES, "/tmp/velastic.yaml")
    qtbot.addWidget(dlg)
    dlg.editors["hunt_prefix"].setText("so ")
    dlg.editors["state_file"].setText(" s.json ")
    dlg.editors["es_password"].setText(" pw ")
    values = dlg.values()
    assert values["hunt_prefix"] == "so " and values["state_file"] == "s.json" and values["es_password"] == " pw "


def test_connection_test_disables_its_button_and_ignores_stale_results(qtbot, monkeypatch):
    calls = []
    monkeypatch.setattr("gui.settings_dialog.run_in_background",
                        lambda fn, *args, on_done, on_error: calls.append((fn, args, on_done, on_error)))
    dlg = SettingsDialog(VALUES, "/tmp/velastic.yaml")
    qtbot.addWidget(dlg)
    button = next(b for b in dlg.findChildren(QPushButton) if b.text() == "Test Velociraptor connection")
    label = dlg._test_labels["velo"]
    button.click()
    assert not button.isEnabled() and label.text() == "Testing…"
    button.setEnabled(True)  # a second click while the first is out
    button.click()
    calls[0][2]("old")  # result of the earlier click
    assert not button.isEnabled() and label.text() == "Testing…"
    calls[1][3]("refused")
    assert button.isEnabled() and label.text() == "Failed: refused"


def test_connection_checks_use_short_timeouts(monkeypatch):
    import gui.lookups as lk
    seen = {}
    monkeypatch.setattr(lk.velo, "load_api_config", lambda path: {})
    monkeypatch.setattr(lk.velo, "ping", lambda cfg, timeout: seen.update(ping=timeout))
    assert lk.velo_check("x.yaml") == "connected"
    monkeypatch.setattr(lk, "make_es_client", lambda *a, **k: seen.update(es=k) or "client")
    monkeypatch.setattr(lk, "es_info", lambda client: "info")
    assert lk.es_check("u", "a", "b", True, 60, "ca.pem") == "info"
    assert seen["ping"] == lk.CHECK_TIMEOUT
    assert seen["es"] == {"request_timeout": lk.CHECK_TIMEOUT, "max_retries": 0, "ca_certs": "ca.pem"}
