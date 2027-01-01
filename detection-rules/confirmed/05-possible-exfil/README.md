# 5. Possible Exfil

| | |
|---|---|
| Status | ✅ Confirmed: created and run in Kibana |
| Kibana rule name | `[VElastic] Possible Exfil` |
| Rule type | ES|QL |
| Severity (risk score) | High (73) |
| MITRE ATT&CK | T1041 Exfiltration Over C2 Channel, T1567 Exfiltration Over Web Service |
| Kibana export | [`rule.ndjson`](rule.ndjson) |

Applications, other than browsers and a few known chatty programs, that sent
more than 1 MB in total according to the Windows SRUM database. SRUM records,
per hour, how many bytes each application sent and received, and keeps
about 30 days of it: a program that uploaded data shows up even if it has
since been deleted.

## Query

```esql
FROM logs-velociraptor.*
| WHERE event.dataset == "velociraptor.windows_forensics_srum_network_usage"
| STATS total_mb_sent = SUM(srum.bytes_sent) / 1048576.0,
        total_records = COUNT(*)
  BY host.name, process.executable
| WHERE
total_mb_sent > 1
AND NOT process.executable RLIKE """.*\\(chrome|msedge|firefox|Teams|OneDrive|svchost)\.exe"""
| SORT total_mb_sent DESC
```

## Kibana settings

| Setting (Create rule → ES|QL) | Value |
|---|---|
| Name | `[VElastic] Possible Exfil` |
| Description | [VElastic] Possible Exfil |
| Query | the query above (ES|QL; no data view or index pattern: `FROM` names the source) |
| Severity / Risk score | High / 73 |
| Max alerts per run | 100 |
| Tags | `velociraptor`, `velastic` |

## Kibana API

The same rule through the Kibana API (`POST /api/detection_engine/rules`,
header `kbn-xsrf: true`); set `interval`/`from` to your schedule (see the
notes):

```json
{
  "type": "esql",
  "language": "esql",
  "name": "[VElastic] Possible Exfil",
  "description": "[VElastic] Possible Exfil",
  "severity": "high",
  "risk_score": 73,
  "max_signals": 100,
  "tags": [
    "velociraptor",
    "velastic"
  ],
  "query": "FROM logs-velociraptor.*\n| WHERE event.dataset == \"velociraptor.windows_forensics_srum_network_usage\"\n| STATS total_mb_sent = SUM(srum.bytes_sent) / 1048576.0,\n        total_records = COUNT(*)\n  BY host.name, process.executable\n| WHERE\ntotal_mb_sent > 1\nAND NOT process.executable RLIKE \"\"\".*\\\\(chrome|msedge|firefox|Teams|OneDrive|svchost)\\.exe\"\"\"\n| SORT total_mb_sent DESC",
  "interval": "1h",
  "from": "now-2h",
  "enabled": true
}
```

## Data it needs

A `Windows.Forensics.SRUM` hunt exported with the per-source
mapping [`velo_to_so_full/mappings/elasticsearch/Windows.Forensics.SRUM@Network Usage.yaml`](../../../velo_to_so_full/mappings/elasticsearch/Windows.Forensics.SRUM%40Network%20Usage.yaml)
(branch `multi-source-mappings`, 2026-12-05): `BytesSent` → `srum.bytes_sent`
(`long`), `App` → `process.executable` (`keyword`, **lowercased**),
`TimeStamp` → `@timestamp`. Before that feature, SRUM hunts exported no rows.

## Notes

- **Case:** the mapping lowercases `App`, and `RLIKE` is case-sensitive, so
  `Teams` and `OneDrive` in the exclusion never match and those apps still
  alert. Write the pattern in lower case:
  `""".*\\(chrome|msedge|firefox|teams|onedrive|svchost)\.exe"""`.
- **Time window:** `@timestamp` is the SRUM record time, up to about 30 days
  before the hunt, not the export time. Kibana only searches documents whose
  `@timestamp` falls in the rule's window (interval + look-back), so a short
  look-back sees nothing from a fresh export. Give the rule a look-back that
  covers the SRUM history (e.g. `from: now-31d`) and run it rarely (e.g. once
  a day after the SRUM hunts). Not yet confirmed on this rule.
- **Repeated alerts:** an aggregating ES|QL query (`STATS`) creates a new alert
  per result row on every run, so with a long look-back the same host and
  application alert every run. Use alert suppression on `host.name`,
  `process.executable` (Rule settings → Suppress alerts by), or accept one
  batch per run.
- **Threshold:** the sum is over the whole window, so 1 MB is low: Windows
  Update, Defender (`msmpeng.exe`), backup and sync tools pass it easily on
  most hosts. A per-hour view is closer to "a burst of uploads":
  `BY host.name, process.executable, hour = BUCKET(@timestamp, 1 hour)` with a
  higher threshold (say `> 100`). Untested.
- `App` is not always a path: services and Store apps appear as names
  (`microsoft.windows.search_…`), and system traffic as an empty string, which
  this query groups as one `process.executable: ""` row.
- `FROM logs-velociraptor.windows_forensics_srum_network_usage-*` instead of
  `logs-velociraptor.*` reads only the one data stream (the `WHERE` on
  `event.dataset` then becomes optional).

Back to the [rule index](../../README.md).
