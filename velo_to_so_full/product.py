# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Which tool this process is: VElastic (Elasticsearch) or vopen (OpenSearch,
Wazuh). A launcher calls select() before importing anything else, because the
options, file names and backend are fixed when their modules are imported.
Every file a tool writes is its own, so both can run at the same time."""
import os
from dataclasses import dataclass

TOOL_DIR = os.path.dirname(os.path.abspath(__file__))


@dataclass(frozen=True)
class Product:
    key: str           # in file names and messages
    name: str          # in window titles
    server: str        # what the user calls the destination
    backend: str       # module with the server calls
    flag: str          # --<flag>-url and <flag>_url in the settings file
    user_env: str
    password_env: str
    has_rules: bool    # detection rules in Kibana
    files: dict        # kind -> file name

    def path(self, kind: str) -> str:
        return os.path.join(TOOL_DIR, self.files[kind])


def _files(key: str, server: str, **own) -> dict:
    return {
        "settings": f"{key}.yaml", "lock": f"{key}.lock", "log": f"{key}.log",
        "state": f"{key}-state.json", "schedules": f"{key}-schedules.yaml", "presets": f"{key}-presets.yaml",
        "known_devices": f"{key}-known_devices.yaml", "layout": f"{key}-network_map_layout.json",
        "baseline": f"{key}-account_baseline.json", "logs": f"{key}-logs", "mappings": os.path.join("mappings", server),
        "hints": f"{key}-ecs_hints.yaml", **own,
    }


VELASTIC = Product("velastic", "VElastic", "Elasticsearch", "es_index", "es", "VELO_ES_USER", "VELO_ES_PASSWORD",
                   True, _files("velastic", "elasticsearch", logs="logs", hints="ecs_hints.yaml"))
VOPEN = Product("vopen", "vopen", "Wazuh indexer", "os_index", "indexer", "VELO_OS_USER", "VELO_OS_PASSWORD",
                False, _files("vopen", "opensearch"))

_current = None


def select(tool: Product) -> None:
    global _current
    if _current not in (None, tool):
        raise RuntimeError(f"this process is already {_current.name}")
    _current = tool


def current() -> Product:
    """The selected tool; VElastic if a script or test selected none."""
    if _current is None:
        select(VELASTIC)
    return _current
