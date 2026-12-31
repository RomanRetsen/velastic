# 20. PowerShell Download Cradle

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] PowerShell Download Cradle` |
| Rule type | EQL sequence |
| Severity (risk score) | High (73) |
| MITRE ATT&CK | T1059.001 PowerShell, T1105 Ingress Tool Transfer |
| Hunts | Evtx with `Microsoft-Windows-PowerShell%4Operational.evtx` (4104 script block logging), `Windows.Forensics.Usn`, `Windows.Forensics.Prefetch`. |
| Kibana export | [`rule.ndjson`](rule.ndjson), written by hand, not yet run on real data |
| Schedule | every `1h`, look-back `7d` |

PowerShell download cradle → executable dropped → executed.

## Query

```eql
sequence by host.name with maxspan=10m
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Microsoft-Windows-PowerShell/Operational" and event.code == "4104" and
     winlog.event_data.ScriptBlockText : ("*downloadstring*", "*downloadfile*", "*downloaddata*",
        "*invoke-webrequest*", "*iwr *", "*net.webclient*", "*start-bitstransfer*",
        "*invoke-restmethod*", "*frombase64string*")]
  [any where event.dataset == "velociraptor.windows_forensics_usn" and
     usn.reason in ("FILE_CREATE", "RENAME_NEW_NAME") and
     file.name : ("*.exe", "*.dll", "*.scr") and
     file.path : ("*\\users\\*", "*\\programdata\\*", "*\\windows\\temp\\*")]
  [any where event.dataset == "velociraptor.windows_forensics_prefetch" and
     prefetch.binary : ("*\\users\\*", "*\\programdata\\*", "*\\windows\\temp\\*")]
```

## Notes

- Script block logging has to be on (GPO "Turn on PowerShell Script Block
  Logging"). Without it, PowerShell still logs 4104 for script blocks it
  thinks are suspicious, which often includes these cradles.
- **Size risk:** `EventData` subfields are mapped as `keyword` without
  `ignore_above`, and a script block can be up to ~32 KB. A value over
  32,766 bytes is rejected by Lucene, which would make the Evtx export fail
  verification. Before collecting 4104, map `EventData.ScriptBlockText`
  separately as `text` (or give the dynamic template an `ignore_above`) and
  check that `:` wildcards still match.
- Steps 2 and 3 can't join on the file name because step 1 has none. Add the
  name join (as in [rule 1](../../confirmed/01-anti-forensic-cleanup/)) in a separate two-step rule if this is noisy.

Back to the [rule index](../../README.md).
