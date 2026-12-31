# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Velociraptor gRPC/VQL fetch helpers, following the connection pattern in
tools/query_velo.py."""
import ipaddress
import json
import re
from dataclasses import dataclass, field

import grpc

from pyvelociraptor import api_pb2
from pyvelociraptor import api_pb2_grpc

from velastic_log import log

HUNT_ID_RE = re.compile(r"^H\.[A-Za-z0-9]+$")

# Large rows (file contents, long command lines) can make one batch exceed
# gRPC's 4 MB default.
GRPC_MAX_MESSAGE_BYTES = 256 * 1024 * 1024
ROWS_PER_RESPONSE = 1000
# Streaming a big hunt keeps the query open while Elasticsearch indexes it.
DEFAULT_QUERY_TIMEOUT = 6 * 3600
# Small queries (hunts list, ping, launch, samples) must not hang a Stop or
# a window close for hours when the server or tunnel stops answering.
SHORT_QUERY_TIMEOUT = 120
# Go gRPC servers drop clients that ping more often than every 5 minutes.
KEEPALIVE_MS = 6 * 60 * 1000


API_CONFIG_KEYS = ("api_connection_string", "ca_certificate", "client_cert", "client_private_key")


def load_api_config(path: str) -> dict:
    """Load an api_client.yaml (made by `velociraptor config api_client`).
    Errors never quote the file: it holds a private key."""
    import pyvelociraptor
    try:
        config = pyvelociraptor.LoadConfigFile(path)
    except Exception as exc:
        raise SystemExit(f"cannot load the Velociraptor API config {path} ({type(exc).__name__}); "
                         "it must be the file made by `velociraptor config api_client`") from None
    missing = [key for key in API_CONFIG_KEYS if not (isinstance(config, dict) and config.get(key))]
    if missing:
        raise SystemExit(f"{path} is not a Velociraptor API client config (missing {', '.join(missing)}); "
                         "a client.config.yaml can't be used here")
    return config


def validate_hunt_id(hunt_id: str) -> None:
    if not HUNT_ID_RE.match(hunt_id):
        raise ValueError(f"invalid hunt id: {hunt_id!r}")


def _first(row: dict, *keys: str):
    for key in keys:
        if key in row:
            return row[key]
    return None


# Server log lines worth showing; the rest is routine ("Starting query execution", stats).
# hunt() reports a refused launch as "hunt: PermissionDenied: ..." with no "error" in it.
# A launch whose artifact needs one that isn't on the server says "Unknown artifact reference".
SERVER_PROBLEM_WORDS = ("error", "denied", "permission", "unknown")


def iter_rows(responses, on_batch=None):
    """Yield rows as each Response batch arrives, so a large result set is
    never held in memory. on_batch(row_count) is called for each non-empty
    batch. Server log lines that report errors go to the velastic logger."""
    for response in responses:
        if response.Response:
            batch = json.loads(response.Response)
            if batch and on_batch:
                on_batch(len(batch))
            yield from batch
        elif response.log and any(word in response.log.lower() for word in SERVER_PROBLEM_WORDS):
            log.warning(f"velociraptor: {response.log.strip()}")


def parse_responses(responses) -> list:
    return list(iter_rows(responses))


def _collector_args(vql: str, timeout: int, env: dict | None = None):
    """The query request; `env` values become VQL variables, so they never
    need quoting inside the VQL text."""
    return api_pb2.VQLCollectorArgs(
        max_wait=1,
        max_row=ROWS_PER_RESPONSE,
        timeout=timeout,
        env=[api_pb2.VQLEnv(key=key, value=value) for key, value in (env or {}).items()],
        Query=[api_pb2.VQLRequest(Name="Query", VQL=vql)],
    )


def iter_vql(config: dict, vql: str, timeout: int = DEFAULT_QUERY_TIMEOUT, on_batch=None, env: dict | None = None):
    creds = grpc.ssl_channel_credentials(
        root_certificates=config["ca_certificate"].encode("utf8"),
        private_key=config["client_private_key"].encode("utf8"),
        certificate_chain=config["client_cert"].encode("utf8"),
    )
    options = (
        ("grpc.ssl_target_name_override", "VelociraptorServer"),
        ("grpc.max_receive_message_length", GRPC_MAX_MESSAGE_BYTES),
        ("grpc.keepalive_time_ms", KEEPALIVE_MS),
    )

    with grpc.secure_channel(config["api_connection_string"], creds, options) as channel:
        stub = api_pb2_grpc.APIStub(channel)
        yield from iter_rows(stub.Query(_collector_args(vql, timeout, env), timeout=timeout), on_batch)


def run_vql(config: dict, vql: str, env: dict | None = None, timeout: int = SHORT_QUERY_TIMEOUT) -> list:
    """All rows of a small query, held in memory; never use it for hunt results."""
    return list(iter_vql(config, vql, timeout=timeout, env=env))


def get_hunt_status(config: dict, hunt_id: str, run_vql_fn=run_vql):
    validate_hunt_id(hunt_id)
    rows = run_vql_fn(config, "SELECT * FROM hunts() WHERE hunt_id = HuntId", env={"HuntId": hunt_id})
    return rows[0] if rows else None


def get_hunt_id(hunt_status: dict):
    return _first(hunt_status, "HuntId", "hunt_id")


def get_hunt_description(hunt_status: dict) -> str:
    return _first(hunt_status, "hunt_description", "HuntDescription") or ""


def matches_hunt_prefix(hunt_status: dict, prefix: str) -> bool:
    return get_hunt_description(hunt_status).startswith(prefix)


def is_hunt_finished(hunt_status: dict) -> bool:
    return _first(hunt_status, "State", "state") == "STOPPED"


# A hunt's collection on one client has ended, with or without an error.
FLOW_ENDED = ("FINISHED", "ERROR")
ONLINE_WINDOW = 300  # seconds; a connected client is seen "now", so this only allows for reconnects
CONDITION_OS = {"WINDOWS": "windows", "LINUX": "linux", "OSX": "darwin"}  # ALL (or none) = every client


def is_hunt_running(hunt_status: dict) -> bool:
    return _first(hunt_status, "State", "state") == "RUNNING"


def hunt_started(hunt_status: dict) -> float:
    """When the hunt was started, in seconds since the epoch; 0 if unknown."""
    return (_first(hunt_status, "StartTime", "start_time") or 0) / 1_000_000


def _condition_matcher(hunt_status: dict):
    """A function (os, labels) -> whether the hunt targets such a client.
    Raises ValueError for a condition this code doesn't know: guessing could
    stop a hunt too early."""
    condition = _first(hunt_status, "Condition", "condition") or {}
    unknown = sorted(key for key, value in condition.items()
                     if value and key not in ("os", "labels", "excluded_labels"))
    os_name = (condition.get("os") or {}).get("os") or "ALL"
    if os_name != "ALL" and os_name not in CONDITION_OS:
        unknown.append(f"os {os_name}")
    if unknown:
        raise ValueError(f"unknown hunt condition: {', '.join(unknown)}")
    included, excluded = ({label.lower() for label in (condition.get(key) or {}).get("label") or []}
                          for key in ("labels", "excluded_labels"))

    def matches(client_os: str, labels) -> bool:
        have = {label.lower() for label in labels or []}
        return ((os_name == "ALL" or client_os.lower() == CONDITION_OS[os_name])
                and (not included or bool(included & have)) and not excluded & have)

    return matches


def hunt_progress(config: dict, hunt_status: dict, run_vql_fn=run_vql) -> tuple:
    """(finished, pending, offline): how many clients have answered the hunt,
    how many online ones it targets haven't, and how many offline ones it
    targets haven't. Reads no results."""
    hunt_id = get_hunt_id(hunt_status)
    validate_hunt_id(hunt_id)
    matches = _condition_matcher(hunt_status)
    # Flows first: a client that answers between the two queries counts as pending, not the reverse.
    flows = run_vql_fn(config, "SELECT ClientId, Flow.state AS State FROM hunt_flows(hunt_id=HuntId)",
                       env={"HuntId": hunt_id})
    finished = {row.get("ClientId") for row in flows if row.get("State") in FLOW_ENDED}
    if not finished:
        return 0, 0, 0  # nothing to decide yet
    # The age is computed on the server, so this machine's clock doesn't matter.
    clients = run_vql_fn(config, "SELECT client_id, os_info.system AS System, labels AS Labels, "
                                 "now() - last_seen_at / 1000000 AS Age FROM clients()")
    if not clients:
        raise RuntimeError("the server listed no clients")
    pending = offline = 0
    for row in clients:
        if row.get("client_id") in finished or not matches(row.get("System") or "", row.get("Labels")):
            continue
        if row["Age"] <= ONLINE_WINDOW:
            pending += 1
        else:
            offline += 1
    return len(finished), pending, offline


def stop_hunt(config: dict, hunt_id: str, run_vql_fn=run_vql) -> dict:
    """Stop the hunt for good and return its new status."""
    validate_hunt_id(hunt_id)
    run_vql_fn(config, "SELECT hunt_update(hunt_id=HuntId, stop=TRUE) AS Hunt FROM scope()",
               env={"HuntId": hunt_id})
    status = get_hunt_status(config, hunt_id, run_vql_fn)
    if not status or not is_hunt_finished(status):
        raise RuntimeError("the server did not stop the hunt; its reason, if any, is in the 'velociraptor:' "
                           "log lines above (the API user needs a role that may start hunts, e.g. investigator)")
    return status


def get_hunt_artifacts(hunt_status: dict) -> list:
    return list(_first(hunt_status, "Artifacts", "artifacts") or [])


def get_hunt_results(config: dict, hunt_id: str, artifact: str,
                     timeout: int = DEFAULT_QUERY_TIMEOUT, iter_vql_fn=iter_vql, on_batch=None):
    """Iterator over the artifact's result rows, streamed from the server."""
    validate_hunt_id(hunt_id)
    vql = "SELECT * FROM hunt_results(hunt_id=HuntId, artifact=ArtifactName)"
    return iter_vql_fn(config, vql, timeout=timeout, on_batch=on_batch,
                       env={"HuntId": hunt_id, "ArtifactName": artifact})


def get_all_hunts(config: dict, run_vql_fn=run_vql) -> list:
    return run_vql_fn(config, "SELECT * FROM hunts()")


HUNT_OS_CHOICES = ("windows", "linux", "darwin")
MIN_HUNT_EXPIRY = 60


@dataclass
class HuntSpec:
    """A hunt to launch. `parameters` maps artifact name -> {parameter: value}."""
    description: str
    artifacts: list
    parameters: dict = field(default_factory=dict)
    os: str = ""                       # "" (any) or one of HUNT_OS_CHOICES
    include_labels: list = field(default_factory=list)
    exclude_labels: list = field(default_factory=list)
    expires_seconds: int = 3600
    cpu_limit: int = 0                 # percent of all cores for the whole client; 0 = none sent


def build_hunt_query(spec: HuntSpec) -> tuple:
    """(vql, env) that launch `spec` via the server-side hunt() function,
    unpaused so it actually runs. Raises ValueError for an unusable spec."""
    if not spec.description.strip():
        raise ValueError("a hunt needs a description")
    if not spec.artifacts:
        raise ValueError("a hunt needs at least one artifact")
    if spec.os and spec.os not in HUNT_OS_CHOICES:
        raise ValueError(f"unknown os {spec.os!r} (valid: {', '.join(HUNT_OS_CHOICES)})")
    if spec.os and (spec.include_labels or spec.exclude_labels):
        # hunt() (seen on 0.74.5) silently drops the labels when it is given an OS.
        raise ValueError("choose clients by OS or by labels, not both: Velociraptor would ignore the labels and "
                         f"run the hunt on every {spec.os} client")
    if spec.expires_seconds < MIN_HUNT_EXPIRY:
        raise ValueError(f"expiry must be at least {MIN_HUNT_EXPIRY} seconds")
    env = {
        "HuntDescription": spec.description,
        "HuntArtifacts": json.dumps(list(spec.artifacts)),
        "HuntExpiresSec": str(int(spec.expires_seconds)),
    }
    args = [
        "description=HuntDescription",
        "artifacts=parse_json_array(data=HuntArtifacts)",
        "expires=now() + atoi(string=HuntExpiresSec)",
        "pause=FALSE",
    ]
    if spec.parameters:
        env["HuntSpec"] = json.dumps(spec.parameters)
        args.append("spec=parse_json(data=HuntSpec)")
    if spec.os:
        env["HuntOs"] = spec.os
        args.append("os=HuntOs")
    if spec.include_labels:
        env["HuntIncludeLabels"] = json.dumps(list(spec.include_labels))
        args.append("include_labels=parse_json_array(data=HuntIncludeLabels)")
    if spec.exclude_labels:
        env["HuntExcludeLabels"] = json.dumps(list(spec.exclude_labels))
        args.append("exclude_labels=parse_json_array(data=HuntExcludeLabels)")
    if spec.cpu_limit:
        env["HuntCpuLimit"] = str(int(spec.cpu_limit))
        args.append("cpu_limit=atoi(string=HuntCpuLimit)")
    return f"SELECT hunt({', '.join(args)}) AS Hunt FROM scope()", env


def describe_hunt_query(spec: HuntSpec) -> str:
    """The VQL and its variables as readable text, for the GUI preview."""
    vql, env = build_hunt_query(spec)
    lines = [vql, "", "-- variables"] + [f"{key} = {value}" for key, value in env.items()]
    return "\n".join(lines)


def launch_hunt(config: dict, spec: HuntSpec, run_vql_fn=run_vql) -> str:
    """Create and start the hunt; return its ID."""
    vql, env = build_hunt_query(spec)
    rows = run_vql_fn(config, vql, env=env)
    hunt = rows[0].get("Hunt") if rows else None
    if isinstance(hunt, dict):
        hunt_id = _first(hunt, "HuntId", "hunt_id")
    else:  # older servers return the bare ID
        hunt_id = hunt if isinstance(hunt, str) and HUNT_ID_RE.match(hunt) else None
    if not hunt_id:
        raise RuntimeError("the server did not create the hunt (no hunt id returned); its reason, if any, "
                           "is in the 'velociraptor:' log lines above. [START_HUNT]: the API user needs a role "
                           "that may start hunts, e.g. investigator; another permission (FILESYSTEM_READ, "
                           "EXECVE): an artifact needs it; Unknown artifact reference: an artifact calls one "
                           f"that isn't on the server. Result: {rows!r}")
    return hunt_id


def hunt_row_counts(config: dict, hunt_id: str, run_vql_fn=run_vql) -> dict:
    """{artifact: rows its clients returned}: the counts of hunt_row_stats()."""
    return hunt_row_stats(config, hunt_id, run_vql_fn)[0]


def hunt_row_stats(config: dict, hunt_id: str, run_vql_fn=run_vql) -> tuple:
    """({artifact: rows its clients returned}, {artifacts with rows but no
    count of their own}), from each flow's query statistics,
    so the total is known before the export without reading any result. An
    artifact sharing a statistic with another (counts that can't be split) is
    in the second set only; a multi-source artifact's "Artifact/Source" names count as it,
    and each also on its own."""
    validate_hunt_id(hunt_id)
    rows = run_vql_fn(config, "SELECT Flow.query_stats AS Stats FROM hunt_flows(hunt_id=HuntId)",
                      env={"HuntId": hunt_id})
    counts, ambiguous = {}, set()

    def add(names: set, result_rows: int) -> None:
        if len(names) == 1:
            name = next(iter(names))
            counts[name] = counts.get(name, 0) + result_rows
        elif result_rows:
            ambiguous.update(names)

    for row in rows:
        for stat in row.get("Stats") or []:
            names = set(stat.get("names_with_response") or [])
            result_rows = stat.get("result_rows") or 0
            add({name.split("/", 1)[0] for name in names}, result_rows)
            # Each source is exported on its own (mapping Artifact/Source).
            add({name for name in names if "/" in name}, result_rows)
    return {name: n for name, n in counts.items() if name not in ambiguous}, ambiguous


def _ip_of(address) -> str:
    """The IP of a client's last_ip ("10.0.0.5:51234", "[fe80::1]:443"), or ""
    if there is none. Loopback (a client on the server itself, or a local
    proxy) identifies no host. Elasticsearch rejects a row with a bad ip."""
    text = str(address or "").strip()
    if text.startswith("["):
        text = text[1:].partition("]")[0]
    elif text.count(":") == 1:
        text = text.partition(":")[0]
    try:
        ip = ipaddress.ip_address(text.partition("%")[0])
    except ValueError:
        return ""
    return "" if ip.is_loopback or ip.is_unspecified else str(ip)


ECS_OS_TYPES = {"darwin": "macos"}  # the others have the same name in ECS


def host_details(config: dict, run_vql_fn=run_vql) -> dict:
    """{client ID: {ECS field: value}}: each client's OS and the IP it last
    connected from. What the server doesn't know is left out."""
    rows = run_vql_fn(config, "SELECT client_id, os_info.system AS System, os_info.release AS Release, "
                              "last_ip AS LastIp FROM clients()")
    details = {}
    for row in rows:
        system = str(row.get("System") or "").lower()
        fields = {
            "host.ip": _ip_of(row.get("LastIp")),
            "host.os.type": ECS_OS_TYPES.get(system, system),
            "host.os.name": row.get("Release"),
        }
        details[row.get("client_id")] = {name: value for name, value in fields.items() if value}
    return details


def client_list(config: dict, run_vql_fn=run_vql) -> list:
    """Every client the server knows, as dicts for the network map."""
    # The age is computed on the server, so this machine's clock doesn't matter.
    rows = run_vql_fn(config, "SELECT client_id, os_info.hostname AS Hostname, os_info.fqdn AS Fqdn, "
                              "os_info.system AS System, os_info.release AS Release, last_ip AS LastIp, "
                              "now() - last_seen_at / 1000000 AS Age FROM clients()")
    return [{"client_id": row["client_id"],
             "name": row.get("Hostname") or row.get("Fqdn") or row["client_id"],
             "os": str(row.get("System") or "").lower(),
             "release": row.get("Release") or "",
             "last_ip": _ip_of(row.get("LastIp")),
             "age": row.get("Age")}
            for row in rows if row.get("client_id")]


# Both have the same columns.
INTERFACE_ARTIFACTS = ("Generic.Network.InterfaceAddresses", "Windows.Network.InterfaceAddresses")
INTERFACE_COLUMNS = ("Name", "HardwareAddr", "Flags", "IP", "Mask")
ARP_ARTIFACTS = ("Windows.Network.ArpCache", "Linux.Proc.Arp")
ARP_COLUMNS = ("RemoteAddress", "RemoteMACAddress", "InterfaceAlias", "State",
               "IP_address", "HW_type", "Flags", "HW_address", "Mask", "Device")
MAX_MAP_HUNTS = 50  # every search from the network map adds one, so offline clients' last answer may be far back


def newest_rows(config: dict, client_ids, artifacts, columns, run_vql_fn=run_vql, iter_vql_fn=iter_vql) -> tuple:
    """({client ID: (its rows of these artifacts, start time of their hunt)},
    number of hunts that couldn't be read). Hunts are read newest first, and
    all rows of a client come from the newest one that has any, so old and new
    results never mix. Stops once every client is covered."""
    missing, found, failed = set(client_ids), {}, 0
    hunts = [h for h in get_all_hunts(config, run_vql_fn)
             if hunt_started(h) and set(artifacts) & set(get_hunt_artifacts(h))]
    hunts.sort(key=hunt_started, reverse=True)
    for status in hunts[:MAX_MAP_HUNTS]:
        if not missing:
            break
        hunt_id = get_hunt_id(status)
        try:
            for artifact in artifacts:
                if artifact not in get_hunt_artifacts(status):
                    continue
                rows = {}
                for row in get_hunt_results(config, hunt_id, artifact, SHORT_QUERY_TIMEOUT, iter_vql_fn):
                    if row.get("ClientId") in missing:
                        rows.setdefault(row["ClientId"], []).append({key: row.get(key) for key in columns})
                found.update((client_id, (its_rows, hunt_started(status))) for client_id, its_rows in rows.items())
                missing -= rows.keys()
        except grpc.RpcError as exc:
            if exc.code() == grpc.StatusCode.UNAVAILABLE:  # the server is gone, not just this hunt
                raise RuntimeError(f"{exc.code().name}: {exc.details()}") from None
            failed += 1
            log.warning(f"network map: could not read {hunt_id}: {exc.code().name}: {exc.details()}")
    return found, failed


SCAN_DESCRIPTION = "network_map_search"  # without the hunt prefix, so watch mode doesn't export it
SCAN_ARTIFACTS = ("Generic.Network.InterfaceAddresses", *ARP_ARTIFACTS)
SCAN_SECONDS = 600  # the hunt's expiry; until then, opening the map again uses the same one


def _hunts_named(config: dict, description: str, run_vql_fn) -> list:
    """hunt_id, state and Age (seconds since the start) of these hunts, newest first."""
    # The age is computed on the server, so this machine's clock doesn't matter.
    rows = run_vql_fn(config, "SELECT hunt_id, state, now() - start_time / 1000000 AS Age FROM hunts() "
                              "WHERE hunt_description = Description", env={"Description": description})
    return sorted(rows, key=lambda row: row["Age"])


def start_scan(config: dict, reuse: bool = True, run_vql_fn=run_vql) -> str:
    """Ask every client for its addresses and ARP cache; returns the hunt ID.
    With `reuse`, a search that is still running is used instead of a new one."""
    if reuse:
        running = [row for row in _hunts_named(config, SCAN_DESCRIPTION, run_vql_fn)
                   if row.get("state") == "RUNNING" and row["Age"] < SCAN_SECONDS]
        if running:
            return running[0]["hunt_id"]
    return launch_hunt(config, HuntSpec(SCAN_DESCRIPTION, list(SCAN_ARTIFACTS), expires_seconds=SCAN_SECONDS),
                       run_vql_fn)


def scan_progress(config: dict, hunt_id: str, run_vql_fn=run_vql) -> tuple:
    """(clients that have answered, online clients that haven't)."""
    status = get_hunt_status(config, hunt_id, run_vql_fn)
    if status is None:
        raise RuntimeError(f"{hunt_id} is no longer on the server")
    finished, pending, _offline = hunt_progress(config, status, run_vql_fn)
    return finished, pending


ACCOUNTS_DESCRIPTION = "account_baseline"  # without the hunt prefix, so watch mode doesn't export it
ACCOUNTS_ARTIFACT = "Windows.EventLogs.Evtx"
ACCOUNTS_DAYS = 7
ACCOUNTS_SECONDS = 600  # the hunt's expiry, and how long the window waits
ACCOUNTS_FRESH = 3600   # a result this recent is shown instead of reading every log again

# Runs on the server, over the hunt's events, and returns totals: one row per computer, account, logon
# type, source and day. Kind "other logon" counts the events that were left out.
ACCOUNTS_VQL = r"""
-- SYSTEM, services, IIS, anonymous, and the window manager's own accounts.
LET NotPeople = '^S-1-5-(7|17|18|19|20|80-.+|82-.+|90-.+|96-.+)$'

-- An admin's logon makes two linked events; the one that isn't elevated (%%1843) is left out.
LET Kinds = SELECT ClientId, System.Computer AS Computer, int(int=System.TimeCreated.SystemTime) AS Time,
    EventData AS D,
    NOT str(str=EventData.TargetUserSid) =~ NotPeople
      AND NOT str(str=EventData.TargetUserName) =~ '\\$$'
      AND NOT (EventData.TargetLinkedLogonId AND str(str=EventData.ElevatedToken) = '%%1843') AS Person
  FROM hunt_results(hunt_id=HuntId, artifact=ArtifactName)

-- The source is an address, a workstation name, both or neither, depending on the kind of logon.
LET Logons = SELECT ClientId, Computer, Time,
    if(condition=Person, then='logon', else='other logon') AS Kind,
    if(condition=Person, then=str(str=D.TargetUserSid), else='') AS Sid,
    if(condition=Person, then=D.TargetUserName, else='') AS User,
    if(condition=Person, then=D.TargetDomainName, else='') AS Domain,
    if(condition=Person, then=D.LogonType, else=-1) AS LogonType,
    if(condition=Person, then=D.IpAddress, else='') AS Ip,
    if(condition=Person, then=D.WorkstationName, else='') AS Workstation,
    if(condition=Person AND D.LogonType = 9,
       then=format(format='%v\\%v', args=[D.TargetOutboundDomainName, D.TargetOutboundUserName]),
       else='') AS Outbound,
    if(condition=Person, then=int(int=Time / 86400), else=0) AS Day
  FROM Kinds

SELECT ClientId, Kind, Computer, Sid, User, Domain, LogonType, Ip, Workstation, Outbound, Day, count() AS Count,
  min(item=Time) AS First, max(item=Time) AS Last
FROM Logons
GROUP BY format(format='%v|%v|%v|%v|%v|%v|%v|%v',
  args=[ClientId, Kind, Sid, LogonType, Ip, Workstation, Outbound, Day])
"""


@dataclass(frozen=True)
class CollectionProgress:
    """How the Windows clients stand with a hunt; all but `names` are sets of client IDs."""
    names: dict          # {client ID: hostname} of every Windows client
    answered: frozenset  # with or without an error
    failed: frozenset    # those with an error
    waiting: frozenset   # not answered yet, but online or already reading
    unasked: frozenset   # those of `waiting` that the hunt hasn't even reached
    offline: frozenset   # not answered
    addresses: dict = field(default_factory=dict)  # {IP address: hostname} of every client, whatever its OS


def accounts_progress(config: dict, hunt_id: str, run_vql_fn=run_vql) -> CollectionProgress:
    validate_hunt_id(hunt_id)
    # Flows first: a client that answers between the two queries counts as waiting, not the reverse.
    flows = run_vql_fn(config, "SELECT ClientId, Flow.state AS State FROM hunt_flows(hunt_id=HuntId)",
                       env={"HuntId": hunt_id})
    states = {row["ClientId"]: row.get("State") for row in flows if row.get("ClientId")}
    everyone = client_list(config, run_vql_fn)
    clients = [c for c in everyone if c["os"] == "windows"]
    answered = frozenset(c for c, state in states.items() if state in FLOW_ENDED)
    online = {c["client_id"] for c in clients if _is_online(c)}
    # A flow means that the client has connected, even if its last_seen_at says otherwise.
    waiting = frozenset(c["client_id"] for c in clients if c["client_id"] in online | states.keys()) - answered
    return CollectionProgress({c["client_id"]: c["name"] for c in clients}, answered,
                              frozenset(c for c in answered if states[c] == "ERROR"), waiting,
                              waiting - states.keys(),
                              frozenset(c["client_id"] for c in clients) - waiting - answered,
                              {c["last_ip"]: c["name"] for c in everyone if c["last_ip"]})


def _is_online(client: dict) -> bool:
    return client["age"] is not None and client["age"] <= ONLINE_WINDOW


def start_accounts(config: dict, reuse: bool = True, run_vql_fn=run_vql) -> tuple:
    """Collect the logon events (4624) of the last 7 days from every Windows
    client; returns (hunt ID, its age in seconds). With `reuse`, a recent hunt
    that has reached every online client is used instead of a new one."""
    if reuse:
        for row in _hunts_named(config, ACCOUNTS_DESCRIPTION, run_vql_fn):
            if row["Age"] >= ACCOUNTS_FRESH:
                break
            if row.get("state") == "RUNNING" and row["Age"] < ACCOUNTS_SECONDS:
                return row["hunt_id"], row["Age"]
            # A cancelled hunt is STOPPED like an expired one, so look at whom it reached.
            progress = accounts_progress(config, row["hunt_id"], run_vql_fn)
            if progress.answered and not progress.unasked:
                return row["hunt_id"], row["Age"]
    if not any(c["os"] == "windows" and _is_online(c) for c in client_list(config, run_vql_fn)):
        raise RuntimeError("no Windows computer is online")
    # The server's clock, like the ages above.
    start = run_vql_fn(config, "SELECT timestamp(epoch=now() - atoi(string=Seconds)) AS Start FROM scope()",
                       env={"Seconds": str(ACCOUNTS_DAYS * 86400)})[0]["Start"]
    parameters = {"EvtxGlob": r"%SystemRoot%\System32\winevt\Logs\Security.evtx", "IDRegex": "^4624$",
                  "StartDate": start}
    spec = HuntSpec(ACCOUNTS_DESCRIPTION, [ACCOUNTS_ARTIFACT], {ACCOUNTS_ARTIFACT: parameters}, os="windows",
                    expires_seconds=ACCOUNTS_SECONDS)
    return launch_hunt(config, spec, run_vql_fn), 0.0


def account_rows(config: dict, hunt_id: str, run_vql_fn=run_vql) -> list:
    """The totals of ACCOUNTS_VQL; the events themselves stay on the server."""
    validate_hunt_id(hunt_id)
    return run_vql_fn(config, ACCOUNTS_VQL, env={"HuntId": hunt_id, "ArtifactName": ACCOUNTS_ARTIFACT},
                      timeout=ACCOUNTS_SECONDS)


def sample_rows(config: dict, hunt_id: str, artifact: str, limit: int = 5, run_vql_fn=run_vql) -> list:
    """A few result rows of one artifact of a hunt, for the mapping editor."""
    validate_hunt_id(hunt_id)
    vql = f"SELECT * FROM hunt_results(hunt_id=HuntId, artifact=ArtifactName) LIMIT {int(limit)}"
    return run_vql_fn(config, vql, env={"HuntId": hunt_id, "ArtifactName": artifact})


def list_artifacts(config: dict, run_vql_fn=run_vql) -> list:
    """Names of the server's client artifacts (the ones a hunt can collect)."""
    rows = run_vql_fn(config, "SELECT name FROM artifact_definitions() WHERE type = 'client'")
    return sorted(row["name"] for row in rows if row.get("name"))


def check_artifacts(config: dict, names, run_vql_fn=run_vql) -> None:
    """Raises RuntimeError naming the artifacts the server doesn't have: one is
    enough for it to refuse the whole hunt."""
    listed = set(list_artifacts(config, run_vql_fn))
    if missing := [name for name in names if name not in listed]:
        raise RuntimeError(f"nothing was launched, because these artifacts are not on the server: {', '.join(missing)}")


def artifact_descriptions(config: dict, run_vql_fn=run_vql) -> dict:
    """{client artifact: description}, for searching."""
    rows = run_vql_fn(config, "SELECT name, description FROM artifact_definitions() WHERE type = 'client'")
    return {row["name"]: row.get("description") or "" for row in rows if row.get("name")}


def list_mappable_names(config: dict, run_vql_fn=run_vql) -> list:
    """What a mapping can be written for: each client artifact, or for an
    artifact with named sources each Artifact/Source, the name its results
    are stored under."""
    rows = run_vql_fn(config, "SELECT name, sources.name AS Sources FROM artifact_definitions() "
                              "WHERE type = 'client'")
    names = []
    for row in rows:
        artifact = row.get("name")
        if not artifact:
            continue
        sources = [source for source in row.get("Sources") or [] if isinstance(source, str)]
        named = [source for source in sources if source]
        if not named or "" in sources:
            names.append(artifact)
        names.extend(f"{artifact}/{source}" for source in named)
    return sorted(names)


def artifact_parameters(config: dict, names: list, run_vql_fn=run_vql) -> dict:
    """{artifact: [(parameter, default, description)]} for the named artifacts."""
    rows = run_vql_fn(config, "SELECT name, parameters FROM "
                              "artifact_definitions(names=parse_json_array(data=ArtifactNames))",
                      env={"ArtifactNames": json.dumps(list(names))})
    return {row["name"]: [(p["name"], str(p.get("default") or ""), " ".join((p.get("description") or "").split()))
                          for p in row.get("parameters") or []] for row in rows}


def ping(config: dict, run_vql_fn=run_vql, timeout: int = SHORT_QUERY_TIMEOUT) -> None:
    """Raise if the API can't be reached or doesn't accept our certificate."""
    try:
        rows = run_vql_fn(config, "SELECT 1 AS ok FROM scope()", timeout=timeout)
    except grpc.RpcError as exc:  # its str() is a multi-line dump; keep the useful part
        message = f"{exc.code().name}: {exc.details()}"
        address = str(config.get("api_connection_string", ""))
        if exc.code() == grpc.StatusCode.UNAVAILABLE and address.startswith(("127.", "localhost", "[::1]")):
            # The API listens on the server's loopback only: from another machine it needs a tunnel.
            message += (f" (nothing listens on {address}: run this on the Velociraptor server, or open an "
                        f"SSH tunnel first: ssh -N -L {address.rsplit(':', 1)[-1]}:127.0.0.1:"
                        f"{address.rsplit(':', 1)[-1]} <user>@<velociraptor-server>)")
        raise RuntimeError(message) from None
    if not rows:
        raise RuntimeError("Velociraptor answered with no rows")


def parse_hunt_parameters(items) -> dict:
    """["KEY=VALUE", ...] -> {KEY: VALUE}; blank items are ignored."""
    params = {}
    for item in items:
        if not item.strip():
            continue
        key, sep, value = item.partition("=")
        if not sep or not key.strip():
            raise ValueError(f"parameter {item.strip()!r} is not KEY=VALUE")
        params[key.strip()] = value.strip()
    return params


def split_csv(text) -> list:
    return [part.strip() for part in (text or "").split(",") if part.strip()]
