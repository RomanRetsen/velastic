# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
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
                                               "No interface data yet: use Collect interfaces…")
    day = 86400
    network = nm.build_map([client("C.1"), client("C.2")],
                           {"C.1": ([row("10.0.0.1")], 10 * day), "C.2": ([row("10.0.0.2")], 20 * day)}, 1)
    text = nm.summary(network)
    assert text.startswith("2 clients, 1 subnet, 0 with unknown subnet. Interface data from 1970-01-")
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
