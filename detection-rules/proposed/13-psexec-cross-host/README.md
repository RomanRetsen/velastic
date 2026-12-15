# 13. PsExec Lateral Movement

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] PsExec Lateral Movement` |
| Rule type | EQL sequence |
| MITRE ATT&CK | T1570 Lateral Tool Transfer, T1569.002 Service Execution |
| Hunts | `Windows.Registry.Sysinternals.Eulacheck` (new), Evtx Security (4624). |
| Kibana export | none yet (added when the rule is confirmed) |

Velociraptor sees both ends. On the **source**, the first PsExec run by a
user writes `HKCU\Software\Sysinternals\PsExec\EulaAccepted`, and the key's
last-write time is when it happened. On the **target**, the network logon
records the source's name in `WorkstationName`. Joining the two links
attacker to victim across hosts, which single-host rules can't do.

## Query

```eql
sequence with maxspan=15m
  [any where event.dataset == "velociraptor.windows_registry_sysinternals_eulacheck" and
     process.name : ("psexec*", "psloggedon*", "psfile*", "pskill*", "procdump*")]  by host.name
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Security" and event.code == "4624" and
     winlog.event_data.LogonType == "3"]                                           by winlog.event_data.WorkstationName
```

## Fields to confirm

```yaml
artifact: Windows.Registry.Sysinternals.Eulacheck
fields:
  ProgramName:  {target: process.name, type: keyword, lowercase: true}
  TimeAccepted: {target: "@timestamp", type: date}       # the key's LastWriteTime
  User:         {target: user.name,    type: keyword}
```

## Notes

- `host.name` (as the exporter writes it, e.g. `WIN-TESTHOST01`) has to equal
  `WorkstationName` exactly. Both are usually the upper-case NetBIOS name;
  check.
- `WorkstationName` is filled for NTLM logons and often empty for Kerberos.
  PsExec to an IP address uses NTLM, to a host name usually Kerberos.
- Only the **first** use per user and program is visible: the EULA is
  accepted once. `psexec -accepteula` writes the key too. That first use is
  usually the interesting one.
- Pair it with [rule 8](../../proposed/08-remote-logon-then-suspicious-service/) on the target (7045 `PSEXESVC`) for the full story.

Back to the [rule index](../../README.md).
