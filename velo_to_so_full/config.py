# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Options shared by the CLI and the GUI, defined once. Names, defaults and
files follow the tool this process is (product.py); the text below describes
VElastic's.

Each value comes from, lowest to highest precedence: the built-in default,
the velastic.yaml settings file, an environment variable (VELO_ES_USER /
VELO_ES_PASSWORD), a command-line flag. The GUI's Settings dialog edits the
same values and saves them to velastic.yaml. The Elasticsearch password is
never written to the file."""
import argparse
import math
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

import yaml

import product
from bulk_index import DEFAULT_CHUNK_SIZE, DEFAULT_ES_WORKERS, DEFAULT_REQUEST_TIMEOUT
from exporter import DEFAULT_HUNT_PREFIX, DEFAULT_MAPPINGS_DIR, DEFAULT_MAX_ATTEMPTS, DEFAULT_POLL_INTERVAL
from velociraptor import DEFAULT_QUERY_TIMEOUT

TOOL = product.current()
TOOL_DIR = product.TOOL_DIR
DEFAULT_SETTINGS_FILE = TOOL.path("settings")
DEFAULT_LOCK_FILE = TOOL.path("lock")
SERVER_GROUP = TOOL.server

SETTINGS_HEADER = (
    f"# {TOOL.name} settings, shared by {TOOL.key}_cli.py and {TOOL.key}_gui.py.\n"
    f"# Command-line flags override these. The {TOOL.server} password is never\n"
    f"# stored here: use --{TOOL.flag}-password or {TOOL.password_env}.\n"
)


class SettingsError(Exception):
    pass


@dataclass(frozen=True)
class Option:
    name: str           # attribute name; `key` is its name in the settings file
    type: type          # str, int, float or bool
    default: object
    help: str
    group: str          # section in --help and tab in the Settings dialog
    env: str = None     # environment variable that overrides the file
    persist: bool = True
    no_flag: str = None  # for bool options: the flag that sets False

    @property
    def key(self) -> str:
        """Its name in the settings file: es_url is indexer_url in vopen."""
        return f"{TOOL.flag}_{self.name[3:]}" if self.name.startswith("es_") else self.name

    @property
    def flag(self) -> str:
        return "--" + self.key.replace("_", "-")


# Options holding paths. Defaults are absolute (next to the tool), so a GUI
# started from a desktop launcher finds the same files as the CLI; relative
# paths in velastic.yaml are taken relative to that file. Relative paths given
# as flags keep their usual meaning (relative to the current directory).
PATH_OPTIONS = ("config", "state_file", "schedules_file", "presets_file", "mappings_dir", "log_dir",
                "rules_dir", "es_ca_file")

OPTIONS = (
    Option("config", str, os.path.normpath(os.path.join(TOOL_DIR, "..", "api_client.yaml")),
           "Path to the Velociraptor api_client.yaml", "Velociraptor"),
    Option("es_url", str, None, f"{TOOL.server} URL, e.g. https://{TOOL.server.lower().replace(' ', '-')}-host:9200", SERVER_GROUP),
    Option("es_user", str, None, f"{TOOL.server} user", SERVER_GROUP, env=TOOL.user_env),
    Option("es_password", str, None, f"{TOOL.server} password (never saved to the settings file)",
           SERVER_GROUP, env=TOOL.password_env, persist=False),
    Option("es_verify_certs", bool, True, f"Verify the {TOOL.server} TLS certificate", SERVER_GROUP,
           no_flag=f"--{TOOL.flag}-no-verify-certs"),
    Option("es_ca_file", str, None,
           f"CA certificate (PEM) the {TOOL.server} certificate is checked against; empty = the usual CAs",
           SERVER_GROUP),
    Option("es_timeout", float, DEFAULT_REQUEST_TIMEOUT,
           f"Seconds to wait for one {TOOL.server} request before retrying it", SERVER_GROUP),
    Option("allow_sensitive", bool, False,
           "Also export results that hold secrets or personal data (passwords, private keys, cookies; "
           "listed in sensitive.py)", SERVER_GROUP, no_flag="--no-allow-sensitive"),
    Option("kibana_url", str, None,
           "Kibana URL for the detection rules; empty = https://<Elasticsearch host>/kibana (Security Onion)",
           "Kibana"),
    Option("rules_prefix", str, "[VElastic]", "Only detection rules whose name starts with this", "Kibana"),
    Option("rules_dir", str, os.path.normpath(os.path.join(TOOL_DIR, "..", "detection-rules")),
           "Directory of detection rules, with confirmed/ and proposed/ in it", "Kibana"),
    Option("poll_interval", int, DEFAULT_POLL_INTERVAL,
           "Seconds between the end of one poll and the start of the next in watch mode", "Watch"),
    Option("hunt_prefix", str, DEFAULT_HUNT_PREFIX,
           "Watch mode only exports hunts whose description starts with this (case-sensitive)", "Watch"),
    Option("auto_stop", bool, True,
           "Watch mode stops a running hunt once every online client has answered, then exports it; "
           "offline clients are not waited for", "Watch", no_flag="--no-auto-stop"),
    Option("max_attempts", int, DEFAULT_MAX_ATTEMPTS,
           "Stop retrying a hunt after this many failed import verifications", "Watch"),
    Option("state_file", str, TOOL.path("state"),
           "File recording which hunts were exported", "Watch"),
    Option("schedules_file", str, TOOL.path("schedules"),
           "Hunts to launch periodically in watch mode (see schedules.example.yaml)", "Watch"),
    Option("presets_file", str, TOOL.path("presets"),
           "Hunt presets: named sets of artifacts to launch (see presets.example.yaml)", "Paths"),
    Option("mappings_dir", str, DEFAULT_MAPPINGS_DIR,
           "Directory of per-artifact mapping files, <Artifact.Name>.yaml", "Paths"),
    Option("log_dir", str, TOOL.path("logs"),
           f"Directory for the saved log: {TOOL.files['log']}, and hunts/<hunt ID>.log for each hunt", "Paths"),
    Option("chunk_size", int, DEFAULT_CHUNK_SIZE, f"Rows per {TOOL.server} bulk request", "Performance"),
    Option("es_workers", int, DEFAULT_ES_WORKERS, f"{TOOL.server} bulk requests sent at the same time",
           "Performance"),
    Option("velo_timeout", int, DEFAULT_QUERY_TIMEOUT,
           "Seconds a single Velociraptor result query may run, including the time spent "
           "indexing what it streams", "Performance"),
)
if not TOOL.has_rules:
    OPTIONS = tuple(option for option in OPTIONS if option.group != "Kibana")
GROUPS = tuple(dict.fromkeys(option.group for option in OPTIONS))  # in order of appearance
OPTIONS_BY_NAME = {option.name: option for option in OPTIONS}
OPTIONS_BY_KEY = {option.key: option for option in OPTIONS}


def defaults() -> dict:
    return {option.name: option.default for option in OPTIONS}


def add_options(parser: argparse.ArgumentParser) -> None:
    """Add every option, plus --settings-file and --lock-file. Defaults are
    None so that load_settings can tell a given flag from an absent one."""
    for group_name in GROUPS:
        group = parser.add_argument_group(f"{group_name.lower()} options")
        for option in OPTIONS:
            if option.group != group_name:
                continue
            text = option.help
            if option.default is not None:
                text += f" (default {option.default})"
            if option.env:
                text += f"; environment variable {option.env}"
            if option.type is bool:
                group.add_argument(option.flag, dest=option.name, action="store_const", const=True,
                                   default=None, help=text)
                group.add_argument(option.no_flag, dest=option.name, action="store_const", const=False,
                                   default=None, help=f"Opposite of {option.flag}")
            else:
                group.add_argument(option.flag, dest=option.name, type=option.type, default=None, help=text)
    files = parser.add_argument_group("files")
    files.add_argument("--settings-file", default=DEFAULT_SETTINGS_FILE,
                       help=f"Settings shared by the CLI and GUI (default {DEFAULT_SETTINGS_FILE})")
    files.add_argument("--lock-file", default=DEFAULT_LOCK_FILE,
                       help=f"Single-instance lock file (default {DEFAULT_LOCK_FILE})")


def _coerce(option: Option, value, where: str):
    if value is None:
        return None
    if option.type is bool:
        if isinstance(value, bool):
            return value
        raise SettingsError(f"{where}: {option.key} must be true or false")
    if isinstance(value, bool):
        raise SettingsError(f"{where}: {option.key} must be {option.type.__name__}")
    try:
        return option.type(value)
    except (TypeError, ValueError):
        raise SettingsError(f"{where}: {option.key} must be {option.type.__name__}") from None


def load_settings_file(path: str) -> dict:
    """The options set in a settings file; {} if it doesn't exist."""
    p = Path(path)
    if not p.exists():
        return {}
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise SettingsError(f"{p.name}: invalid YAML: {exc}") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise SettingsError(f"{p.name}: cannot read: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise SettingsError(f"{p.name}: expected a mapping of option: value")
    values = {}
    for key, value in data.items():
        option = OPTIONS_BY_KEY.get(key)
        if option is not None and not option.persist:
            raise SettingsError(f"{p.name}: {key} is never stored in the settings file; "
                                f"use {option.flag} or {option.env}")
        if option is None:
            raise SettingsError(f"{p.name}: unknown option {key!r}")
        value = _coerce(option, value, p.name)
        if option.name in PATH_OPTIONS and value and not os.path.isabs(value):
            value = os.path.normpath(os.path.join(str(p.parent.resolve()), value))
        values[option.name] = value
    return values


def merge_settings(args, file_values: dict, environ=None) -> dict:
    environ = os.environ if environ is None else environ
    values = defaults()
    values.update({k: v for k, v in file_values.items() if v is not None})
    for option in OPTIONS:
        if option.env and environ.get(option.env):
            values[option.name] = environ[option.env]
        given = getattr(args, option.name, None)
        if given is not None:
            values[option.name] = given
    return values


def load_settings(args, environ=None) -> dict:
    return merge_settings(args, load_settings_file(args.settings_file), environ)


def save_settings(path: str, values: dict) -> None:
    """Write the persisted options that differ from their built-in default
    (never the password), atomically. Leaving defaults out means a later
    change to a default still takes effect."""
    data = {option.key: values.get(option.name) for option in OPTIONS
            if option.persist and values.get(option.name) != option.default}
    text = SETTINGS_HEADER + yaml.safe_dump(data, sort_keys=False)
    p = Path(path)
    fd, tmp_path = tempfile.mkstemp(dir=str(p.parent), prefix=p.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp_path, p)
    except BaseException:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


def validate(values: dict, need_es: bool = True) -> list:
    """Problems with these values, as messages; [] when they are usable."""
    errors = []
    if need_es and not values.get("es_url"):
        url = OPTIONS_BY_NAME["es_url"]
        errors.append(f"{TOOL.server} URL is required ({url.flag}, or {url.key} in the settings file)")
    ca_file = values.get("es_ca_file")
    if need_es and ca_file and not os.path.isfile(ca_file):
        errors.append(f"CA file not found: {ca_file}")
    for name in ("poll_interval", "max_attempts", "chunk_size", "es_workers", "velo_timeout"):
        value = values.get(name)
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            errors.append(f"{OPTIONS_BY_NAME[name].key} must be at least 1")
    timeout = values.get("es_timeout")
    if (not isinstance(timeout, (int, float)) or isinstance(timeout, bool)
            or not math.isfinite(timeout) or timeout <= 0):
        errors.append(f"{OPTIONS_BY_NAME['es_timeout'].key} must be positive")
    return errors


def missing_credentials(values: dict) -> bool:
    return not values.get("es_user") or not values.get("es_password")
