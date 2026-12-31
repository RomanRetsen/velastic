# 16. LSASS Dump

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] LSASS Dump` |
| Rule type | EQL sequence |
| Severity (risk score) | High (73) |
| MITRE ATT&CK | T1003.001 LSASS Memory |
| Hunts | Evtx with Sysmon (event 10), `Windows.Forensics.Usn`. |
| Kibana export | [`rule.ndjson`](rule.ndjson), written by hand, not yet run on real data |
| Schedule | every `1h`, look-back `7d` |

LSASS memory read, then a dump file written (credential theft).

## Query

```eql
sequence by host.name with maxspan=15m
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Microsoft-Windows-Sysmon/Operational" and event.code == "10" and
     winlog.event_data.TargetImage : "*\\lsass.exe" and
     winlog.event_data.GrantedAccess in ("0x1010", "0x1410", "0x1438", "0x143a", "0x1fffff") and
     not winlog.event_data.SourceImage : ("*\\msmpeng.exe", "*\\wmiprvse.exe", "*\\svchost.exe")]
  [any where event.dataset == "velociraptor.windows_forensics_usn" and
     usn.reason in ("FILE_CREATE", "RENAME_NEW_NAME") and
     file.name : ("*.dmp", "lsass*", "*.zip", "*.bin")]
```

## Notes

- Catches procdump, `comsvcs.dll,MiniDump`, Task Manager "Create dump file"
  and most custom dumpers. It misses tools that dump to memory only, or send
  the dump straight over the network.
- Add a third step `[usn FILE_DELETE *.dmp]` (cleanup) for higher
  confidence. Without per-step keys it can be any `.dmp`, which is fine at
  this scope.
- Sysmon only logs event 10 for the processes its config tells it to. Check
  that yours includes `lsass.exe`.

Back to the [rule index](../../README.md).
