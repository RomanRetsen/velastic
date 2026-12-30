# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The network map without its window: which client is in which IPv4 subnet,
and where each one is drawn. No Qt and no network access here."""
import datetime
import ipaddress
from dataclasses import dataclass
from fnmatch import fnmatchcase

from velociraptor import ONLINE_WINDOW

# Interfaces that exist only inside one host (lower case). Drawn, they would
# put every Docker host in the same 172.17.0.0/16.
VIRTUAL_INTERFACES = ("docker*", "br-*", "veth*", "virbr*", "vmnet*", "vmware network adapter*",
                      "virtualbox host-only*")
# Windows' vEthernet adapters aren't Linux's veth*: only these are internal. An
# external Hyper-V switch carries the host's real LAN address.
INTERNAL_VETHERNET = ("vethernet (default switch)*", "vethernet (wsl*")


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
class NetworkMap:
    hosts: dict    # client ID -> Host
    subnets: dict  # "10.0.5.0/24" -> [client ID], both in order
    unknown: list  # client IDs without a subnet
    failed_hunts: int = 0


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


def build_map(clients: list, interfaces: dict, failed_hunts: int = 0) -> NetworkMap:
    """From velociraptor.client_list() and interface_rows()."""
    hosts = {}
    for client in sorted(clients, key=lambda c: (c["name"].lower(), c["client_id"])):
        rows, collected = interfaces.get(client["client_id"], ((), None))
        addresses = tuple(_address(row) for row in rows if row.get("IP"))
        hosts[client["client_id"]] = Host(**client, addresses=addresses, collected=collected)
    members = {}
    for host in hosts.values():
        for subnet in host.subnets:
            members.setdefault(subnet, []).append(host.client_id)
    return NetworkMap(hosts, {s: members[s] for s in sorted(members, key=ipaddress.ip_network)},
                      [h.client_id for h in hosts.values() if not h.subnets], failed_hunts)


# ---- text --------------------------------------------------------------------

def _count(n: int, noun: str) -> str:
    return f"{n:,} {noun}{'' if n == 1 else 's'}"


def _day(timestamp: float) -> str:
    return datetime.datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d")


def summary(network: NetworkMap) -> str:
    if not network.hosts:
        return "The server lists no clients."
    text = (f"{_count(len(network.hosts), 'client')}, {_count(len(network.subnets), 'subnet')}, "
            f"{len(network.unknown):,} with unknown subnet.")
    days = sorted({_day(h.collected) for h in network.hosts.values() if h.collected is not None})
    if not days:
        text += " No interface data yet: use Collect interfaces…"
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


def search_text(host: Host) -> str:
    return " ".join([host.name, host.client_id, host.last_ip, *host.subnets, *(a.ip for a in host.addresses)])
