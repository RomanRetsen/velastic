# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Only one VElastic process, CLI or GUI in any mode, may run at a time, so
two watchers never race on state.json or export the same hunt twice.

The lock is an exclusive flock on a small file that also records who holds
it (pid, mode, start time) for the refusal message. The kernel drops the
lock when the process exits, even on a crash or kill -9, so it never goes
stale. Linux/macOS only (fcntl)."""
import datetime
import fcntl
import json
import os

import product


class InstanceLocked(Exception):
    pass


class InstanceLock:
    def __init__(self, path: str, fd: int):
        self.path = path
        self._fd = fd

    def release(self) -> None:
        if self._fd is not None:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
            os.close(self._fd)
            self._fd = None


def _holder(fd: int) -> str:
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        info = json.loads(os.read(fd, 4096) or b"{}")
        return f"pid {info['pid']}, {info['mode']}, since {info['since']}"
    except (ValueError, KeyError, OSError):
        return "holder unknown"


def acquire(path: str, mode: str) -> InstanceLock:
    """Take the lock for this process or raise InstanceLocked. `mode` (e.g.
    "gui", "cli-watch") is shown to whoever is refused."""
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    except OSError as exc:
        # Without the lock, single-instance can't be guaranteed: refuse to run.
        raise InstanceLocked(f"cannot open the lock file {path}: {exc}") from exc
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        holder = _holder(fd)
        os.close(fd)
        raise InstanceLocked(f"{product.current().key} already running ({holder}); only one CLI or GUI "
                             "instance may run at a time") from None
    except BaseException:
        os.close(fd)
        raise
    try:
        info = {"pid": os.getpid(), "mode": mode,
                "since": datetime.datetime.now().isoformat(timespec="seconds")}
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, json.dumps(info).encode())
    except BaseException:
        os.close(fd)  # also drops the lock
        raise
    return InstanceLock(path, fd)
