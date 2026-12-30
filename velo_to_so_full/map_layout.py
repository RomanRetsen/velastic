# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Where the user put things on the network map, and what they drew on it, in
network_map_layout.json. Laid over the automatic layout of network_map.py. No
Qt here."""
import json
import math
import os
from dataclasses import dataclass, field, replace
from pathlib import Path

from mappings import atomic_write
from network_map import HUB_RADIUS, MARGIN, Layout, NetworkMap, Spot

DEFAULT_LAYOUT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "network_map_layout.json")
SYMBOLS = ("router", "switch", "firewall")  # also for a device that was found
KINDS = (*SYMBOLS, "internet", "note")
UNKNOWN = ""  # stands for a subnet: the hosts under "Subnet unknown", with their title


class MapLayoutError(ValueError):
    pass


@dataclass(frozen=True)
class SavedLayout:
    hubs: dict = field(default_factory=dict)   # subnet or UNKNOWN -> (x, y)
    nodes: dict = field(default_factory=dict)  # client ID or MAC -> (subnet it is drawn at, x and y from there)
    items: dict = field(default_factory=dict)  # "item:1" -> (kind, label, x, y), drawn by hand
    lines: tuple = ()  # (end, end): a subnet, client ID, MAC or item each, in sorted order
    symbols: dict = field(default_factory=dict)  # MAC -> one of SYMBOLS
    subnet_lines: bool = True  # show the links to the subnets


def _numbers(values) -> tuple:
    x, y = values
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError("a position isn't a number")
    return float(x), float(y)


def _item(key: str, item: list) -> tuple:
    kind, label, *spot = item
    int(key.removeprefix("item:"))  # add_item() counts on from it
    return _one_of(KINDS, kind), str(label), *_numbers(spot)


def _one_of(kinds: tuple, kind: str) -> str:
    if kind not in kinds:
        raise ValueError(f"unknown kind {kind!r}")
    return kind


def _line(first: str, second: str) -> tuple:
    return tuple(sorted((str(first), str(second))))


def load_layout(path: str) -> SavedLayout:
    """Raises MapLayoutError for a damaged file: taking it as empty would lose
    it at the next move."""
    if not Path(path).exists():
        return SavedLayout()
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return SavedLayout({str(subnet): _numbers(spot) for subnet, spot in data["subnets"].items()},
                           {str(key): (str(subnet), *_numbers(spot))
                            for key, (subnet, *spot) in data["nodes"].items()},
                           {key: _item(key, item) for key, item in data.get("items", {}).items()},
                           tuple(_line(*ends) for ends in data.get("lines", [])),
                           {mac: _one_of(SYMBOLS, kind) for mac, kind in data.get("symbols", {}).items()},
                           bool(data.get("subnet_lines", True)))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise MapLayoutError(f"cannot read {path}: {type(exc).__name__}: {exc}") from None


def save_layout(path: str, saved: SavedLayout) -> None:
    """Readable by its owner only: it lists subnets, clients and MAC addresses."""
    text = json.dumps({"subnets": saved.hubs, "nodes": saved.nodes, "items": saved.items, "lines": saved.lines,
                       "symbols": saved.symbols, "subnet_lines": saved.subnet_lines}, indent=1, ensure_ascii=False)
    atomic_write(Path(path), text + "\n", new_mode=0o600)


def home(network: NetworkMap, key: str) -> str:
    """The subnet a host or device is drawn at."""
    node = network.hosts.get(key) or network.devices[key]
    return node.subnets[0] if node.subnets else UNKNOWN


def _origins(layout: Layout) -> dict:
    return {**layout.hubs, **({UNKNOWN: layout.unknown_title} if layout.unknown_title else {})}


def _fixed(saved: SavedLayout, layout: Layout) -> dict:
    """Every subnet where it is now: otherwise opening one would shift the
    others under what the user arranged."""
    return {**saved.hubs, **{subnet: (round(spot.x, 1), round(spot.y, 1))
                             for subnet, spot in _origins(layout).items()}}


def moved(saved: SavedLayout, layout: Layout, network: NetworkMap, key: str, dx: float, dy: float) -> SavedLayout:
    """`key`, a subnet, client ID, MAC or drawn item, was dragged by (dx, dy)
    in `layout`."""
    origins, hubs = _origins(layout), _fixed(saved, layout)
    if key in saved.items:
        kind, label, x, y = saved.items[key]
        items = {**saved.items, key: (kind, label, round(x + dx, 1), round(y + dy, 1))}
        return replace(saved, hubs=hubs, items=items)
    if key in origins:
        hubs[key] = (round(origins[key].x + dx, 1), round(origins[key].y + dy, 1))
        return replace(saved, hubs=hubs)
    spot, subnet = {**layout.hosts, **layout.devices}[key], home(network, key)
    offset = (round(spot.x + dx - origins[subnet].x, 1), round(spot.y + dy - origins[subnet].y, 1))
    return replace(saved, hubs=hubs, nodes={**saved.nodes, key: (subnet, *offset)})


def without_positions(saved: SavedLayout) -> SavedLayout:
    """Back to the automatic layout, with everything that was drawn."""
    return replace(saved, hubs={}, nodes={})


def add_item(saved: SavedLayout, layout: Layout, kind: str, label: str, x: float, y: float) -> SavedLayout:
    number = max((int(key.removeprefix("item:")) for key in saved.items), default=0) + 1
    return replace(saved, hubs=_fixed(saved, layout),
                   items={**saved.items, f"item:{number}": (kind, label, round(x, 1), round(y, 1))})


def rename(saved: SavedLayout, key: str, label: str) -> SavedLayout:
    kind, _label, *spot = saved.items[key]
    return replace(saved, items={**saved.items, key: (kind, label, *spot)})


def remove(saved: SavedLayout, key: str) -> SavedLayout:
    """A drawn item, with its lines."""
    return replace(saved, items={k: item for k, item in saved.items.items() if k != key},
                   lines=tuple(line for line in saved.lines if key not in line))


def connect(saved: SavedLayout, first: str, second: str) -> SavedLayout:
    line = _line(first, second)
    return saved if first == second or line in saved.lines else replace(saved, lines=(*saved.lines, line))


def disconnect(saved: SavedLayout, line: tuple) -> SavedLayout:
    return replace(saved, lines=tuple(other for other in saved.lines if other != line))


def show_as(saved: SavedLayout, mac: str, kind: str | None) -> SavedLayout:
    symbols = {m: k for m, k in saved.symbols.items() if m != mac}
    return replace(saved, symbols={**symbols, mac: kind} if kind else symbols)


def visible_lines(saved: SavedLayout, layout: Layout) -> list:
    """The drawn lines with both ends on the map."""
    shown = {*layout.hubs, *layout.hosts, *layout.devices, *saved.items}
    return [line for line in saved.lines if shown.issuperset(line)]


def place(layout: Layout, network: NetworkMap, saved: SavedLayout) -> Layout:
    """The automatic layout with the user's positions. Subnets found since the
    last move go below everything else."""
    if not saved.hubs:
        return layout
    automatic, offsets = _origins(layout), {subnet: {} for subnet in _origins(layout)}
    for key, spot in {**layout.hosts, **layout.devices}.items():
        subnet = home(network, key)
        at, *offset = saved.nodes.get(key, (None,))
        if at != subnet:  # not moved, or since then in another subnet
            offset = spot.x - automatic[subnet].x, spot.y - automatic[subnet].y
        offsets[subnet][key] = offset
    origins = {subnet: Spot(*saved.hubs[subnet]) for subnet in automatic if subnet in saved.hubs}
    bottom = max((spot.y + max([HUB_RADIUS, *(dy for _dx, dy in offsets[subnet].values())])
                  for subnet, spot in origins.items()), default=0.0)
    bottom = max([bottom, *(y for _kind, _label, _x, y in saved.items.values())]) + MARGIN
    start = left = min((spot.x for spot in origins.values()), default=0.0)
    height = 0.0
    for subnet in automatic:
        if subnet in origins:
            continue
        if subnet == UNKNOWN:  # the last one
            origins[subnet] = Spot(start, bottom + height)
            continue
        reach = max([HUB_RADIUS, *(math.hypot(*offset) for offset in offsets[subnet].values())]) + MARGIN
        origins[subnet] = Spot(left + reach, bottom + reach)
        left, height = left + 2 * reach, max(height, 2 * reach)
    spots = {key: Spot(origins[subnet].x + dx, origins[subnet].y + dy, label_above=subnet != UNKNOWN and dy < -1)
             for subnet, keys in offsets.items() for key, (dx, dy) in keys.items()}
    return replace(layout, hubs={subnet: origins[subnet] for subnet in layout.hubs},
                   hosts={key: spots[key] for key in layout.hosts},
                   devices={key: spots[key] for key in layout.devices}, unknown_title=origins.get(UNKNOWN))
