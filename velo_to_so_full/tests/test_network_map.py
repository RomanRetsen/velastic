# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
import math
import re

import pytest

import network_map as nm


def client(client_id, name="", age=10, os_name="windows", last_ip=""):
    return {"client_id": client_id, "name": name or client_id, "os": os_name, "release": "", "last_ip": last_ip,
            "age": age}


def row(ip, mask="ffffff00", name="Ethernet", flags="up|broadcast|running"):
    return {"Name": name, "HardwareAddr": "00:11:22:33:44:55", "Flags": flags, "IP": ip, "Mask": mask}


def make(hosts, **kwargs):
    """A map from {client ID: [interface rows] or None}."""
    interfaces = {c: (rows, 1_798_000_000.0) for c, rows in hosts.items() if rows is not None}
    return nm.build_map([client(c) for c in hosts], interfaces, **kwargs)


def many(count, subnet="10.0.0"):
    return {f"C.{subnet}.{i}": [row(f"{subnet}.{i % 250 + 1}", "ffff0000")] for i in range(count)}


@pytest.mark.parametrize("ip, mask, subnet", [
    ("10.0.5.21", "ffffff00", "10.0.5.0/24"),
    ("10.0.5.21", "FF000000", "10.0.0.0/8"),
    ("192.168.1.130", "ffffff80", "192.168.1.128/25"),
    ("10.0.5.21", "fffffffe", "10.0.5.20/31"),
])
def test_the_subnet_comes_from_the_hex_mask(ip, mask, subnet):
    network = make({"C.1": [row(ip, mask)]})
    assert network.subnets == {subnet: ["C.1"]} and network.unknown == []


@pytest.mark.parametrize("bad, reason", [
    (row("127.0.0.1", "ff000000"), "loopback"),
    (row("::1", "f" * 32), "loopback"),
    (row("169.254.3.4", "ffff0000"), "link-local"),
    (row("fe80::1%eth0", "ffffffffffffffff0000000000000000"), "link-local"),
    (row("2001:db8::1", "ffffffffffffffff0000000000000000"), "IPv6"),
    (row("10.0.0.1", flags="broadcast"), "interface down"),
    (row("10.0.0.1", flags=None), "interface down"),
    (row("172.17.0.1", "ffff0000", name="docker0"), "virtual interface"),
    (row("172.20.0.1", "fffff000", name="vEthernet (WSL (Hyper-V firewall))"), "virtual interface"),
    (row("172.18.0.1", name="veth12ab34"), "virtual interface"),
    (row("192.168.56.1", name="VirtualBox Host-Only Network"), "virtual interface"),
    (row("10.8.0.2", "ffffffff"), "single address (/32)"),
    (row("10.0.0.1", "ff00ff00"), "invalid mask"),
    (row("10.0.0.1", "00000000"), "invalid mask"),
    (row("10.0.0.1", None), "invalid mask"),
    (row("10.0.0.1", "24"), "invalid mask"),
    (row("nonsense"), "invalid address"),
])
def test_an_address_that_makes_no_subnet_is_kept_with_the_reason(bad, reason):
    network = make({"C.1": [bad]})
    host = network.hosts["C.1"]
    assert network.subnets == {} and network.unknown == ["C.1"]
    assert host.addresses[0].reason == reason and host.unknown_reason == "no usable address"
    assert f"not drawn: {reason}" in nm.details(host)


def test_an_external_hyper_v_switch_is_a_real_network():
    assert make({"C.1": [row("10.0.0.1", name="vEthernet (External)")]}).subnets == {"10.0.0.0/24": ["C.1"]}


def test_hosts_are_told_apart_by_client_id_and_subnets_sort_by_address():
    clients = [client("C.2", "WS"), client("C.1", "WS"), client("C.3", "other")]
    network = nm.build_map(clients, {"C.1": ([row("10.0.10.1"), row("10.0.9.1"), row("10.0.9.2")], 1.0),
                                     "C.2": ([row("10.0.9.3")], 1.0)})
    assert list(network.subnets.items()) == [("10.0.9.0/24", ["C.1", "C.2"]), ("10.0.10.0/24", ["C.1"])]
    assert network.unknown == ["C.3"] and network.hosts["C.3"].unknown_reason == "no interface data"


def test_an_interface_without_an_address_is_ignored():
    assert make({"C.1": [row(None)]}).hosts["C.1"].addresses == ()


@pytest.mark.parametrize("age, online", [(-0.5, True), (300, True), (301, False), (None, False)])
def test_online_means_seen_in_the_last_five_minutes(age, online):
    assert nm.build_map([client("C.1", age=age)], {}).hosts["C.1"].online is online


def test_summary():
    assert nm.summary(nm.build_map([], {})) == "The server lists no clients."
    assert nm.summary(make({"C.1": None})) == ("1 client, 0 subnets, 1 with unknown subnet. "
                                               "Devices without an agent: no data yet. No interface data yet.")
    day = 86400
    network = nm.build_map([client("C.1"), client("C.2")],
                           {"C.1": ([row("10.0.0.1")], 10 * day), "C.2": ([row("10.0.0.2")], 20 * day)}, 1)
    text = nm.summary(network)
    assert text.startswith("2 clients, 1 subnet, 0 with unknown subnet. Devices without an agent: no data yet. "
                           "Interface data from 1970-01-")
    assert " to 1970-01-" in text and text.endswith("Incomplete: 1 hunt could not be read (see the log).")


def test_details_and_search_text():
    network = nm.build_map([client("C.1", "WS-01", age=7200, last_ip="1.2.3.4")], {"C.1": ([row("10.0.5.21")], 1.0)})
    host = network.hosts["C.1"]
    text = nm.details(host)
    for part in ("WS-01", "C.1", "offline, last seen 2 hours ago", "1.2.3.4", "10.0.5.21", "Ethernet",
                 "00:11:22:33:44:55", "10.0.5.0/24"):
        assert part in text
    assert nm.search_text(host) == "WS-01 C.1 1.2.3.4 10.0.5.0/24 10.0.5.21"
    assert "No interface data." in nm.details(make({"C.1": None}).hosts["C.1"])


# ---- devices without an agent --------------------------------------------------

def windows_arp(ip, mac="40-48-6E-00-00-01", interface="Ethernet", state="Reachable"):
    return {"RemoteAddress": ip, "RemoteMACAddress": mac, "InterfaceAlias": interface, "State": state}


def linux_arp(ip, mac="40:48:6e:00:00:01", interface="Ethernet", flags="0x2"):
    """As Linux.Proc.Arp returns it: split at three or more spaces."""
    line = f"{ip:<16} 0x{'1':<10}{flags:<12}{mac:<17}     *        {interface}"
    columns = ("IP_address", "HW_type", "Flags", "HW_address", "Mask", "Device")
    return dict(zip(columns, re.split(r"\s{3,20}", line)))


def seen(hosts, neighbours, clients=None):
    """The map when these clients reported these ARP rows."""
    interfaces = {c: (rows, 100.0) for c, rows in hosts.items() if rows is not None}
    return nm.build_map(clients or [client(c) for c in hosts], interfaces,
                        neighbours={c: (rows, 200.0 + i) for i, (c, rows) in enumerate(neighbours.items())})


ONE = {"C.1": [row("192.168.100.5")]}


@pytest.mark.parametrize("arp", [windows_arp, linux_arp])
@pytest.mark.parametrize("ip", ["192.168.100.1", "192.168.100.100"])  # 15 characters shift Linux's columns
def test_a_neighbour_that_is_no_client_is_a_device(arp, ip):
    network = seen(ONE, {"C.1": [arp(ip), arp(ip)]})
    assert list(network.devices.values()) == [
        nm.Device("40:48:6e:00:00:01", (ip,), ("192.168.100.0/24",), ("C.1",), 200.0)]
    assert network.devices_in("192.168.100.0/24") == ["40:48:6e:00:00:01"]


def test_the_linux_row_really_is_shifted():
    assert linux_arp("192.168.100.100")["IP_address"] == "192.168.100.100  0x1"
    assert "Device" not in linux_arp("192.168.100.100")


@pytest.mark.parametrize("ignored", [
    windows_arp("192.168.100.9", state="Unreachable"),
    windows_arp("192.168.100.9", state="Incomplete"),
    linux_arp("192.168.100.9", flags="0x0"),
    linux_arp("192.168.100.9", mac="00:00:00:00:00:00"),
    windows_arp("192.168.100.9", mac=""),
    windows_arp("192.168.100.255", mac="FF-FF-FF-FF-FF-FF"),
    windows_arp("192.168.100.255"),
    windows_arp("224.0.0.22", mac="01-00-5E-00-00-16"),
    windows_arp("fe80::1"),
    windows_arp("192.168.101.9"),  # not in the client's subnet
    windows_arp("192.168.100.9", interface="Wi-Fi"),  # not on that interface
    linux_arp("172.17.0.2", interface="docker0"),
    {"IP_address": "192.168.100.9"},
])
def test_neighbours_that_are_no_devices(ignored):
    hosts = {"C.1": [row("192.168.100.5"), row("172.17.0.1", "ffff0000", name="docker0")]}
    network = seen(hosts, {"C.1": [ignored]})
    assert network.devices == {} and network.arp_clients == 1


def test_a_clients_other_adapter_is_recognised_by_its_mac():
    unplugged = {**row(None, None, name="Wi-Fi", flags="broadcast"), "HardwareAddr": "40:48:6e:00:00:01"}
    hosts = {"C.1": [row("192.168.100.5")], "C.2": [row("192.168.100.6"), unplugged]}
    assert seen(hosts, {"C.1": [windows_arp("192.168.100.77")]}).devices == {}


def test_a_client_without_interface_data_is_recognised_by_its_last_ip():
    clients = [client("C.1"), client("C.2", last_ip="192.168.100.6")]
    network = seen({**ONE, "C.2": None}, {"C.1": [windows_arp("192.168.100.6"), windows_arp("192.168.100.7")]}, clients)
    assert network.devices == {}  # .7 has the same MAC, so it is that client too


def test_another_mac_on_a_clients_address_is_a_device_with_a_warning():
    clients = [client("C.1"), client("C.2", "WS-02")]
    network = seen({**ONE, "C.2": [row("192.168.100.6")]}, {"C.1": [windows_arp("192.168.100.6")]}, clients)
    device = network.devices["40:48:6e:00:00:01"]
    assert device.warnings == ("192.168.100.6 is also the address of WS-02: a reused DHCP address, or a device "
                               "using that client's address",)
    assert "Warning: 192.168.100.6 is also" in nm.device_details(device, network)
    assert "192.168.100.6  (!)" in nm.unknown_devices(network)


def test_one_mac_is_one_device_whoever_saw_it():
    hosts = {"C.1": [row("10.0.0.5")], "C.2": [row("10.0.1.5")], "C.3": [row("10.0.0.6")]}
    network = seen(hosts, {"C.1": [windows_arp("10.0.0.1")], "C.2": [linux_arp("10.0.1.1")],
                           "C.3": [linux_arp("10.0.0.20")]})
    assert list(network.devices.values()) == [
        nm.Device("40:48:6e:00:00:01", ("10.0.0.1", "10.0.0.20", "10.0.1.1"), ("10.0.0.0/24", "10.0.1.0/24"),
                  ("C.1", "C.2", "C.3"), 202.0)]


def test_arp_rows_without_the_clients_own_subnet_are_counted_not_used():
    network = seen({**ONE, "C.2": None}, {"C.1": [], "C.2": [windows_arp("192.168.100.1")]})
    assert network.devices == {} and (network.arp_clients, network.arp_unusable) == (1, 1)
    assert "0 devices without agent. The ARP cache of 1 client isn't used: subnet unknown." in nm.summary(network)


def test_names_mark_devices_as_known():
    network = seen(ONE, {"C.1": [windows_arp("192.168.100.1"), windows_arp("192.168.100.2", "02-00-00-00-00-02")]})
    assert "2 devices without agent." in nm.summary(network)
    named = nm.with_names(network, {"40:48:6e:00:00:01": "Router"})
    assert "2 devices without agent (1 known)." in nm.summary(named)
    router, other = named.devices.values()
    assert router.known and not other.known
    assert nm.unknown_devices(named) == ("1 unknown device without agent:\n\n192.168.100.2\n  02:00:00:00:00:02\n"
                                         "  seen by 1 client")
    assert "no agent" in nm.device_search_text(other) and "no agent" not in nm.device_search_text(router)
    assert "Router" in nm.device_details(router, named) and "random" not in nm.device_details(router, named)
    assert "random or virtual MAC" in nm.device_details(other, named)
    assert nm.unknown_devices(nm.with_names(network, dict.fromkeys(network.devices, "x"))) == ""


# ---- layout --------------------------------------------------------------------

@pytest.mark.parametrize("count", [1, 30, 500])
def test_nothing_overlaps_and_the_picture_is_repeatable(count):
    hosts = {**many(count), **many(5, "10.1.0"), **{f"C.u{i}": None for i in range(count)},
             "C.both": [row("10.0.0.254", "ffff0000"), row("10.1.0.254", "ffff0000")]}
    network = make(hosts)
    result = nm.layout(network, set(network.subnets))
    assert result == nm.layout(network, set(network.subnets))
    assert set(result.hosts) == set(network.hosts)
    points = [(s.x, s.y) for s in (*result.hubs.values(), *result.hosts.values())]
    assert min(math.dist(a, b) for i, a in enumerate(points) for b in points[:i]) > nm.ROW_SPACING - 0.01


def test_a_collapsed_subnet_shows_only_hosts_in_several_subnets():
    network = make({**many(31), "C.one": [row("10.1.0.1")],
                    "C.both": [row("10.0.0.254", "ffff0000"), row("10.1.0.254")]})
    assert nm.default_expanded(network) == {"10.1.0.0/24"}
    assert set(nm.layout(network, nm.default_expanded(network)).hosts) == {"C.one", "C.both"}


def test_a_host_in_two_subnets_is_drawn_once_on_the_side_of_the_other():
    network = make({**many(8), "C.both": [row("10.0.0.254", "ffff0000"), row("10.1.0.254", "ffff0000")]})
    result = nm.layout(network, set(network.subnets))
    first, second, host = result.hubs["10.0.0.0/16"], result.hubs["10.1.0.0/16"], result.hosts["C.both"]
    assert first.x < host.x < second.x
    assert abs(host.y - first.y) < nm.FIRST_RING / 2


def test_labels_are_on_the_outer_side():
    result = nm.layout(make(many(8)), {"10.0.0.0/16"})
    hub = result.hubs["10.0.0.0/16"]
    assert all(spot.label_above == (spot.y < hub.y - 1) for spot in result.hosts.values())


def test_an_empty_map_has_an_empty_layout():
    assert nm.layout(nm.build_map([], {}), set()) == nm.Layout({}, {}, {}, None)


def test_devices_are_laid_out_like_hosts():
    hosts = {"C.1": [row("10.0.0.5", "ffff0000")]}
    neighbours = [linux_arp(f"10.0.1.{i}", f"40:48:6e:00:00:{i:02x}") for i in range(1, 30)]
    network = seen(hosts, {"C.1": neighbours})
    assert nm.default_expanded(network) == {"10.0.0.0/16"}
    result = nm.layout(network, {"10.0.0.0/16"})
    assert set(result.hosts) == {"C.1"} and set(result.devices) == set(network.devices)
    points = [(s.x, s.y) for s in (*result.hubs.values(), *result.hosts.values(), *result.devices.values())]
    assert min(math.dist(a, b) for i, a in enumerate(points) for b in points[:i]) > nm.ROW_SPACING
    more = seen(hosts, {"C.1": [*neighbours, linux_arp("10.0.2.1", "40:48:6e:00:01:01")]})
    assert nm.default_expanded(more) == set() and nm.layout(more, set()).devices == {}


def test_nothing_sits_on_the_link_of_another_host():
    hosts = {"C.a": [row("10.0.0.5")], "C.jump": [row("10.0.0.2"), row("10.0.1.2")], "C.b": [row("10.0.1.5")],
             "C.c": [row("10.0.1.6")], "C.far": [row("10.0.0.3"), row("10.0.2.3")], "C.d": [row("10.0.2.5")]}
    network = seen(hosts, {c: [linux_arp(f"10.0.{net}.{i}", f"40:48:6e:00:0{net}:{i:02x}") for i in range(20, 24)]
                           for net, c in enumerate(("C.a", "C.b", "C.d"))})
    result = nm.layout(network, set(network.subnets))
    spots = {**result.hosts, **result.devices}
    assert len(spots) == 18
    for owner in ("C.jump", "C.far"):
        for subnet in network.hosts[owner].subnets:
            hub, start = result.hubs[subnet], spots[owner]
            assert all(nm._distance((spot.x, spot.y), (start.x, start.y), (hub.x, hub.y)) >= nm.LINK_CLEARANCE
                       for key, spot in spots.items() if key != owner)


# ---- table -------------------------------------------------------------------

def cells(network, *columns, now=1_000_000.0):
    picked = [nm.COLUMNS.index(column) for column in columns]
    return [tuple(table_row.values[i] for i in picked) for table_row in nm.table_rows(network, now)]


def test_the_table_has_a_row_for_each_address_drawn_or_not():
    network = make({"C.1": [row("10.0.5.21"), row("127.0.0.1", "ff000000", name="lo")], "C.2": None, "C.3": []})
    assert cells(network, "Name", "IP", "Subnet", "Interface", "Not drawn because") == [
        ("C.1", "10.0.5.21", "10.0.5.0/24", "Ethernet", ""), ("C.1", "127.0.0.1", "", "lo", "loopback"),
        ("C.2", "", "", "", "no interface data"), ("C.3", "", "", "", "no usable address")]


def test_the_table_describes_a_client():
    network = nm.build_map([client("C.1", "WS-01", age=7200, last_ip="1.2.3.4"), client("C.2", "WS-02", age=None)],
                           {"C.1": ([row("10.0.5.21")], 86400 * 10)})
    first, second = nm.table_rows(network, now=1_000_000.0)
    assert first.node == ("host", "C.1") and len(first.values) == len(nm.COLUMNS)
    assert cells(network, "Type", "OS", "Online", "MAC", "Last connected from", "ID")[0] == (
        "client", "windows", "no", "00:11:22:33:44:55", "1.2.3.4", "C.1")
    assert re.fullmatch(r"1970-01-1\d \d\d:\d\d:\d\d", first.values[nm.COLUMNS.index("Last seen")])
    assert cells(network, "Last seen", "Collected")[1] == ("", "")


def test_the_table_has_a_row_for_each_address_of_a_device():
    mac = "40:48:6e:00:00:01"
    network = seen({"C.1": [row("10.0.5.21"), row("10.0.6.21", name="Wi-Fi")]},
                   {"C.1": [windows_arp("10.0.5.9", mac), windows_arp("10.0.6.9", mac, "Wi-Fi")]})
    wanted = ("Name", "Type", "IP", "MAC", "Subnet", "Seen by")
    assert cells(network, *wanted)[2:] == [("", "no agent", "10.0.5.9", mac, "10.0.5.0/24", "C.1"),
                                           ("", "no agent", "10.0.6.9", mac, "10.0.6.0/24", "C.1")]
    assert nm.table_rows(network, 0.0)[2].node == ("device", mac)
    assert cells(nm.with_names(network, {mac: "Printer"}), "Name", "Type")[2] == ("Printer", "no agent, known")


@pytest.mark.parametrize("column, ordered", [
    ("IP", ["", "9.0.0.1", "10.0.0.2", "10.0.0.10", "fe80::1%eth0", "nonsense"]),
    ("Subnet", ["", "9.0.0.0/8", "10.0.0.0/8", "10.0.0.0/24", "10.0.10.0/24"]),
    ("Name", ["alpha", "Beta", "gamma"]),
])
def test_addresses_sort_by_number_and_names_without_case(column, ordered):
    assert sorted(reversed(ordered), key=lambda value: nm.sort_key(column, value)) == ordered
