# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import os
import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]
SCRIPT = """
import os, sys, product
product.select(product.VOPEN)
from PyQt6.QtWidgets import QApplication, QLabel
import config
from gui.main_window import MainWindow
from gui.settings_dialog import SettingsDialog
app = QApplication([])
tmp = sys.argv[1]
values = {**config.defaults(), **{k: os.path.join(tmp, k) for k in ("state_file", "schedules_file", "presets_file")}}
window = MainWindow(values, os.path.join(tmp, "vopen.yaml"))
dialog = SettingsDialog(values, "vopen.yaml")
print(window.windowTitle())
print([a.text() for a in window.findChildren(type(window.map_action))])
print([label.text() for w in (window, dialog) for label in w.findChildren(QLabel)])
print("rules_cli" in sys.modules, "kibana" in sys.modules, "elasticsearch" in sys.modules)
sys.stdout.flush()
os._exit(0)
"""


def test_the_window_has_no_rules_and_names_the_indexer(tmp_path):
    done = subprocess.run([sys.executable, "-c", SCRIPT, str(tmp_path)], cwd=TOOL, capture_output=True, text=True,
                          env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, timeout=60)
    assert done.returncode == 0, done.stderr
    assert "vopen — Velociraptor to Wazuh indexer" in done.stdout
    for word in ("Detection rules", "Kibana", "Elasticsearch", "VElastic"):
        assert word not in done.stdout, word
    assert done.stdout.strip().endswith("False False False")
