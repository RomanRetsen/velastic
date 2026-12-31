# 10. Log Cleared After Execution

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] Log Cleared After Execution` |
| Rule type | EQL sequence |
| Severity (risk score) | High (73) |
| MITRE ATT&CK | T1070.001 Clear Windows Event Logs |
| Hunts | `Windows.Forensics.Prefetch`, Evtx (Security 1102, System 104). |
| Kibana export | [`rule.ndjson`](rule.ndjson), written by hand, not yet run on real data |
| Schedule | every `1h`, look-back `7d` |

Clearing a log destroys the events before it, but the "log cleared" event is
written into the new log, and Prefetch is untouched. The run and the wipe
survive in different sources.

## Query

```eql
sequence by host.name with maxspan=1h
  [any where event.dataset == "velociraptor.windows_forensics_prefetch" and
     prefetch.binary : ("*\\users\\*", "*\\programdata\\*", "*\\windows\\temp\\*",
                        "*\\perflogs\\*", "*\\$recycle.bin\\*")]
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     ((winlog.channel == "Security" and event.code == "1102") or
      (winlog.channel == "System"   and event.code == "104"))]
```

## Notes

Check `prefetch.binary` in Discover first. It is the program's
path in `\VOLUME{…}\…` form, upper case, and can be empty.

Back to the [rule index](../../README.md).
