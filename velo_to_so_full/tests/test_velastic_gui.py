# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import sys

import gui.app as velastic_gui
from instance_lock import acquire


def test_gui_accepts_the_same_options_as_the_cli():
    args = velastic_gui.build_parser().parse_args(["--es-url", "https://x:9200", "--poll-interval", "60",
                                                   "--es-no-verify-certs"])
    assert (args.es_url, args.poll_interval, args.es_verify_certs) == ("https://x:9200", 60, False)


def test_gui_refuses_to_start_while_another_instance_runs(qapp, tmp_path, monkeypatch):
    lock_path = str(tmp_path / "velastic.lock")
    shown = []
    monkeypatch.setattr(velastic_gui, "show_error", shown.append)
    held = acquire(lock_path, "cli-watch")
    try:
        code = velastic_gui.main(["--lock-file", lock_path, "--settings-file", str(tmp_path / "none.yaml")])
    finally:
        held.release()
    assert code == 2
    assert "already running" in shown[0]


def test_main_restores_the_excepthook(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(velastic_gui, "show_error", lambda text: None)
    before = sys.excepthook
    held = acquire(str(tmp_path / "velastic.lock"), "cli-watch")
    try:
        velastic_gui.main(["--lock-file", str(tmp_path / "velastic.lock"),
                           "--settings-file", str(tmp_path / "none.yaml")])
    finally:
        held.release()
    assert sys.excepthook is before
