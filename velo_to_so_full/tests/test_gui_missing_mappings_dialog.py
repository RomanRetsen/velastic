# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import pytest

from exporter import MissingMappings
from gui.missing_mappings_dialog import MissingMappingsDialog


@pytest.fixture
def dlg(qtbot):
    d = MissingMappingsDialog()
    qtbot.addWidget(d)
    d.skips, d.exports, d.counts = [], [], []
    d.skip_requested.connect(lambda *args: d.skips.append(args))
    d.resolved.connect(lambda *args: d.exports.append(args))
    d.count_changed.connect(d.counts.append)
    return d


def hunt(hunt_id="H.1", rows=None, exportable=False, exported=False):
    return MissingMappings(hunt_id, "export_x", rows or {"New": 7}, exportable, exported)


def test_lists_each_result_and_says_what_is_new(dlg):
    assert dlg.add(hunt(rows={"New": 7000, "Other": None}))
    assert [[dlg.table.item(r, c).text() for c in range(4)] for r in range(2)] == [
        ["H.1", "export_x", "New", "7,000"], ["H.1", "export_x", "Other", "unknown"]]
    assert not dlg.add(hunt(rows={"New": 7000, "Other": None}))  # the next poll reports it again
    assert dlg.add(hunt("H.2")) and dlg.counts[-1] == 3


def test_skipping_everything_exports_nothing(dlg):
    dlg.add(hunt(rows={"A": 1, "B": 2}))
    dlg.skip("H.1", ["A"])
    dlg.skip("H.1", ["B"])
    assert dlg.skips == [("H.1", "export_x", ["A"], False), ("H.1", "export_x", ["B"], True)]
    assert dlg.exports == [] and dlg.count() == 0


def test_skipping_the_rest_of_a_mapped_hunt_exports_it(dlg):
    dlg.add(hunt(exportable=True))
    dlg.skip("H.1", ["New"])
    assert dlg.skips[0][3] is False and dlg.exports == [("H.1", True)]


def test_a_new_mapping_settles_every_hunt_that_needs_it(dlg):
    dlg.add(hunt("H.1"))
    dlg.add(hunt("H.2", {"New": 1, "Other": 2}))
    dlg.add(hunt("H.3", {"New": 1}, exported=True))
    dlg.recheck(["New"])
    assert dlg.pairs() == [("H.2", "Other")]
    assert dlg.exports == [("H.1", True), ("H.3", False)]  # H.3 was exported before: export it again
    dlg.skip("H.2", ["Other"])
    assert dlg.skips[-1][3] is False and dlg.exports[-1] == ("H.2", True)


def test_a_poll_that_started_before_a_skip_does_not_bring_it_back(dlg):
    dlg.add(hunt())
    dlg.skip_all()
    assert not dlg.add(hunt()) and dlg.count() == 0
    dlg.forget("H.1")  # Undo skip
    assert dlg.add(hunt()) and dlg.count() == 1


def test_closing_decides_nothing(dlg):
    dlg.add(hunt())
    dlg.show()
    dlg.reject()
    assert dlg.count() == 1 and dlg.skips == [] and dlg.exports == []


def test_an_exported_hunt_is_removed(dlg):
    dlg.add(hunt())
    dlg.remove_hunt("H.1")
    assert dlg.count() == 0 and dlg.counts[-1] == 0
