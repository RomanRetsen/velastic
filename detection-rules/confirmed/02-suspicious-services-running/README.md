# 2. Suspicious Services Running

| | |
|---|---|
| Status | ✅ Confirmed: created and run in Kibana |
| Kibana rule name | `[VElastic] Suspicious Services Running` |
| Rule type | Custom query (KQL) |
| Severity (risk score) | Medium (47) |
| MITRE ATT&CK | T1543.003 Windows Service, T1569.002 Service Execution |
| Kibana export | [`rule.ndjson`](rule.ndjson) |

A service whose registered command line (`PathName`) points at a shell, a
LOLBin, a script, a user-writable folder, or a known remote-execution tool
(PsExec-style `RemComSvc`, `PAExec`, `winexesvc`). Attackers install such
services for persistence and lateral movement.

## Query

```kql
event.dataset: velociraptor.windows_system_services and process.command_line : (
  *qemu* or
  *COMSPEC* or
  *127.0.0.1* or
  *Admin$* or
  *powershell* or
  *rundll32* or
  *cmd.exe* or
  *echo* or
  *RemComSvc* or
  *.bat* or
  *.cmd* or
  *certutil* or
  *vssadmin* or
  *certmgr* or
  *bitsadmin* or
  *\\Users\\* or
  *\\Windows\\Tasks\\* or
  *\\PerfLogs\\* or
  *\\Windows\\Debug\\* or
  *regsvr32* or
  *msbuild* or
  *winexesvc.exe* or
  *DumpSvc.exe* or
  *pwsh.exe* or
  *PAExec*
)
```

## Kibana settings

| Setting (Create rule → Custom query) | Value |
|---|---|
| Name | `[VElastic] Suspicious Services Running` |
| Source | data view `velociraptor` (`velociraptor-*,logs-velociraptor*`); better: index pattern `logs-velociraptor.windows_system_services-*` |
| Query language | KQL |
| Severity / Risk score | Medium / 47 |
| Max alerts per run | 100 |
| Tags | `velociraptor`, `velastic` |

## Kibana API

The same rule through the Kibana API (`POST /api/detection_engine/rules`,
header `kbn-xsrf: true`), with the index pattern instead of the data view.
Set `interval`/`from` to your schedule; the look-back must cover the time
between two exports, because `@timestamp` is the export time:

```json
{
  "type": "query",
  "language": "kuery",
  "name": "[VElastic] Suspicious Services Running",
  "description": "A service's command line points at a shell, LOLBin, script, user-writable folder or remote-execution tool.",
  "severity": "medium",
  "risk_score": 47,
  "max_signals": 100,
  "tags": ["velociraptor", "velastic"],
  "index": ["logs-velociraptor.windows_system_services-*"],
  "query": "event.dataset: velociraptor.windows_system_services and process.command_line : (*qemu* or *COMSPEC* or *127.0.0.1* or *Admin$* or *powershell* or *rundll32* or *cmd.exe* or *echo* or *RemComSvc* or *.bat* or *.cmd* or *certutil* or *vssadmin* or *certmgr* or *bitsadmin* or *\\\\Users\\\\* or *\\\\Windows\\\\Tasks\\\\* or *\\\\PerfLogs\\\\* or *\\\\Windows\\\\Debug\\\\* or *regsvr32* or *msbuild* or *winexesvc.exe* or *DumpSvc.exe* or *pwsh.exe* or *PAExec*)",
  "interval": "1h",
  "from": "now-2h",
  "enabled": true
}
```

## Data it needs

A `Windows.System.Services` hunt exported with
[`velo_to_so_full/mappings/elasticsearch/Windows.System.Services.yaml`](../../../velo_to_so_full/mappings/elasticsearch/Windows.System.Services.yaml): `PathName` goes to
`process.command_line` (as registered: binary plus arguments, possibly
unquoted), `keyword`, not lowercased. `@timestamp` is the export time, so the
rule alerts on what was installed when the hunt ran, and every new export of a
hunt alerts again on the same services.

## Notes

- Case: `process.command_line` keeps Velociraptor's case, and the patterns mix
  cases (`*COMSPEC*`, `*powershell*`). Unverified whether this KQL wildcard
  matches case-insensitively on a `keyword` field here; check with a known
  service (e.g. `*PowerShell*` vs `*powershell*` in Discover). If it is
  case-sensitive, set `lowercase: true` on `PathName` in the mapping and write
  all patterns in lower case.
- In KQL a backslash is escaped as `\\`, so `*\\Users\\*` matches `\Users\`.
- The data view also covers leftover `velociraptor-*` indices of the removed
  light tool (see [rule 1](../../confirmed/01-anti-forensic-cleanup/)); the index pattern avoids them.
- False positives: `*\\Users\\*` matches per-user installed software (updaters
  under `AppData`), `*echo*` and `*.cmd*` any path containing those letters,
  `*qemu*` the QEMU guest agent on virtual machines. Add exclusions
  (`and not process.command_line : (...)`, or rule exceptions) for what is
  normal in your estate.

Back to the [rule index](../../README.md).
