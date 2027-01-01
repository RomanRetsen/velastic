# 3. URL visited by direct IP address

| | |
|---|---|
| Status | ✅ Confirmed: created and run in Kibana |
| Kibana rule name | `[VElastic] URL visited by direct IP address` |
| Rule type | Custom query (Lucene) |
| Severity (risk score) | Critical (99) |
| MITRE ATT&CK | T1105 Ingress Tool Transfer, T1071.001 Web Protocols |
| Kibana export | [`rule.ndjson`](rule.ndjson) |

A browser visited a URL that contains an IPv4 address, typically
`http://203.0.113.7/...` instead of a host name: common for payload downloads,
C2 panels and phishing kits that have no domain.

## Query

```lucene
url.original:/.*[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}.*/
```

## Kibana settings

| Setting (Create rule → Custom query) | Value |
|---|---|
| Name | `[VElastic] URL visited by direct IP address` |
| Description | URL visited by direct IP address |
| Source | data view `velociraptor` (`velociraptor-*,logs-velociraptor*`); better: index pattern `logs-velociraptor.windows_applications_firefox_history-*` |
| Query language | Lucene (a regular expression, which KQL doesn't support) |
| Required fields | `url.original` (keyword) |
| Severity / Risk score | Critical / 99 |
| Max alerts per run | 100 |
| Tags | `velociraptor`, `velastic` |

## Kibana API

The same rule through the Kibana API (`POST /api/detection_engine/rules`,
header `kbn-xsrf: true`), with the index pattern instead of the data view;
set `interval`/`from` to your schedule:

```json
{
  "type": "query",
  "language": "lucene",
  "name": "[VElastic] URL visited by direct IP address",
  "description": "URL visited by direct IP address",
  "severity": "critical",
  "risk_score": 99,
  "max_signals": 100,
  "tags": ["velociraptor", "velastic"],
  "index": ["logs-velociraptor.windows_applications_firefox_history-*"],
  "query": "url.original:/.*[0-9]{1,3}\\.[0-9]{1,3}\\.[0-9]{1,3}\\.[0-9]{1,3}.*/",
  "required_fields": [{ "name": "url.original", "type": "keyword" }],
  "interval": "1h",
  "from": "now-2h",
  "enabled": true
}
```

## Data it needs

A `Windows.Applications.Firefox.History` hunt exported with
[`velo_to_so_full/mappings/elasticsearch/Windows.Applications.Firefox.History.yaml`](../../../velo_to_so_full/mappings/elasticsearch/Windows.Applications.Firefox.History.yaml)
(`url_visited` → `url.original`, `keyword`). That is currently the only
mapping that writes `url.original`: Chrome and Edge history need their own
mapping files before this rule sees them. `@timestamp` is the export time (the
visit time is in `event.start`), so each export alerts on every matching visit
in the history, old ones included, and a re-export alerts again.

## Notes

- A Lucene regular expression must match the whole value, hence the leading
  and trailing `.*`.
- It matches four dot-separated numbers anywhere in the URL, not only in the
  host: version strings in paths or parameters (`?v=1.2.3.4`,
  `/jquery-3.6.0.1/`) match too, and so do local and private addresses
  (`http://127.0.0.1:8080/`, router pages on `192.168.x.x`). For Critical/99
  that is noisy. A stricter, untested variant that only looks at the host:
  `url.original:/[a-zA-Z]+:\/\/[0-9]{1,3}(\.[0-9]{1,3}){3}([:\/].*)?/`, plus
  exclusions for private ranges, e.g. `AND NOT url.original:/[a-zA-Z]+:\/\/(10|127|192\.168)\..*/`.
- IPv6 literals (`http://[2001:db8::1]/`) are not matched.
- Regular-expression queries scan every term of the field; fine at
  browser-history volume.

Back to the [rule index](../../README.md).
