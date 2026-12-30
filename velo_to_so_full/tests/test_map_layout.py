# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import json
import stat

import pytest

import map_layout as ml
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
    data = json.loads(path.read_text())
    assert data["subnets"] == {A: [1.0, 2.0]} and data["nodes"] == {"C.1": [A, 3.0, 4.0]}


# ---- drawn by hand -----------------------------------------------------------

def test_items_and_lines_are_added_changed_and_removed(tmp_path):
    net = network()
    layout = drawn(net)
    saved = ml.add_item(SavedLayout(), layout, "router", "Main", 10, 20)
    assert saved.items == {"item:1": ("router", "Main", 10, 20)} and set(saved.hubs) == {A, B, ""}
    saved = ml.add_item(saved, layout, "note", "Rack 2\nfloor 1", 0, 0)
    saved = ml.connect(ml.connect(saved, "item:1", "C.1"), A, "item:1")
    assert ml.connect(saved, "C.1", "item:1") == saved  # the same pair once, whatever the order
    assert ml.connect(saved, "C.1", "C.1") == saved
    saved = ml.show_as(ml.rename(saved, "item:1", "Core"), "40:48:6e:00:00:01", "router")
    path = str(tmp_path / "layout.json")
    save_layout(path, saved)
    assert load_layout(path) == saved and saved.items["item:1"][1] == "Core"
    assert ml.disconnect(saved, ("C.1", "item:1")).lines == ml.connect(SavedLayout(), "item:1", A).lines
    gone = ml.remove(saved, "item:1")
    assert set(gone.items) == {"item:2"} and gone.lines == ()
    assert ml.show_as(saved, "40:48:6e:00:00:01", None).symbols == {}


def test_a_drawn_item_moves_and_reset_keeps_the_drawing():
    net = network()
    layout = drawn(net)
    saved = ml.connect(ml.add_item(SavedLayout(), layout, "switch", "S", 10, 20), "item:1", "C.1")
    saved = moved(saved, layout, net, "item:1", 5, -5)
    assert saved.items["item:1"] == ("switch", "S", 15, 15) and saved.lines
    saved = moved(saved, layout, net, "C.1", 5, 5)
    assert saved.items and saved.lines  # a move forgets no drawing
    reset = ml.without_positions(saved)
    assert reset.hubs == {} and reset.nodes == {} and reset.items == saved.items and reset.lines == saved.lines


def test_lines_with_a_missing_end_are_kept_but_not_shown():
    net = network()
    saved = ml.add_item(SavedLayout(), drawn(net), "router", "R", 0, 0)
    for end in ("C.1", "C.gone", A):
        saved = ml.connect(saved, "item:1", end)
    assert len(ml.visible_lines(saved, drawn(net, saved))) == 2
    assert len(ml.visible_lines(saved, drawn(net, saved, expanded=set()))) == 1  # C.1's subnet is closed
    assert len(saved.lines) == 3


def test_a_new_subnet_goes_below_the_drawn_items_too():
    net = network()
    saved = ml.add_item(SavedLayout(), drawn(net), "router", "R", 0, 5000)
    assert drawn(network(**{"C.new": [row("10.0.5.1")]}), saved).hosts["C.new"].y > 5000


def test_a_file_without_drawings_still_loads(tmp_path):
    path = tmp_path / "layout.json"
    path.write_text('{"subnets": {}, "nodes": {}}')
    assert load_layout(str(path)) == SavedLayout()


@pytest.mark.parametrize("more", ['"items": {"item:1": ["spaceship", "x", 1, 2]}',
                                  '"items": {"item:x": ["note", "x", 1, 2]}',
                                  '"items": {"item:1": ["note", "x", 1]}', '"lines": [["a"]]', '"lines": 3',
                                  '"symbols": {"m": "cloud"}'])
def test_a_damaged_drawing_is_an_error(tmp_path, more):
    path = tmp_path / "layout.json"
    path.write_text('{"subnets": {}, "nodes": {}, ' + more + "}")
    with pytest.raises(MapLayoutError, match="cannot read"):
        load_layout(str(path))
