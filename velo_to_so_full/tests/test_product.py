# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import subprocess
from pathlib import Path

import pytest

import product

TOOL = Path(__file__).resolve().parents[1]
WRITTEN = ("settings", "lock", "state", "schedules", "presets", "known_devices", "layout", "baseline",
           "logs", "mappings", "hints")


def test_the_tools_share_no_file_they_write():
    velastic = {product.VELASTIC.path(kind) for kind in WRITTEN}
    vopen = {product.VOPEN.path(kind) for kind in WRITTEN}
    assert len(velastic) == len(vopen) == len(WRITTEN)
    assert not velastic & vopen


@pytest.mark.parametrize("tool", [product.VELASTIC, product.VOPEN], ids=lambda p: p.key)
@pytest.mark.parametrize("kind", [k for k in WRITTEN if k not in ("mappings", "hints")])
def test_private_files_are_ignored_by_git(tool, kind):
    path = tool.path(kind) + ("/x.log" if kind == "logs" else "")
    assert subprocess.run(["git", "check-ignore", "-q", path], cwd=TOOL).returncode == 0, path


def test_vopen_has_its_own_credentials_and_no_rules():
    assert (product.VOPEN.user_env, product.VOPEN.password_env) == ("VELO_OS_USER", "VELO_OS_PASSWORD")
    assert not product.VOPEN.has_rules


def test_velastic_is_the_default():
    assert product.current() is product.VELASTIC


def test_switching_after_the_first_use_is_refused():
    product.current()
    with pytest.raises(RuntimeError):
        product.select(product.VOPEN)
