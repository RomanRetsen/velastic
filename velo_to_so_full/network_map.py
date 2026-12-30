# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The network map without its window: which client is in which IPv4 subnet,
which devices there have no agent, and where each one is drawn. No Qt and no
network access here."""
import datetime
import ipaddress
import math
import re
from dataclasses import dataclass, field, replace
from fnmatch import fnmatchcase

from velociraptor import ONLINE_WINDOW

# Interfaces that exist only inside one host (lower case). Drawn, they would
# put every Docker host in the same 172.17.0.0/16.
VIRTUAL_INTERFACES = ("docker*", "br-*", "veth*", "virbr*", "vmnet*", "vmware network adapter*",
                      "virtualbox host-only*")
# Windows' vEthernet adapters aren't Linux's veth*: only these are internal. An
# external Hyper-V switch carries the host's real LAN address.
INTERNAL_VETHERNET = ("vethernet (default switch)*", "vethernet (wsl*")
COLLAPSE_ABOVE = 30  # hosts and devices; a larger subnet starts collapsed


@dataclass(frozen=True)
class Address:
    interface: str
    ip: str
    mac: str
    subnet: str  # "10.0.5.0/24", or "" if not drawn
    reason: str  # why it isn't drawn, or ""


@dataclass(frozen=True)
class Host:
    client_id: str
    name: str
    os: str
    release: str
    last_ip: str
    age: float | None  # seconds since last seen
    addresses: tuple = ()
    collected: float | None = None  # start of the hunt the addresses come from

    @property
    def online(self) -> bool:
        return self.age is not None and self.age <= ONLINE_WINDOW

    @property
    def subnets(self) -> tuple:
        return tuple(sorted({a.subnet for a in self.addresses if a.subnet}, key=ipaddress.ip_network))

    @property
    def unknown_reason(self) -> str:
        if self.subnets:
            return ""
        return "no interface data" if self.collected is None else "no usable address"


@dataclass(frozen=True)
class Device:
    """Something in a client's ARP cache that isn't a client itself."""
    mac: str
    ips: tuple
    subnets: tuple
    seen_by: tuple  # client IDs
    collected: float  # start of the newest hunt that saw it
    warnings: tuple = ()
    name: str = ""  # given by the user, who recognised it

    @property
    def known(self) -> bool:
        return bool(self.name)


@dataclass(frozen=True)
class NetworkMap:
    hosts: dict    # client ID -> Host
    subnets: dict  # "10.0.5.0/24" -> [client ID], both in order
    unknown: list  # client IDs without a subnet
    failed_hunts: int = 0
    devices: dict = field(default_factory=dict)  # MAC -> Device, in address order
    arp_clients: int = 0     # clients whose ARP cache was used
    arp_unusable: int = 0    # clients whose ARP cache wasn't: their own subnets are unknown

    def devices_in(self, subnet: str) -> list:
        return [mac for mac, device in self.devices.items() if subnet in device.subnets]


def _prefix_length(mask) -> int | None:
    """24 for "ffffff00", Velociraptor's form of an IPv4 mask; None if invalid."""
    try:
        bits = f"{int(str(mask), 16):032b}"
    except ValueError:
        return None
    if len(str(mask)) != 8 or "01" in bits or "1" not in bits:
        return None
    return bits.count("1")


def _is_virtual(interface: str) -> bool:
    name = interface.lower()
    patterns = INTERNAL_VETHERNET if name.startswith("vethernet") else VIRTUAL_INTERFACES
    return any(fnmatchcase(name, pattern) for pattern in patterns)


def _address(row: dict) -> Address:
    name, ip_text = str(row.get("Name") or ""), str(row["IP"])
    subnet = reason = ""
    try:
        ip = ipaddress.ip_address(ip_text.partition("%")[0])
    except ValueError:
        ip, reason = None, "invalid address"
    if ip:
        prefix = _prefix_length(row.get("Mask")) if ip.version == 4 else None
        if ip.is_loopback:
            reason = "loopback"
        elif ip.is_link_local:
            reason = "link-local"
        elif ip.version == 6:
            reason = "IPv6"
        elif "up" not in str(row.get("Flags") or "").split("|"):
            reason = "interface down"
        elif _is_virtual(name):
            reason = "virtual interface"
        elif prefix is None:
            reason = "invalid mask"
        elif prefix == 32:
            reason = "single address (/32)"
        else:
            subnet = str(ipaddress.ip_network(f"{ip}/{prefix}", strict=False))
    return Address(name, ip_text, str(row.get("HardwareAddr") or ""), subnet, reason)


def _mac(value) -> str:
    """"aa:bb:cc:dd:ee:ff" from any usual form; "" for none, or for a broadcast
    or multicast address, which belongs to no single device."""
    digits = re.sub(r"[-:.]", "", str(value or "")).lower()
    if not re.fullmatch(r"[0-9a-f]{12}", digits) or digits == "0" * 12 or int(digits[1], 16) & 1:
        return ""
    return ":".join(digits[i:i + 2] for i in range(0, 12, 2))


def _neighbour(row: dict) -> tuple | None:
    """(IPv4 address, MAC, interface) of an ARP cache row, or None if it says nothing."""
    if row.get("RemoteAddress"):  # Windows.Network.ArpCache
        ip, mac, interface = row["RemoteAddress"], row.get("RemoteMACAddress"), row.get("InterfaceAlias")
        if row.get("State") in ("Unreachable", "Incomplete"):
            return None
    else:  # Linux.Proc.Arp
        # It splits lines at three spaces, but after a 15-character address there
        # are only two: then the first column holds two values and the others
        # move up. Joined and split again, both kinds come out right.
        columns = ("IP_address", "HW_type", "Flags", "HW_address", "Mask", "Device")
        values = " ".join(str(row.get(column) or "") for column in columns).split()
        if len(values) != len(columns):
            return None
        ip, _type, flags, mac, _mask, interface = values
        if flags == "0x0":  # asked for, never answered
            return None
    try:
        address = ipaddress.IPv4Address(ip)
    except ValueError:
        return None
    mac = _mac(mac)
    return (address, mac, interface) if mac else None


def _find_devices(hosts: dict, client_macs: set, neighbours: dict) -> dict:
    """{MAC: Device} of everything the clients saw that isn't a client."""
    owners = {}  # IP -> the client known to have it
    unmeasured = {h.last_ip for h in hosts.values() if h.collected is None and h.last_ip}
    for host in hosts.values():
        owners.update((a.ip, host) for a in host.addresses if a.subnet)
    client_macs, seen = set(client_macs), {}
    for client_id, (rows, collected) in neighbours.items():
        networks = [(a.interface, ipaddress.ip_network(a.subnet)) for a in hosts[client_id].addresses if a.subnet]
        for ip, mac, interface in filter(None, map(_neighbour, rows)):
            # Only what is in the client's own subnet on that interface: this
            # leaves out multicast, and containers behind a virtual interface.
            network = next((n for name, n in networks if name == interface and ip in n), None)
            if network is None or (network.prefixlen < 31 and ip == network.broadcast_address):
                continue
            if str(ip) in unmeasured:  # that client's MAC isn't known yet: this is it
                client_macs.add(mac)
            seen.setdefault(mac, []).append((ip, str(network), client_id, collected))
    devices = []
    for mac, sightings in seen.items():
        if mac in client_macs:
            continue
        ips = sorted({ip for ip, *_ in sightings})
        devices.append(Device(
            mac, tuple(map(str, ips)), tuple(sorted({s[1] for s in sightings}, key=ipaddress.ip_network)),
            tuple(sorted({s[2] for s in sightings}, key=lambda c: (hosts[c].name.lower(), c))),
            max(s[3] for s in sightings),
            tuple(f"{ip} is also the address of {owners[str(ip)].name}: a reused DHCP address, or a device "
                  "using that client's address" for ip in ips if str(ip) in owners)))
    devices.sort(key=lambda d: (ipaddress.ip_address(d.ips[0]), d.mac))
    return {device.mac: device for device in devices}


def with_names(network: NetworkMap, names: dict) -> NetworkMap:
    """The map with the user's names, {MAC: name}, on its devices."""
    return replace(network, devices={mac: replace(device, name=names.get(mac, ""))
                                     for mac, device in network.devices.items()})


def build_map(clients: list, interfaces: dict, failed_hunts: int = 0, neighbours: dict | None = None) -> NetworkMap:
    """From velociraptor.client_list(), and newest_rows() of the interface and
    the ARP artifacts."""
    hosts, client_macs = {}, set()
    for client in sorted(clients, key=lambda c: (c["name"].lower(), c["client_id"])):
        rows, collected = interfaces.get(client["client_id"], ((), None))
        addresses = tuple(_address(row) for row in rows if row.get("IP"))
        client_macs |= {_mac(row.get("HardwareAddr")) for row in rows}  # also adapters without an address
        hosts[client["client_id"]] = Host(**client, addresses=addresses, collected=collected)
    members = {}
    for host in hosts.values():
        for subnet in host.subnets:
            members.setdefault(subnet, []).append(host.client_id)
    neighbours = neighbours or {}
    usable = {client_id: found for client_id, found in neighbours.items() if hosts[client_id].subnets}
    return NetworkMap(hosts, {s: members[s] for s in sorted(members, key=ipaddress.ip_network)},
                      [h.client_id for h in hosts.values() if not h.subnets], failed_hunts,
                      _find_devices(hosts, client_macs, usable), len(usable), len(neighbours) - len(usable))


# ---- text --------------------------------------------------------------------

def _count(n: int, noun: str) -> str:
    return f"{n:,} {noun}{'' if n == 1 else 's'}"


def _day(timestamp: float) -> str:
    return datetime.datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d")


def summary(network: NetworkMap) -> str:
    if not network.hosts:
        return "The server lists no clients."
    text = (f"{_count(len(network.hosts), 'client')}, {_count(len(network.subnets), 'subnet')}, "
            f"{len(network.unknown):,} with unknown subnet")
    if network.arp_clients:
        text += f", {_count(len(network.devices), 'device')} without agent"
        known = sum(device.known for device in network.devices.values())
        text += f" ({known:,} known)." if known else "."
    else:
        text += ". Devices without an agent: no data yet."
    if network.arp_unusable:
        text += f" The ARP cache of {_count(network.arp_unusable, 'client')} isn't used: subnet unknown."
    days = sorted({_day(h.collected) for h in network.hosts.values() if h.collected is not None})
    if not days:
        text += " No interface data yet."
    elif len(days) == 1:
        text += f" Interface data from {days[0]}."
    else:
        text += f" Interface data from {days[0]} to {days[-1]}."
    if network.failed_hunts:
        text += f" Incomplete: {_count(network.failed_hunts, 'hunt')} could not be read (see the log)."
    return text


def _ago(seconds: float | None) -> str:
    if seconds is None:
        return "unknown"
    for size, noun in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            return f"{_count(int(seconds // size), noun)} ago"
    return "now"


def details(host: Host) -> str:
    lines = [host.name, host.client_id, "",
             f"OS: {host.release or host.os or 'unknown'}",
             f"Status: {'online' if host.online else 'offline'}, last seen {_ago(host.age)}",
             f"Last connected from: {host.last_ip or 'unknown'}", ""]
    if host.collected is None:
        return "\n".join(lines + ["No interface data."])
    lines.append(f"Addresses, collected {_day(host.collected)}:")
    for address in host.addresses:
        lines += ["", address.ip, f"  {address.interface}", f"  {address.mac or 'no MAC'}",
                  f"  {address.subnet or 'not drawn: ' + address.reason}"]
    return "\n".join(lines)


def device_details(device: Device, network: NetworkMap) -> str:
    lines = [device.name or "Unknown device", "No Velociraptor agent", ""]
    lines += [f"IP: {ip}" for ip in device.ips]
    lines.append(f"MAC: {device.mac}")
    if int(device.mac[1], 16) & 2:
        lines.append("  random or virtual MAC (phone, VM)")
    lines += [f"Subnet: {subnet}" for subnet in device.subnets]
    for warning in device.warnings:
        lines += ["", f"Warning: {warning}."]
    lines += ["", f"In the ARP cache of, {_day(device.collected)}:"]
    return "\n".join(lines + [f"  {network.hosts[client_id].name}" for client_id in device.seen_by])


def unknown_devices(network: NetworkMap) -> str:
    """The devices still to be looked into, as text to copy."""
    unknown = [device for device in network.devices.values() if not device.known]
    if not unknown:
        return ""
    lines = [f"{_count(len(unknown), 'unknown device')} without agent:"]
    for device in unknown:
        lines += ["", ", ".join(device.ips) + ("  (!)" if device.warnings else ""), f"  {device.mac}",
                  f"  seen by {_count(len(device.seen_by), 'client')}"]
    return "\n".join(lines)


def device_search_text(device: Device) -> str:
    return " ".join([device.name or "no agent", device.mac, *device.ips, *device.subnets])


def search_text(host: Host) -> str:
    return " ".join([host.name, host.client_id, host.last_ip, *host.subnets, *(a.ip for a in host.addresses)])


# ---- table -------------------------------------------------------------------

COLUMNS = ("Name", "Type", "OS", "Online", "IP", "MAC", "Subnet", "Interface", "Not drawn because",
           "Last connected from", "Last seen", "Seen by", "Collected", "ID")


@dataclass(frozen=True)
class TableRow:
    node: tuple    # ("host", client ID) or ("device", MAC), as on the map
    values: tuple  # text, one per COLUMNS


def _row(node: tuple, **values) -> TableRow:
    return TableRow(node, tuple(values.get(column.lower().replace(" ", "_"), "") for column in COLUMNS))


def table_rows(network: NetworkMap, now: float) -> list:
    """One row per address, of clients and then of devices; a client without
    any gets one too. `now`: when the network was read, for the last-seen times."""
    rows = []
    for host in network.hosts.values():
        seen = "" if host.age is None else f"{datetime.datetime.fromtimestamp(now - host.age):%Y-%m-%d %H:%M:%S}"
        for address in host.addresses or (Address("", "", "", "", host.unknown_reason),):
            rows.append(_row(
                ("host", host.client_id), name=host.name, type="client", os=host.os,
                online="yes" if host.online else "no", ip=address.ip, mac=address.mac, subnet=address.subnet,
                interface=address.interface, not_drawn_because=address.reason, last_connected_from=host.last_ip,
                last_seen=seen, collected="" if host.collected is None else _day(host.collected), id=host.client_id))
    for device in network.devices.values():
        for ip in device.ips:
            for subnet in device.subnets:  # clients with different masks put one address in several
                if ipaddress.ip_address(ip) in ipaddress.ip_network(subnet):
                    rows.append(_row(
                        ("device", device.mac), name=device.name,
                        type="no agent, known" if device.known else "no agent", ip=ip, mac=device.mac, subnet=subnet,
                        seen_by="; ".join(network.hosts[client_id].name for client_id in device.seen_by),
                        collected=_day(device.collected)))
    return rows


def sort_key(column: str, value: str) -> str:
    """Text that sorts addresses by number: 10.0.0.2 before 10.0.0.10."""
    if column in ("IP", "Subnet") and value:
        address, _, prefix = value.partition("/")
        try:
            ip = ipaddress.ip_address(address.partition("%")[0])
        except ValueError:
            return f"9 {value}"  # after the valid ones
        return f"{ip.version} {int(ip):039d} {prefix:0>3}"
    return value.lower()


# ---- layout ------------------------------------------------------------------

HUB_RADIUS = 52
FIRST_RING = 190      # radius of the innermost ring of hosts
RING_GAP = 135        # wider than a label, so rings don't collide at the sides
HOST_SPACING = 125    # along a ring, and between columns of unknown hosts
ROW_SPACING = 90
LINK_CLEARANCE = 45   # between a node and someone else's link
MARGIN = 80           # room for the labels around a subnet


@dataclass(frozen=True)
class Spot:
    x: float
    y: float
    label_above: bool = False  # on the outer side, so links don't cross it


@dataclass(frozen=True)
class Layout:
    hubs: dict   # subnet -> Spot
    hosts: dict  # client ID -> Spot; hosts of a collapsed subnet are missing
    devices: dict  # MAC -> Spot; likewise
    unknown_title: Spot | None


def default_expanded(network: NetworkMap) -> set:
    return {subnet for subnet, members in network.subnets.items()
            if len(members) + len(network.devices_in(subnet)) <= COLLAPSE_ABOVE}


def _ring_slots(count: int) -> list:
    """(x, y) of `count` hosts around (0, 0), in rings filled from the inside."""
    slots, radius = [], FIRST_RING
    while count > 0:
        n = min(count, int(2 * math.pi * radius / HOST_SPACING))
        slots += [(radius * math.cos(a), radius * math.sin(a))
                  for a in (2 * math.pi * i / n - math.pi / 2 for i in range(n))]
        count -= n
        radius += RING_GAP
    return slots


def _distance(point: tuple, start: tuple, end: tuple) -> float:
    """From a point to the line between two others."""
    (px, py), (ax, ay), (bx, by) = point, start, end
    length = math.dist(start, end)
    along = max(0.0, min(1.0, ((px - ax) * (bx - ax) + (py - ay) * (by - ay)) / length ** 2)) if length else 0.0
    return math.dist(point, (ax + along * (bx - ax), ay + along * (by - ay)))


def layout(network: NetworkMap, expanded) -> Layout:
    """Subnets on a grid in address order, each with its hosts and then its
    devices in rings around it. Each is drawn once, at its first subnet, and
    always if it is in several; those get the places nearest to their other
    subnets, and the rest keep off their links: a device on such a line would
    look like part of the connection. The same input always gives the same
    picture."""
    shown = {subnet: [] for subnet in network.subnets}
    nodes = {**{h.client_id: h.subnets for h in network.hosts.values()},
             **{d.mac: d.subnets for d in network.devices.values()}}
    for key, subnets in nodes.items():
        if subnets and (len(subnets) > 1 or subnets[0] in expanded):
            shown[subnets[0]].append(key)
    crossing = {subnet: 0 for subnet in shown}  # links that may run through a subnet's rings
    for subnets in nodes.values():
        for subnet in subnets if len(subnets) > 1 else ():
            crossing[subnet] += 1
    slots = {subnet: _ring_slots(len(keys) + 2 * crossing[subnet] if keys else 0) for subnet, keys in shown.items()}
    reach = {subnet: max([HUB_RADIUS, *(math.hypot(*slot) for slot in places)]) + MARGIN
             for subnet, places in slots.items()}

    hubs, top, names = {}, 0.0, list(network.subnets)
    columns = math.ceil(math.sqrt(len(names))) or 1
    for start in range(0, len(names), columns):
        row = names[start:start + columns]
        height, left = max(reach[s] for s in row), 0.0
        for subnet in row:
            hubs[subnet] = Spot(left + reach[subnet], top + height)
            left += 2 * reach[subnet]
        top += 2 * height

    spots, links = {}, []

    def place(key: str, subnet: str, index: int) -> None:
        dx, dy = slots[subnet].pop(index)
        spots[key] = Spot(hubs[subnet].x + dx, hubs[subnet].y + dy, label_above=dy < -1)

    for subnet, keys in shown.items():
        hub, free = hubs[subnet], slots[subnet]
        for key in keys:
            others = [hubs[s] for s in nodes[key][1:]]
            if others:
                x = sum(o.x for o in others) / len(others) - hub.x
                y = sum(o.y for o in others) / len(others) - hub.y
                place(key, subnet, min(range(len(free)), key=lambda i: math.dist(free[i], (x, y))))
                links += [((spots[key].x, spots[key].y), (h.x, h.y)) for h in [hub, *others]]
    for subnet, keys in shown.items():
        hub = hubs[subnet]
        slots[subnet].sort(key=lambda slot: any(
            _distance((hub.x + slot[0], hub.y + slot[1]), *link) < LINK_CLEARANCE for link in links))
        for key in keys:
            if len(nodes[key]) == 1:
                place(key, subnet, 0)

    title = None
    if network.unknown:
        title = Spot(0, top)
        columns = max(10, math.ceil(math.sqrt(len(network.unknown))))
        for i, client_id in enumerate(network.unknown):
            row, column = divmod(i, columns)
            spots[client_id] = Spot(column * HOST_SPACING, top + 60 + row * ROW_SPACING)
    return Layout(hubs, {key: spot for key, spot in spots.items() if key in network.hosts},
                  {key: spot for key, spot in spots.items() if key in network.devices}, title)
