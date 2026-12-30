# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Short Velociraptor queries the dialogs need (hunt pickers, sample rows,
the artifact list, connection checks). Call them through
gui.tasks.run_in_background, never on the UI thread."""
import accounts
import velociraptor as velo
from es_index import CHECK_TIMEOUT, es_info, make_es_client
from network_map import NetworkMap, build_map


def velo_check(config_path: str) -> str:
    velo.ping(velo.load_api_config(config_path), timeout=CHECK_TIMEOUT)
    return "connected"


def es_check(url, user, password, verify, timeout) -> str:
    return es_info(make_es_client(url, user, password, verify,
                                  request_timeout=min(timeout, CHECK_TIMEOUT), max_retries=0))


class VeloLookups:
    def __init__(self, config_path: str):
        self.config_path = config_path

    def _config(self) -> dict:
        return velo.load_api_config(self.config_path)

    def finished_hunts(self) -> list:
        """[(hunt_id, description, artifacts)] of finished hunts, newest first."""
        statuses = [s for s in velo.get_all_hunts(self._config())
                    if velo.get_hunt_id(s) and velo.is_hunt_finished(s)]
        statuses.sort(key=lambda s: s.get("create_time") or 0, reverse=True)
        return [(velo.get_hunt_id(s), velo.get_hunt_description(s), velo.get_hunt_artifacts(s))
                for s in statuses]

    def artifacts(self) -> list:
        return velo.list_artifacts(self._config())

    def descriptions(self) -> dict:
        return velo.artifact_descriptions(self._config())

    def mappable_names(self) -> list:
        """Artifacts, and Artifact/Source for each named source, for new mappings."""
        return velo.list_mappable_names(self._config())

    def parameters(self, artifacts: list) -> dict:
        return velo.artifact_parameters(self._config(), artifacts)

    def sample_rows(self, hunt_id: str, artifact: str) -> list:
        return velo.sample_rows(self._config(), hunt_id, artifact)

    def network_map(self) -> NetworkMap:
        config = self._config()
        velo.ping(config, timeout=CHECK_TIMEOUT)  # fails fast, with a readable message
        clients = velo.client_list(config)
        ids = [client["client_id"] for client in clients]
        interfaces, failed = velo.newest_rows(config, ids, velo.INTERFACE_ARTIFACTS, velo.INTERFACE_COLUMNS)
        neighbours, failed_arp = velo.newest_rows(config, ids, velo.ARP_ARTIFACTS, velo.ARP_COLUMNS)
        return build_map(clients, interfaces, max(failed, failed_arp), neighbours)

    def start_scan(self, reuse: bool) -> str:
        return velo.start_scan(self._config(), reuse)

    def scan_progress(self, hunt_id: str) -> tuple:
        return velo.scan_progress(self._config(), hunt_id)

    def start_accounts(self, reuse: bool) -> tuple | None:
        config = self._config()
        velo.ping(config, timeout=CHECK_TIMEOUT)  # fails fast, with a readable message
        return velo.start_accounts(config, reuse)

    def accounts_progress(self, hunt_id: str) -> velo.CollectionProgress:
        return velo.accounts_progress(self._config(), hunt_id)

    def accounts(self, hunt_id: str, collected: float) -> accounts.Snapshot:
        config = self._config()
        progress = velo.accounts_progress(config, hunt_id)
        rows = velo.get_hunt_results(config, hunt_id, velo.ACCOUNTS_ARTIFACT, velo.SHORT_QUERY_TIMEOUT)
        return accounts.build(list(rows), progress, collected)

    def stop_hunt(self, hunt_id: str) -> None:
        velo.stop_hunt(self._config(), hunt_id)
