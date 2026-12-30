# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import json
import stat

import pytest

import network_map as nm
from map_layout import MapLayoutError, SavedLayout, load_layout, moved, place, save_layout
from tests.test_network_map import make, many, row

A, B = "10.0.0.0/24", "10.1.0.0/24"


def network(**more):
    return make({"C.1": [row("10.0.0.1")], "C.2": [row("10.0.0.2")], "C.3": [row("10.1.0.3")], "C.lost": None, **more})


def drawn(net, saved=SavedLayout(), expanded=None):
    return place(nm.layout(net, nm.default_expanded(net) if expanded is None else expanded), net, saved)


def at(spot):
    return spot.x, spot.y


def close(first, second):
    return at(first) == pytest.approx(at(second), abs=0.11)  # the file has one decimal


def test_nothing_saved_leaves_the_automatic_layout():
    net = network()
    assert drawn(net) == nm.layout(net, nm.default_expanded(net))


def test_a_moved_host_is_where_it_was_put_and_nothing_else_moves():
    net, before = network(), drawn(network())
    after = drawn(net, moved(SavedLayout(), before, net, "C.1", 300, -40))
    assert at(after.hosts["C.1"]) == pytest.approx((before.hosts["C.1"].x + 300, before.hosts["C.1"].y - 40), abs=0.11)
    for spots in ("hubs", "hosts"):
        for key, spot in getattr(before, spots).items():
            assert key == "C.1" or close(getattr(after, spots)[key], spot)
    assert close(after.unknown_title, before.unknown_title)


def test_a_subnet_takes_its_hosts_along():
    net, before = network(), drawn(network())
    after = drawn(net, moved(SavedLayout(), before, net, A, 500, 600))
    for key in ("C.1", "C.2"):
        assert at(after.hosts[key]) == pytest.approx((before.hosts[key].x + 500, before.hosts[key].y + 600), abs=0.11)
    assert close(after.hosts["C.3"], before.hosts["C.3"]) and close(after.hubs[B], before.hubs[B])


def test_the_hosts_without_a_subnet_and_their_title_move_too():
    net, before = network(), drawn(network())
    saved = moved(SavedLayout(), before, net, "C.lost", 10, 20)
    saved = moved(saved, drawn(net, saved), net, "", 100, 0)
    after = drawn(net, saved)
    assert at(after.unknown_title) == pytest.approx((before.unknown_title.x + 100, before.unknown_title.y), abs=0.11)
    assert at(after.hosts["C.lost"]) == pytest.approx(
        (before.hosts["C.lost"].x + 110, before.hosts["C.lost"].y + 20), abs=0.11)


def test_opening_a_subnet_does_not_shift_the_others_after_a_move():
    net = network(**many(40, "10.9.0"))
    big = "10.9.0.0/16"
    before = drawn(net)
    saved = moved(SavedLayout(), before, net, "C.1", 5, 5)
    opened = drawn(net, saved, {A, B, big})
    assert len(opened.hosts) == 44
    assert all(close(opened.hubs[subnet], before.hubs[subnet]) for subnet in (A, B, big))


def test_a_new_subnet_goes_below_everything():
    net = network()
    saved = moved(SavedLayout(), drawn(net), net, "C.1", 0, 900)
    grown = network(**{"C.new": [row("10.0.5.1")], "C.new2": [row("10.0.6.1")]})  # sorts between the others
    after = drawn(grown, saved)
    old = [spot for key, spot in {**after.hosts, **after.hubs}.items() if key in ("C.1", "C.2", "C.3", "C.lost", A, B)]
    new = [after.hubs["10.0.5.0/24"], after.hosts["C.new"], after.hubs["10.0.6.0/24"], after.hosts["C.new2"]]
    assert min(spot.y for spot in new) > max(spot.y for spot in old)
    assert abs(new[0].x - new[2].x) > 2 * nm.HUB_RADIUS


def test_a_host_in_another_subnet_gets_an_automatic_place():
    net = network()
    saved = moved(SavedLayout(), drawn(net), net, "C.1", 777, 0)
    after = drawn(network(**{"C.1": [row("10.1.0.1")]}), saved)
    hub, host = after.hubs[B], after.hosts["C.1"]
    assert abs(host.x - hub.x) <= nm.FIRST_RING + 1


def test_the_label_is_on_the_outer_side_after_a_move():
    net = network()
    before = drawn(net)
    hub, host = before.hubs[A], before.hosts["C.1"]
    for y, above in ((-200, True), (200, False)):
        after = drawn(net, moved(SavedLayout(), before, net, "C.1", 0, hub.y + y - host.y))
        assert after.hosts["C.1"].label_above is above


def test_the_file_keeps_everything_also_for_clients_that_are_gone(tmp_path):
    path = tmp_path / "layout.json"
    assert load_layout(str(path)) == SavedLayout()
    net = network()
    saved = moved(SavedLayout(), drawn(net), net, "C.3", 50, 0)
    save_layout(str(path), saved)
    assert load_layout(str(path)) == saved and stat.S_IMODE(path.stat().st_mode) == 0o600
    smaller = make({"C.1": [row("10.0.0.1")]})
    again = moved(saved, drawn(smaller, saved), smaller, "C.1", 1, 1)
    assert again.nodes["C.3"] == saved.nodes["C.3"] and again.hubs[B] == saved.hubs[B]


@pytest.mark.parametrize("text", [
    "", "{", "[]", "{}", '{"subnets": {}, "nodes": []}', '{"subnets": {"a": [1]}, "nodes": {}}',
    '{"subnets": {"a": [1, "x"]}, "nodes": {}}', '{"subnets": {"a": [1, NaN]}, "nodes": {}}',
    '{"subnets": {}, "nodes": {"C.1": ["a", 2]}}'])
def test_a_damaged_file_is_an_error(tmp_path, text):
    path = tmp_path / "layout.json"
    path.write_text(text)
    with pytest.raises(MapLayoutError, match="cannot read"):
        load_layout(str(path))


def test_the_file_is_readable_json(tmp_path):
    path = tmp_path / "layout.json"
    save_layout(str(path), SavedLayout({A: (1.0, 2.0)}, {"C.1": (A, 3.0, 4.0)}))
    assert json.loads(path.read_text()) == {"subnets": {A: [1.0, 2.0]}, "nodes": {"C.1": [A, 3.0, 4.0]}}
