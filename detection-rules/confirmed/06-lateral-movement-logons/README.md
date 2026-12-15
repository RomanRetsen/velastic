# 6. Possible Lateral movement

| | |
|---|---|
| Status | ✅ Confirmed: created and run in Kibana |
| Kibana rule name | `[VElastic] Possible Lateral movement` |
| Rule type | Threshold (KQL) |
| Severity (risk score) | High (73) |
| MITRE ATT&CK | T1021 Remote Services, T1078 Valid Accounts |
| Kibana export | [`rule.ndjson`](rule.ndjson) |

One account logging on over the network or by RDP to two or more hosts: the
pattern of an attacker moving from machine to machine with stolen
credentials.

## Query

As created in Kibana (threshold rule):

```kql
(
  (event.code: "4624" and (winlog.logon.type: ("3" or "10" or "9" or "Network" or "RemoteInteractive" or "NewCredentials") or EventData.LogonType: ("3" or "10" or "9")))
  or
  event.code: ("1149" or "21" or "24" or "25")
)
and not user.name: ("Administrator" or "administrator" or "SYSTEM" or "LOCAL SERVICE" or "NETWORK SERVICE" or *$)
and not source.ip: ("127.0.0.1" or "::1" or "-")
```

## Kibana settings

| Setting (Create rule → Threshold) | Value |
|---|---|
| Name | `[VElastic] Possible Lateral movement` |
| Description | [VElastic] Possible Lateral movement |
| Source | data view `velociraptor` (`velociraptor-*,logs-velociraptor*`) |
| Query language | KQL |
| Threshold | group by `user.name` >= 2, unique values of `host.name` >= 2 |
| Severity / Risk score | High / 73 |
| Max alerts per run | 100 |
| Tags | `velociraptor` |

## As written it can't fire on our data

It uses Winlogbeat's ECS fields, but
the Evtx mapping ([`velo_to_so_full/mappings/Windows.EventLogs.Evtx.yaml`](../../../velo_to_so_full/mappings/Windows.EventLogs.Evtx.yaml)) copies
`EventData` whole to `winlog.event_data.*` and writes no `user.name`,
`source.ip` or `winlog.logon.type`:

| In the rule | In our documents |
|---|---|
| `winlog.logon.type`, `EventData.LogonType` | `winlog.event_data.LogonType` (`"3"`, `"10"`, … as keyword) |
| `user.name` | `winlog.event_data.TargetUserName` (4624) |
| `source.ip` | `winlog.event_data.IpAddress` (keyword) |

So the 4624 branch never matches; the `not user.name` / `not source.ip`
exclusions exclude nothing (a missing field is never equal); and the threshold
groups by `user.name`, which Evtx documents don't have, so no group ever
reaches 2 and the rule never alerts.

## Corrected version

Network, RDP and runas-netonly logons of 4624 (untested):

```kql
winlog.channel: "Security" and event.code: "4624"
and winlog.event_data.LogonType: ("3" or "10" or "9")
and not winlog.event_data.TargetUserName: ("Administrator" or "administrator" or "SYSTEM" or "LOCAL SERVICE" or "NETWORK SERVICE" or "ANONYMOUS LOGON" or *$)
and not winlog.event_data.IpAddress: ("127.0.0.1" or "::1" or "-")
```

Threshold: group by `winlog.event_data.TargetUserName` >= 2, unique values of
`host.name` >= 2. Through the Kibana API (`POST /api/detection_engine/rules`,
header `kbn-xsrf: true`), with the index pattern instead of the data view; set
`interval`/`from` to your schedule:

```json
{
  "type": "threshold",
  "language": "kuery",
  "name": "[VElastic] Possible Lateral movement",
  "description": "[VElastic] Possible Lateral movement",
  "severity": "high",
  "risk_score": 73,
  "max_signals": 100,
  "tags": [
    "velociraptor"
  ],
  "index": [
    "logs-velociraptor.windows_eventlogs_evtx-*"
  ],
  "query": "winlog.channel: \"Security\" and event.code: \"4624\" and winlog.event_data.LogonType: (\"3\" or \"10\" or \"9\") and not winlog.event_data.TargetUserName: (\"Administrator\" or \"administrator\" or \"SYSTEM\" or \"LOCAL SERVICE\" or \"NETWORK SERVICE\" or \"ANONYMOUS LOGON\" or *$) and not winlog.event_data.IpAddress: (\"127.0.0.1\" or \"::1\" or \"-\")",
  "threshold": {
    "field": [
      "winlog.event_data.TargetUserName"
    ],
    "value": 2,
    "cardinality": [
      {
        "field": "host.name",
        "value": 2
      }
    ]
  },
  "interval": "1h",
  "from": "now-2h",
  "enabled": true
}
```

## Data it needs

`Windows.EventLogs.Evtx` hunts of the **Security** log
(4624) on the hosts, exported with the Evtx mapping. `@timestamp` is the
event's own time (`TimeCreated`), so the look-back must reach back to the
oldest logon you want counted: a hunt collects events from days before the
export.

## Notes

- The RDP events (`1149`, `21`, `24`, `25`) are left out of the corrected
  version: they keep the user elsewhere (`UserData`, e.g.
  `winlog.user_data.EventXML.User` for 21/24/25, `…Param1` for 1149; check in
  Discover), so one threshold can't group them with 4624. They fit a second
  rule of the same shape. Event IDs 21, 24 and 25 also exist in other logs:
  restrict them with `winlog.channel:
  "Microsoft-Windows-TerminalServices-LocalSessionManager/Operational"` (1149:
  `…-RemoteConnectionManager/Operational`).
- Excluding `Administrator` also hides the account attackers most want; keep
  it only if admins log on to many hosts routinely.
- Service and monitoring accounts that log on to every host (backup, SCCM,
  vulnerability scanners) will pass the threshold: add them to the exclusion.
- A second way to fix it: map the ECS fields in the Evtx mapping
  (`EventData.TargetUserName` → `user.name`, `EventData.IpAddress` →
  `source.ip`, `EventData.LogonType` → `winlog.logon.type`), so rules written
  for Winlogbeat data match. Map `IpAddress` as `keyword`, not `ip`: its `-`
  would get the whole event rejected. Only new exports would have the fields.

Back to the [rule index](../../README.md).
