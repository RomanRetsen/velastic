# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
from pathlib import Path

import pytest

from mappings import MAPPING_NAME_RE, mapping_file_stem
from sensitive import SENSITIVE, sensitive_launch, sensitive_mappings, warn_sensitive

MAPPINGS = Path(__file__).resolve().parents[1] / "mappings" / "elasticsearch"


@pytest.mark.parametrize("name", sorted(SENSITIVE))
def test_every_sensitive_name_is_a_mapping(name):
    assert MAPPING_NAME_RE.fullmatch(name)
    assert (MAPPINGS / f"{mapping_file_stem(name)}.yaml").is_file(), f"no mapping file for {name} (sensitive.py)"


def test_sensitive_mappings_picks_the_listed_names():
    names = ["Windows.System.Pslist", "Linux.Ssh.PrivateKeys", "Generic.Collectors.SQLECmd/Firefox Cookies"]
    assert list(sensitive_mappings(names)) == ["Linux.Ssh.PrivateKeys", "Generic.Collectors.SQLECmd/Firefox Cookies"]


def test_sensitive_launch_matches_an_artifact_by_its_sources():
    found = sensitive_launch(["Generic.Collectors.SQLECmd", "Windows.System.Pslist"])
    assert "Generic.Collectors.SQLECmd/Firefox Cookies" in found
    assert all(name.startswith("Generic.Collectors.SQLECmd/") for name in found)


def test_sensitive_launch_is_empty_for_ordinary_artifacts():
    assert sensitive_launch(["Windows.System.Pslist", "Linux.Sys.Pslist"]) == {}


def test_warn_sensitive_logs_one_warning_naming_what_is_held(capsys):
    warn_sensitive("H.1", {"Linux.Ssh.PrivateKeys": SENSITIVE["Linux.Ssh.PrivateKeys"]}, "exporting")
    err = capsys.readouterr().err
    assert err.count("LOG: ") == 1
    assert "H.1" in err and "Linux.Ssh.PrivateKeys" in err and "sensitive" in err
    assert SENSITIVE["Linux.Ssh.PrivateKeys"] in err


def test_warn_sensitive_is_silent_when_nothing_is_sensitive(capsys):
    warn_sensitive("H.1", {}, "exporting")
    assert capsys.readouterr().err == ""


def test_warn_sensitive_says_when_the_data_will_not_be_exported(capsys):
    warn_sensitive("H.1", {"Linux.Ssh.PrivateKeys": "SSH private keys"}, "launched", allowed=False)
    err = capsys.readouterr().err
    assert "allow_sensitive" in err and "searchable" not in err
