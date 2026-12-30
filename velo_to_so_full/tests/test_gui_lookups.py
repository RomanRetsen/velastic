# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
from gui import lookups


def test_network_map_combines_clients_and_interfaces(monkeypatch):
    client = {"client_id": "C.1", "name": "WS-01", "os": "windows", "release": "", "last_ip": "", "age": 1}
    rows = [{"Name": "eth0", "HardwareAddr": "", "Flags": "up", "IP": "10.0.0.1", "Mask": "ffffff00"}]
    asked = []
    monkeypatch.setattr(lookups.velo, "load_api_config", lambda path: {"path": path})
    monkeypatch.setattr(lookups.velo, "ping", lambda config, timeout: asked.append(timeout))
    monkeypatch.setattr(lookups.velo, "client_list", lambda config: [client])
    arp = [{"RemoteAddress": "10.0.0.9", "RemoteMACAddress": "40-48-6E-00-00-01", "InterfaceAlias": "eth0"}]

    def newest_rows(config, client_ids, artifacts, columns):
        asked.append(client_ids)
        return ({"C.1": (arp, 6.0)}, 1) if artifacts == lookups.velo.ARP_ARTIFACTS else ({"C.1": (rows, 5.0)}, 2)
    monkeypatch.setattr(lookups.velo, "newest_rows", newest_rows)
    network = lookups.VeloLookups("api.yaml").network_map()
    assert network.subnets == {"10.0.0.0/24": ["C.1"]} and network.failed_hunts == 2
    assert asked == [lookups.CHECK_TIMEOUT, ["C.1"], ["C.1"]]
    assert list(network.devices) == ["40:48:6e:00:00:01"]


def test_accounts_reads_the_rows_of_its_hunt(monkeypatch):
    from tests.test_accounts import NOW, log, progress, row
    monkeypatch.setattr(lookups.velo, "load_api_config", lambda path: {"path": path})
    monkeypatch.setattr(lookups.velo, "accounts_progress", lambda config, hunt_id: progress())
    asked = []

    def results(config, hunt_id, artifact, timeout):
        asked.append((hunt_id, artifact, timeout))
        return iter([log(), row()])
    monkeypatch.setattr(lookups.velo, "get_hunt_results", results)
    snapshot = lookups.VeloLookups("api.yaml").accounts("H.1", NOW)
    assert list(snapshot.labels.values()) == ["CORP\\anna"] and snapshot.collected == NOW
    assert asked == [("H.1", lookups.velo.ACCOUNTS_ARTIFACT, lookups.velo.SHORT_QUERY_TIMEOUT)]
