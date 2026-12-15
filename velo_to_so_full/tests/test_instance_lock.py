# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from instance_lock import InstanceLocked, acquire

TOOL_DIR = str(Path(__file__).resolve().parent.parent)


def test_second_acquire_is_refused_with_holder_details(tmp_path):
    path = str(tmp_path / "velastic.lock")
    lock = acquire(path, "cli-watch")
    try:
        with pytest.raises(InstanceLocked, match=f"pid {os.getpid()}, cli-watch"):
            acquire(path, "gui")
    finally:
        lock.release()


def test_released_lock_can_be_taken_again(tmp_path):
    path = str(tmp_path / "velastic.lock")
    acquire(path, "gui").release()
    acquire(path, "cli-hunt").release()


def test_lock_of_a_killed_process_is_free(tmp_path):
    path = str(tmp_path / "velastic.lock")
    script = textwrap.dedent(f"""
        import sys, time
        sys.path.insert(0, {TOOL_DIR!r})
        from instance_lock import acquire
        lock = acquire({path!r}, "gui")
        print("locked", flush=True)
        time.sleep(60)
    """)
    child = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "locked"
        with pytest.raises(InstanceLocked, match=f"pid {child.pid}, gui"):
            acquire(path, "cli-watch")
    finally:
        child.kill()  # like a crash: no release() runs
        child.wait()
    acquire(path, "cli-watch").release()


def test_unopenable_lock_file_refuses_to_run(tmp_path):
    with pytest.raises(InstanceLocked, match="cannot open the lock file"):
        acquire(str(tmp_path / "missing-dir" / "velastic.lock"), "gui")


def test_stale_content_is_replaced(tmp_path):
    path = tmp_path / "velastic.lock"
    path.write_text("x" * 500)
    acquire(str(path), "gui").release()
    assert path.read_text().startswith('{"pid"') and len(path.read_text()) < 200
