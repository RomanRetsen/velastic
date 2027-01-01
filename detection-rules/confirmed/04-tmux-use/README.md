# 4. Tmux use

| | |
|---|---|
| Status | ✅ Confirmed: created and run in Kibana |
| Kibana rule name | `[VElastic] Tmux use` |
| Rule type | Custom query (KQL) |
| Severity (risk score) | Low (21) |
| MITRE ATT&CK | T1059.004 Unix Shell |
| Kibana export | [`rule.ndjson`](rule.ndjson) |

A running `tmux` process. tmux keeps a shell alive after the SSH session that
started it disconnects, so attackers use it to keep long-running tools (and
their access) on a Linux host. Low severity: on many hosts it is normal admin
use, so it serves as context rather than an incident on its own.

## Query

```kql
process.executable : *tmux*
```

## Kibana settings

| Setting (Create rule → Custom query) | Value |
|---|---|
| Name | `[VElastic] Tmux use` |
| Description | [VElastic] Tmux use |
| Source | data view `velociraptor` (`velociraptor-*,logs-velociraptor*`); better: index pattern `logs-velociraptor.linux_sys_pslist-*` |
| Query language | KQL |
| Severity / Risk score | Low / 21 |
| Max alerts per run | 100 |
| Tags | `velociraptor`, `velastic` |
| Schedule → Runs every | `5m` |

## Kibana API

The same rule through the Kibana API (`POST /api/detection_engine/rules`,
header `kbn-xsrf: true`), with the index pattern instead of the data view:

```json
{
  "type": "query",
  "language": "kuery",
  "name": "[VElastic] Tmux use",
  "description": "[VElastic] Tmux use",
  "severity": "low",
  "risk_score": 21,
  "max_signals": 100,
  "tags": ["velociraptor", "velastic"],
  "index": ["logs-velociraptor.linux_sys_pslist-*"],
  "query": "process.executable : *tmux*",
  "interval": "5m",
  "from": "now-6m",
  "enabled": true
}
```

## Data it needs

A `Linux.Sys.Pslist` hunt exported with
[`velo_to_so_full/mappings/elasticsearch/Linux.Sys.Pslist.yaml`](../../../velo_to_so_full/mappings/elasticsearch/Linux.Sys.Pslist.yaml) (`Exe` →
`process.executable`, `keyword`). Pslist is a snapshot and `@timestamp` is the
export time, so every export alerts once per tmux process running when the
hunt ran, and a re-export alerts again. With a 5-minute schedule the rule has
to run shortly after the export: the default look-back (`now-6m`) covers
that.

## Notes

- Without the index pattern the query also searches `Windows.System.Pslist`
  and `Windows.System.Services` documents, which write `process.executable`
  too (harmless, they rarely contain tmux), and leftover `velociraptor-*`
  indices of the removed light tool. Adding
  `event.dataset: velociraptor.linux_sys_pslist and` to the query has the
  same effect.
- `*tmux*` is case-sensitive on this `keyword` field (see the case note under
  [rule 2](../../confirmed/02-suspicious-services-running/)) and matches anything with tmux in its path, e.g. a renamed copy
  under `/tmp/tmux-…`. A renamed binary (say `/tmp/.x`) is not caught. The
  Linux Pslist mapping has no hash (`Hash` is a nested object it leaves out),
  and its `process.command_line` is a `keyword` (the whole command line, as
  in every mapping), so `process.command_line : *tmux*` also works.
  Data streams exported while it was still `text` need a rollover first.
- screen (`*/screen*`) and `nohup` serve the same purpose and can be added
  the same way.

Back to the [rule index](../../README.md).
