# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import os
import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1]


def vopen(tmp_path, *args, **env):
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("VELO_ES_", "VELO_OS_"))}
    return subprocess.run(
        [sys.executable, "vopen_cli.py", "--settings-file", str(tmp_path / "vopen.yaml"), "--lock-file",
         str(tmp_path / "vopen.lock"), "--log-dir", str(tmp_path / "logs"), *args],
        cwd=TOOL, env={**clean, "COLUMNS": "300", **env}, capture_output=True, text=True, timeout=60)


def test_help_is_about_the_indexer(tmp_path):
    # Without the repository's path, which the defaults show: its folder may be called velastic.
    text = vopen(tmp_path, "--help").stdout.replace(str(TOOL.parent), "")
    assert "--indexer-url" in text and "vopen-state.json" in text
    for word in ("--rules", "Kibana", "--es-", "Elasticsearch", "VElastic", "velastic"):
        assert word not in text, word


def test_rules_flags_are_unknown(tmp_path):
    done = vopen(tmp_path, "--rules-list")
    assert done.returncode == 2 and "unrecognized arguments" in done.stderr


def test_the_elasticsearch_login_is_not_used(tmp_path):
    done = vopen(tmp_path, "--hunt", "H.1", "--indexer-url", "https://x:9200",
                 VELO_ES_USER="elastic", VELO_ES_PASSWORD="secret")
    assert done.returncode == 2 and "VELO_OS_USER/VELO_OS_PASSWORD" in done.stderr
