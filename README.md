# VElastic

VElastic is a tool that sends the results of
[Velociraptor](https://docs.velociraptor.app/) hunts to
[Security Onion](https://securityonionsolutions.com/).

You run a hunt in Velociraptor across your endpoints; VElastic takes the
results (process lists, event logs, Prefetch, USN journal, SRUM, ...),
converts them to the Elastic Common Schema (ECS) and indexes them into
Security Onion's Elasticsearch. There you can search them alongside your other
logs and run Kibana detection rules (KQL, EQL, ES|QL) over them; a set of
ready-made rules is in [`detection-rules/`](detection-rules/).

It comes as a command-line tool and a desktop GUI.

Results land in `logs-velociraptor.<artifact>-default` data streams, so
anything that matches `logs-*` sees them.

![Operational cycle](docs/operational-cycle.png)

## What's here

| Path | What it is |
|---|---|
| [`velo_to_so_full/`](velo_to_so_full/) | **VElastic**: the exporter. CLI (`velastic_cli.py`) and PyQt6 GUI (`velastic_gui.py`) over a shared core. |
| [`velo_to_so_full/mappings/`](velo_to_so_full/mappings/) | One YAML allowlist per artifact: which fields to export, their ECS names and Elasticsearch types. |
| [`tools/query_velo.py`](tools/query_velo.py) | Small CLI to run any VQL query over the gRPC API and print the rows as JSON lines (also used to launch hunts). |
| [`detection-rules/`](detection-rules/) | Elastic detection rules (EQL, KQL, ES\|QL) over the exported data, one folder per rule: `confirmed/` (run in Kibana, with the Kibana export) and `proposed/` (not yet tested). |
| [`custom-velo-hunts/`](custom-velo-hunts/) | Custom Velociraptor artifacts the rules need (e.g. IIS logs). |
| [`docs/`](docs/) | Architecture diagrams and presentations. |

## Features

- **Hunt-based export:** one-shot (`--hunt H.xxxx`) or continuous (`--watch`):
  it polls for stopped hunts whose description starts with `export_`.
- **Mapping-driven normalization:** only fields listed in a mapping are
  indexed, renamed to ECS (Evtx follows Winlogbeat's `winlog.*` layout so
  stock rules match) and typed through an index template. Multi-source
  artifacts (e.g. SRUM) map per source.
- **Streaming:** rows go from gRPC to the Elasticsearch bulk API without being
  held in memory, so million-row hunts are fine.
- **Idempotent:** deterministic document IDs, so re-exporting a hunt does not
  create duplicates.
- **Verified:** every export is checked by counting the documents in
  Elasticsearch; failures are retried and recorded in `state.json`.
- **GUI:** settings (applied at once), hunt launch, export with progress/ETA,
  watch mode, mapping editor, server health indicators, and CPU/memory gauges.
- **Single instance:** a lock file keeps two VElastic processes (CLI or GUI)
  from exporting at the same time.

## Screenshot

The GUI in watch mode: processed hunts on the left, the activity log on the
right, and the progress of the current export at the bottom.

![VElastic GUI](docs/velastic-gui.png)

## Requirements

- Velociraptor server with the gRPC API enabled and an API user
  (`api` role to export; `investigator` too if you want to launch hunts).
- Security Onion 2.4 (Elasticsearch 8/9) reachable on port 9200.
- For the EQL and ES|QL rules in `detection-rules/`: the Elastic Security app
  in Kibana (Security Onion's own Detections module takes Sigma, Suricata and
  YARA only).
- Python 3.10+ (tested on 3.12). On Linux the GUI also needs `libxcb-cursor0` (Qt ≥ 6.5).

Full setup (API user, certificates, Elasticsearch user and firewall) is in
[INSTALL.md](INSTALL.md).

## Quick start

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r velo_to_so_full/requirements.txt

# API client config, generated on the Velociraptor server (holds a private key: keep it secret)
#   velociraptor --config server.config.yaml config api_client --name=<api-user> --role=api api_client.yaml

# Test the connection
python3 tools/query_velo.py --config api_client.yaml --vql "SELECT * FROM info()"

# Launch a hunt (prints its ID)
python3 tools/query_velo.py --vql "SELECT hunt(description='export_pslist', artifacts='Windows.System.Pslist', expires=now() + 3600, pause=FALSE) AS Hunt FROM scope()"

# Export it once it has stopped
cd velo_to_so_full
python3 velastic_cli.py --config ../api_client.yaml \
  --es-url https://<security-onion-manager>:9200 \
  --es-user <user> --es-password '<password>' \
  --hunt H.XXXXXXXX

# ...or keep exporting every finished export_* hunt
python3 velastic_cli.py --config ../api_client.yaml --es-url https://<security-onion-manager>:9200 --watch

# GUI with the same options
python3 velastic_gui.py
```

Options can also live in `velo_to_so_full/velastic.yaml` (start from
[`velastic.example.yaml`](velo_to_so_full/velastic.example.yaml)), which never holds
the password; `VELO_ES_USER` and `VELO_ES_PASSWORD` work as environment
variables. All flags, mapping-file syntax and troubleshooting are in
[velo_to_so_full/USAGE.md](velo_to_so_full/USAGE.md).

## Supported artifacts

Mappings are included for:

- `Windows.System.Pslist`, `Linux.Sys.Pslist`
- `Windows.EventLogs.Evtx`
- `Windows.Forensics.Prefetch`, `Windows.Forensics.Usn`
- `Windows.Forensics.SRUM` (Application Resource Usage, Execution Stats,
  Network Connections, Network Usage)
- `Windows.System.Services`
- `Windows.Applications.Firefox.History`
- `Exchange.Windows.NTFS.Timestomp`
- `Custom.Velastic.Applications.IISLogs`, a custom IIS log artifact in
  [`custom-velo-hunts/`](custom-velo-hunts/) (upload it to Velociraptor first)

To add an artifact, drop a `<Artifact.Name>.yaml` into `mappings/` (see
`Windows.System.Pslist.yaml` for a worked example) or use the GUI's mapping
editor. Artifacts without a mapping are not exported.
[CONTRIBUTING.md](CONTRIBUTING.md) lists every file a new mapping or rule
touches; the tests check that none was missed.

## Detection rules

[`detection-rules/`](detection-rules/) has one folder per rule, each with a
README (what it detects, the query, Kibana settings, the data it needs, test
results and limits):

- `confirmed/`: created and run in Kibana, with the rule's Kibana export
  (`rule.ndjson`) to import under Security → Rules → Import rules.
- `proposed/`: written but not yet run on real data, including rules for the
  NemesIIS IIS/ASP.NET exploit (CVE-2026-142748).

The [index](detection-rules/README.md) lists them all, with the conventions
they share.

## Tests

```bash
cd velo_to_so_full && pytest -v
```

## Known limitations

- A hunt is exported only once its state is `STOPPED`: launch it with a short
  `expires=` or stop it yourself.
- Document IDs are content hashes, so two different rows with identical field
  values collapse into one document.
- After a data-stream rollover, re-exporting a hunt can create duplicates.
- Changing a field's type in a mapping needs a `POST <data-stream>/_rollover`
  before it takes effect.

## Security

`api_client.yaml` (and any Velociraptor client config) contains a private key
and certificates. They are gitignored: never commit or share them.
[`api_client.example.yaml`](api_client.example.yaml) shows the layout with
placeholders. To report a
security problem, see [SECURITY.md](SECURITY.md).

## License

[Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for attributions and
trademarks.
