# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import pytest

from known_devices import KnownDevicesError, load_known, set_known


def test_names_are_saved_and_forgotten(tmp_path):
    path = str(tmp_path / "known.yaml")
    assert load_known(path) == {}
    set_known(path, "40:48:6e:00:00:01", "Drucker Büro")
    assert set_known(path, "40:48:6e:00:00:02", "Router") == load_known(path) == {
        "40:48:6e:00:00:01": "Drucker Büro", "40:48:6e:00:00:02": "Router"}
    assert set_known(path, "40:48:6e:00:00:01", None) == load_known(path) == {"40:48:6e:00:00:02": "Router"}


def test_a_file_written_by_hand(tmp_path):
    path = tmp_path / "known.yaml"
    path.write_text('devices:\n  "40:48:6E:00:00:01": 42\n')
    assert load_known(str(path)) == {"40:48:6e:00:00:01": "42"}
    path.write_text("")
    assert load_known(str(path)) == {}


@pytest.mark.parametrize("text", ["devices: [", "- a list", "devices: text"])
def test_a_damaged_file_is_never_overwritten(tmp_path, text):
    path = tmp_path / "known.yaml"
    path.write_text(text)
    with pytest.raises(KnownDevicesError, match="cannot read"):
        set_known(str(path), "40:48:6e:00:00:01", "Router")
    assert path.read_text() == text
