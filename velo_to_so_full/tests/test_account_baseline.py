# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import json

import pytest

import accounts as ac
from account_baseline import BaselineError, add_to_baseline, clear_baseline, load_baseline
from tests.test_accounts import ANNA, BOB, baseline_of, row, snap


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "baseline.json")


def test_a_saved_result_has_nothing_new(path):
    snapshot = snap(row(count=3), row("C.2", BOB, "Jürgen", logon_type=9, outbound="CORP\\DA"),
                    row(logon_type=3))
    assert load_baseline(path) == {}
    saved = add_to_baseline(path, snapshot, "2026-12-29")
    assert saved == load_baseline(path) == baseline_of(snapshot)
    assert ac.compare(snapshot, saved) == {}
    entry = json.loads(open(path, encoding="utf-8").read())["computers"]["C.2"]
    assert entry == {"name": "PC2", "uses": [{"account": "CORP\\Jürgen", "sid": BOB, "group": "other",
                                              "outbound": "CORP\\DA", "count": 1, "approved": "2026-12-29"}]}


def test_the_file_is_private(path, tmp_path):
    add_to_baseline(path, snap(row()), "2026-12-29")
    assert (tmp_path / "baseline.json").stat().st_mode & 0o777 == 0o600


def test_saving_again_only_adds(path):
    add_to_baseline(path, snap(row(count=3)), "2026-12-01")
    saved = add_to_baseline(path, snap(row(count=80), row(logon_type=10), answered=("C.1",)), "2026-12-29")
    assert saved["C.1"] == {(ANNA, ac.KEYBOARD, ""): 3, (ANNA, ac.RDP, ""): 1}
    uses = json.loads(open(path).read())["computers"]["C.1"]["uses"]
    assert [use["approved"] for use in uses] == ["2026-12-01", "2026-12-29"]


def test_a_computer_without_logons_is_compared_from_then_on(path):
    saved = add_to_baseline(path, snap(row()), "2026-12-29")
    assert saved["C.2"] == {}
    assert list(ac.compare(snap(row("C.2")), saved).values()) == [ac.NEW_COMPUTER]


def test_one_cell_can_be_approved(path):
    add_to_baseline(path, snap(row()), "2026-12-01")
    snapshot = snap(row(logon_type=10), row("C.2", BOB, "bob"))
    wanted = ("C.1", (ANNA, ac.RDP, ""))
    saved = add_to_baseline(path, snapshot, "2026-12-29", {wanted})
    assert (ANNA, ac.RDP, "") in saved["C.1"] and saved["C.2"] == {}


def test_starting_over(path):
    add_to_baseline(path, snap(row()), "2026-12-29")
    assert clear_baseline(path) == load_baseline(path) == {}


@pytest.mark.parametrize("text", ["", "{", "[]", "{}", '{"computers": []}', '{"computers": {"C.1": {}}}',
                                  '{"computers": {"C.1": {"uses": [{"sid": "S-1"}]}}}'])
def test_a_damaged_file_is_never_overwritten(path, text):
    with open(path, "w") as f:
        f.write(text)
    for change in (lambda: add_to_baseline(path, snap(row()), "2026-12-29"), lambda: clear_baseline(path)):
        with pytest.raises(BaselineError, match="cannot read"):
            change()
    assert open(path).read() == text
