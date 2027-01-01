# Velociraptor → Elasticsearch: Hunt Result Export

*A walkthrough of `tools/query_velo.py` and `velo_to_so_full/`*

---

## 1. What This Product Is

A small framework that bridges two DFIR tools that don't natively talk to each other:

- **Velociraptor**: endpoint DFIR/hunting server. It holds raw collection results per client.
- **Elasticsearch** (with Kibana): where analysts already search and triage logs. The tested setup is **Security Onion (SO)**, a SOC/NSM platform built on it.

The framework pulls **finished hunt results** out of Velociraptor over its gRPC API and writes them into Elasticsearch as ECS-mapped `logs-velociraptor.<artifact>-default` data streams. Hunt data then sits alongside the network and host telemetry analysts already work with, and anything that targets `logs-*` (rules, dashboards, data views) sees it too.

Two components, one repo:
- `tools/query_velo.py`: ad-hoc VQL query CLI, used for exploration
- `velo_to_so_full/` ("VElastic"): the exporter, driven by one YAML mapping file per artifact. It has two front ends over one shared core:
  - `velastic_cli.py`: the command line (`--hunt`, `--watch`, `--launch`). `export.py` is the old name and still works. `vopen_cli.py` and `vopen_gui.py` do the same for OpenSearch and Wazuh.
  - `velastic_gui.py`: a PyQt6 desktop app that does the same things and adds a mapping editor and a hunt launcher (section 13).

See `docs/code-structure.png` for how the modules fit together.

---

## 2. Background: What Is gRPC?

- A Google RPC framework: a client calls a method on a server as if it were a local function call.
- Uses **Protocol Buffers (protobuf)** to define request/response messages and services in a `.proto` file, then generates strongly typed client/server code.
- Runs over HTTP/2 and supports **streaming** responses (one call can return many messages over time). Velociraptor returns query results this way.
- Here, gRPC is secured with **mutual TLS (mTLS)**: both client and server present certificates. That's why `api_client.yaml` carries a private key and cert, not just a URL.

In this codebase, `api_pb2.py` / `api_pb2_grpc.py` are the *generated* protobuf/gRPC stubs. We never hand-write the wire protocol; we only call `stub.Query(request)`.

---

## 3. Background: What Is `pyvelociraptor`?

- An external PyPI package (not vendored in this repo) maintained alongside the Velociraptor project.
- Provides two things the tools depend on:
  - `LoadConfigFile(path)`: parses `api_client.yaml` into a dict (connection string, CA cert, client cert/key).
  - `api_pb2` / `api_pb2_grpc`: the generated gRPC stubs for Velociraptor's `APIStub.Query()` RPC.
- It does **not** wrap query execution or result parsing. `velo_to_so_full/velociraptor.py` builds its own thin `iter_vql()` on top of it (see section 6).

---

## 4. Background: The `elasticsearch` Python Module

- The official Elasticsearch client library, used only in `velo_to_so_full/es_index.py`; `os_index.py` is its OpenSearch twin, for vopen.
- Pieces used here:
  - `Elasticsearch(url, basic_auth=..., verify_certs=..., request_timeout=..., retry_on_timeout=True, max_retries=5)`: the client. It retries a timed-out or dropped request by itself.
  - `elasticsearch.helpers.streaming_bulk(es, actions, chunk_size=2000, max_chunk_bytes=10 MB, ...)`: takes a lazy stream of actions and sends them as `_bulk` requests, one chunk at a time, yielding one result per row. It also retries rows rejected with 429 (overloaded), with backoff.
  - `indices.put_index_template()`, `indices.refresh()`, `count()`: create the per-artifact template and verify each import.
- Each "action" is a dict: `{"_op_type": "create", "_index": ..., "_id": ..., "_source": ...}`. That's the data stream name, a deterministic document ID and the mapped ECS document.

---

## 5. The Connection Pattern

`query_velo.py` and `velo_to_so_full/velociraptor.py` connect the same way:

```python
creds = grpc.ssl_channel_credentials(
    root_certificates=config["ca_certificate"].encode(),
    private_key=config["client_private_key"].encode(),
    certificate_chain=config["client_cert"].encode(),
)
options = (("grpc.ssl_target_name_override", "VelociraptorServer"),)
with grpc.secure_channel(config["api_connection_string"], creds, options) as channel:
    stub = api_pb2_grpc.APIStub(channel)
    ...
```

The `ssl_target_name_override` is **not optional boilerplate**. Velociraptor's server presents a self-signed cert for the fixed CN `VelociraptorServer`, whatever host or IP you actually dial. Without the override, TLS verification fails.

The exporter adds three options: a 256 MB maximum message size (large rows can exceed gRPC's 4 MB default), a keepalive ping every 6 minutes, and a query timeout (`--velo-timeout`, 6 h by default) long enough to cover indexing a big hunt.

---

## 6. From Query to Rows: `iter_vql()` / `iter_rows()`

Velociraptor's `stub.Query()` returns a **stream** of `VQLResponse` messages, not one blob. Each message is either:

- a JSON-encoded batch of result rows (`response.Response`), or
- a log line (`response.log`) with progress or diagnostic text from the server.

The request asks for at most **1,000 rows per message** (`max_row=1000`) and a message at least every second (`max_wait=1`). `iter_rows()` turns that stream into a generator of single rows:

```python
def iter_rows(responses):
    for response in responses:
        if response.Response:
            yield from json.loads(response.Response)
        elif response.log and "error" in response.log.lower():
            log.warning(f"velociraptor: {response.log.strip()}")
```

(Simplified: the real function also calls an `on_batch(row_count)` callback per batch, which drives the progress output.)

Rows are handed on one at a time as they arrive; a hunt's results are never collected into one list. `run_vql()` (which does build a list) is used only for small queries such as `hunts()`, with a 120 s timeout. `query_velo.py` follows the same pattern but prints each row as newline-delimited JSON.

Server log lines and the tool's own messages go through one Python logger, `velastic`. The CLI prints them (progress on stdout, warnings and errors as `LOG:` lines on stderr); the GUI shows them in its log pane.

---

## 7. Hunt-Specific VQL Helpers

`velociraptor.py` layers hunt-domain helpers on top of `iter_vql()`:

| Helper | VQL it runs |
|---|---|
| `get_all_hunts()` | `SELECT * FROM hunts()` |
| `get_hunt_status(hunt_id)` | `SELECT * FROM hunts() WHERE hunt_id = HuntId` |
| `get_hunt_results(hunt_id, artifact)` | `SELECT * FROM hunt_results(hunt_id=HuntId, artifact=ArtifactName)`, streamed |
| `launch_hunt(spec)` | `SELECT hunt(description=..., artifacts=..., expires=..., pause=FALSE, ...) AS Hunt FROM scope()` |
| `sample_rows()`, `list_artifacts()`, `ping()` | small lookups for the GUI's mapping editor, launch dialog and connection tests |

Values are never pasted into the VQL text. They travel as query variables (`VQLCollectorArgs.env`: `HuntId`, `ArtifactName`, `HuntDescription` …), so a hunt ID or description can't change the query. Variable names must not be VQL keywords (`Desc` fails because of `DESC`).

Plus pure-Python checks:
- `is_hunt_finished()` → `State == "STOPPED"`
- `matches_hunt_prefix()` → the hunt description starts with `--hunt-prefix` (default `export_`)
- `get_hunt_artifacts()` → the list of artifacts a hunt collected
- `validate_hunt_id()` → checks the `H.<alnum>` format before any query runs

---

## 8. Mapping Strategy: One YAML File per Artifact

```yaml
# velo_to_so_full/mappings/elasticsearch/Windows.System.Pslist.yaml
artifact: Windows.System.Pslist
fields:
  Pid:         {target: process.pid,          type: long}
  Ppid:        {target: process.parent.pid,   type: long}
  Name:        {target: process.name,         type: keyword}
  CommandLine: {target: process.command_line, type: keyword}
  Exe:         {target: process.executable,   type: keyword}
```

- **Allowlist**: only listed columns are indexed, renamed to their ECS `target`. Everything else is dropped.
- **Typed**: `ensure_index_template()` builds an index template from the mapping, so each field gets the listed Elasticsearch type (`keyword`, `text`, `ip`, `long`, `double`, `date`, `boolean`, or `object`, which copies a whole dictionary such as Evtx's `EventData` and indexes every subfield as keyword).
- **Added to every document**: `@timestamp`, `host.id` / `host.name`, `event.dataset` (`velociraptor.<artifact>`, which also names the data stream) and `velociraptor.hunt_id`; when known, also `host.ip`, `host.os.type` / `host.os.name` and `velociraptor.flow_id`.
- **No mapping, no export**: an artifact without a mapping file is skipped and logged. There is no fallback.
- Mapping files are re-read on every `--watch` poll, so adding or editing one needs no restart. An invalid file keeps the previous set in use.
- Write them by hand, or in the GUI's mapping editor, which fills a table from a finished hunt's sample rows (section 14).
- Mapped today: `Windows.System.Pslist`, `Linux.Sys.Pslist`, `Windows.Applications.Firefox.History`, `Windows.EventLogs.Evtx` (Winlogbeat-style `winlog.*` fields, so rules written for Winlogbeat data match).

---

## 9. End-to-End Flow (One Hunt)

```
 ┌────────────────┐  gRPC/mTLS, ≤1,000 rows/msg  ┌──────────────┐
 │ velo_to_so_full│ ◀─────────────────────────── │ Velociraptor │
 │  exporter.py   │                              │  gRPC API    │
 └───────┬────────┘                              └──────────────┘
         │ one row at a time: _id + normalize_row_full()
         ▼
 ┌────────────────┐  _bulk, 2,000 rows or 10 MB  ┌──────────────┐
 │ streaming_bulk │ ───────────────────────────▶ │ Elasticsearch│
 │                │ ◀─────────────────────────── │              │
 └────────────────┘  per-row status, then count  └──────────────┘
```

`export_hunt()` in `exporter.py` ties it together: fetch status → confirm `STOPPED` → for each mapped artifact: create/update the index template → stream rows → map each row → bulk-index in chunks → verify the import. The CLI and the GUI call this same function. See `docs/streaming-pipeline.png` for the detailed picture and `docs/operational-cycle.png` for the whole launch → watch → export loop.

---

## 10. Streaming: 1M+ Rows in Flat Memory

- One VQL query per artifact, read as a stream: a 1M-row artifact arrives as about 1,000 gRPC messages.
- Each row is turned into a bulk action as it arrives (`ActionStream`) and sent in `_bulk` requests of 2,000 rows or 10 MB, whichever comes first, two requests at a time: at least 500 requests for 1M rows (`--chunk-size` and `--es-workers` change these).
- **Pull, not push**: the code reads the next row only when `streaming_bulk` needs it. While a bulk request is in flight, gRPC keeps receiving in the background, but only up to its flow-control window, so fetching mostly overlaps indexing and memory stays bounded. A slow Elasticsearch slows the export down instead of filling memory.
- **Elasticsearch sets the pace**: measured on the single-node SO cluster with 100k real Pslist rows, fetching alone ran at about 6,600 rows/s and indexing alone at about 3,800 rows/s, and the whole export took about as long as indexing alone. A separate reader thread ("prefetch") was tried and was only about 13% faster, within run-to-run noise, so it was dropped to keep the code simple. That was with 500-row chunks sent one at a time. On a local test Elasticsearch, 2,000-row chunks sent two at a time index about 1.6 times as fast; `tools/bench_es.py` measures it on your own server. An export can't go faster than Velociraptor delivers rows.
- **Progress**: the CLI prints one stdout line per batch fetched from Velociraptor and per chunk indexed (with new / already present / failed counts and rows/s), then a final `exported …` and `verified …` line per artifact. The GUI shows the same counts in a progress bar.
- **Stop**: the GUI's Stop button sets a `threading.Event` that the export checks per row and per bulk chunk (`ExportCancelled`); the gRPC stream is closed cleanly. A stopped hunt isn't recorded, so the next export fills in what's missing.
- Only a few chunks are in memory at a time: up to two being sent, plus the next one being read. The one thing that grows with the hunt is the set of unique-row hashes kept for verification. Test bench peak for 1M rows: about 134 MB, versus about 4 GB when the whole hunt was loaded first.
- **429 (overloaded)**: only the rejected rows are re-sent, with backoff 2, 4, 8 … 60 s, up to 8 times (about 4 minutes per chunk).
- **Timeouts / dropped connections**: the client retries that one request (up to 5 times, `--es-timeout` 120 s), so one slow chunk never restarts the artifact.

---

## 11. Mode 1: Export by Hunt ID

```bash
cd velo_to_so_full
python3 velastic_cli.py --config ../api_client.yaml \
  --es-url https://elasticsearch-host:9200 \
  --es-user elastic --es-password '<password>' \
  --hunt H.C1234567
```

- One-shot: validates the hunt ID format, confirms the hunt exists and is finished (`STOPPED`), exports every artifact that has a mapping, then exits.
- Fails loudly if the hunt doesn't exist, isn't finished, or none of its artifacts has a mapping: one `LOG:` line on stderr and exit code 1. This mode assumes the operator knows what they're exporting.
- `--hunt` ignores the `export_` description prefix, and records the hunt in `velastic-state.json`, so `--watch` won't export it again.
- In the GUI: **Export hunt…**, which lists the finished hunts on the server.

---

## 12. Mode 2: `--watch` (Continuous New-Hunt Ingestion)

```bash
python3 velastic_cli.py --config ../api_client.yaml \
  --es-url https://elasticsearch-host:9200 \
  --es-user elastic --es-password '<password>' \
  --watch
```

- Polls `SELECT * FROM hunts()` every `--poll-interval` seconds (default 600, counted from the end of the previous poll, so polls and exports never overlap) and logs a one-line summary per poll.
- Stops each running `export_` hunt once every online client it targets has answered (`auto_stop`, on by default), and exports it in the same poll.
- Exports every hunt that is `STOPPED`, has a description starting with `export_`, has at least one mapped artifact (results holding secrets need `allow_sensitive`), and isn't already recorded in `velastic-state.json`.
- Persists progress to `velastic-state.json` (`exported_hunts`, `failed_hunts`), so it survives restarts.
- **Fault isolation**: `poll_once()` catches and logs a hunt's failure, and a poll that fails as a whole (server down) is logged and retried; the loop keeps going.
- **One artifact failing** doesn't stop the hunt's other artifacts; the hunt then counts as failed.
- A hunt that fails verification or has a failing artifact is retried on the next poll, up to `--max-attempts` (default 3), then recorded under `failed_hunts` and skipped. Other errors (for example, Elasticsearch unreachable) are retried indefinitely.
- In the GUI: **Start watch** / **Stop**, with the countdown to the next poll always visible (minimum interval 10 s), and **Poll now**.

---

## 13. Mode 3: `--launch` (Start a Hunt That Watch Mode Will Export)

```bash
python3 velastic_cli.py --launch --launch-artifacts Windows.System.Pslist \
  --launch-description export_pslist_sweep --launch-expires 3600
```

- Builds `hunt(description=..., artifacts=..., expires=now() + ..., pause=FALSE)` with every value passed as a VQL variable. Optional targeting: OS, include/exclude labels, artifact parameters.
- Prints the bare hunt ID on stdout (`ID=$(python3 velastic_cli.py --launch ...)` works); the `launched hunt` line goes to stderr.
- Warns if the description doesn't start with the `--hunt-prefix`, because watch mode would then ignore the hunt.
- In the GUI: **Launch hunt…** (section 14).

---

## 14. The Desktop App: `velastic_gui.py`

```bash
cd velo_to_so_full
VELO_ES_PASSWORD='<password>' python3 velastic_gui.py --es-url https://elasticsearch-host:9200 --es-user elastic
```

- Same options as the CLI, all adjustable in **Settings…** (with Velociraptor and Elasticsearch connection tests). If no password is given by flag or environment, it asks once and keeps it in memory only.
- Opens centred at 3/4 of the screen. Most of the window is the live **activity log** (filter, auto-scroll, save); a narrow side panel lists **processed hunts, newest first** (exported, retrying, failed, and optionally the ones still waiting). Right-click a hunt to re-export it, reset a failure, or filter the log to it.
- **Nothing starts automatically.** Start watch, Poll now, Export hunt… and Launch hunt… all wait for a button press.
- **Never freezes**: every Velociraptor and Elasticsearch job runs on one background `QThread` worker, one at a time, talking to the window only through Qt signals. Short dialog lookups (hunt list, artifact list, sample rows) run on Qt's thread pool.
- **Launch hunt…**: tick mapped artifacts (or show all server artifacts), set targeting and expiry; the dialog shows the exact VQL and variables before it runs.
- **Mappings…**: pick an artifact, fetch sample rows from a finished hunt, tick the fields to keep, set the ECS target and type, preview the YAML, save. If a field's type changes, it offers a data stream rollover so the new type applies.
- The status bar shows a green/red light for each connection (a quick ping of both servers at startup, every 30 seconds and after a settings change; hover for details), the current job and the countdown.

---

## 15. One Process at a Time, One Set of Options

- **Single instance**: `instance_lock.py` takes an `flock` on `velastic.lock`. Only one VElastic process runs at a time, CLI or GUI, in any mode (including `--launch` and `--hunt`). A second one refuses to start and names the holder (pid, mode, start time).
- **Option precedence**: flag > environment (`VELO_ES_USER`, `VELO_ES_PASSWORD`) > `velastic.yaml` > default (`config.py`). The GUI's Settings → Save writes only values that differ from the defaults, and never the password. Default paths (`api_client.yaml`, `velastic-state.json`, `mappings/elasticsearch/`, `velastic.yaml`, `velastic.lock`) are absolute, next to the tool.
- **Logging**: everything goes through the `velastic` logger; the CLI prints it, the GUI shows it in the log pane.

---

## 16. Verification: Every Import Is Re-Checked

After the last row of an artifact, `verify_artifact()`:

1. Fails if Elasticsearch rejected any row, logging the first error's status and reason.
2. Refreshes the data stream and counts documents where `velociraptor.hunt_id` is this hunt.
3. Compares that count with the number of `_id`s sent, one per row (identical rows are numbered `-2`, `-3`, ..., so none collapses).
4. Logs `verified N documents`, or raises `ExportVerificationError` so `--watch` retries it.

Only verified hunts are marked exported.

---

## 17. Idempotency: Why Re-Running Doesn't Duplicate

Each row gets a deterministic Elasticsearch `_id`:

```python
_id = f"{hunt_id}-{normalized_artifact_name(artifact)}-{sha256(row)[:16]}"
```

- Data streams are append-only, so the tool uses `create` operations. When a hunt is exported again, rows already present come back as **409 conflicts** and are counted as "already present". Only missing rows are added, so a retry fills gaps.
- **Caveat**: `_id` uniqueness only holds within one backing index. A re-export after a data stream rollover can create duplicates.
- **Identical rows**: the hash covers the row's content, so two identical rows (e.g. equal log lines in the same second) would share a hash. The second gets `-2`, the third `-3`, and so on. Identical rows are interchangeable, so the numbering is the same on every export and nothing collapses.

---

## 18. Operational Notes & Reliability

- **Idempotent by design** (section 17): safe to re-run, safe after crashes.
- **Bounded memory** (section 10): hunt size doesn't change the memory footprint.
- **Atomic state writes**: `velastic-state.json` is written to a temp file, then `os.replace()`d, so a kill mid-write can't corrupt it.
- **Fault isolation in `--watch`**: one bad hunt, or one failed poll, never stops the polling loop.
- **One at a time** (section 15): the lock file stops two exporters from racing on `velastic-state.json`.
- **Index templates apply at backing-index creation**: changing a field's `type` needs a `POST <data-stream>/_rollover` (no ILM policy is set).
- **Secrets discipline**: `api_client.yaml` embeds a live mTLS private key. It's gitignored and must never be echoed into logs, commits or third-party tools.
- Tests: `cd velo_to_so_full && pytest -v` (301 tests; the GUI tests run Qt offscreen).

---

## 19. Next Steps

**For the presentation:**
- Add a live or recorded demo of section 9's flow against a real hunt: raw VQL JSON beside the indexed ECS document in Kibana.
- Consider a short "why not use Velociraptor's own Elastic upload" slide if that question is likely from the audience.

**For the product:**
- Pick the next 3–5 artifacts to map based on what analysts want to search and alert on.
