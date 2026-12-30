# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""The devices without an agent that the user recognised on the network map:
{MAC address: name}, in known_devices.yaml."""
import os
from pathlib import Path

import yaml

from mappings import atomic_write

DEFAULT_KNOWN_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "known_devices.yaml")


class KnownDevicesError(ValueError):
    pass


def load_known(path: str) -> dict:
    """Raises KnownDevicesError for a damaged file: taking it as empty would
    lose every name at the next save."""
    if not Path(path).exists():
        return {}
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        devices = data.get("devices") or {}
        return {str(mac).lower(): str(name) for mac, name in devices.items()}
    except (OSError, UnicodeDecodeError, yaml.YAMLError, AttributeError) as exc:
        raise KnownDevicesError(f"cannot read {path}: {exc}") from None


def set_known(path: str, mac: str, name: str | None) -> dict:
    """Name a device, or forget it with None. Returns the new list."""
    devices = load_known(path)  # read again: the file may have been edited by hand
    devices.pop(mac, None)
    if name:
        devices[mac] = name
    atomic_write(Path(path), yaml.safe_dump({"devices": devices}, allow_unicode=True))
    return devices
