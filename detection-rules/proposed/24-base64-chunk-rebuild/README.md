# 24. Base64 Chunk Rebuild

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] Base64 Chunk Rebuild` |
| Rule type | EQL sequence |
| Severity (risk score) | Critical (99) |
| MITRE ATT&CK | T1140 Deobfuscate/Decode Files |
| Hunts | Evtx Security (4688, with command lines). |
| Kibana export | [`rule.ndjson`](rule.ndjson), written by hand, not yet run on real data |
| Schedule | every `1h`, look-back `7d` |

Unit 42 saw this when certutil downloads were blocked: many `cmd /c echo
<chunk>|set /p=>>file` runs, then a decode. The pattern is rare outside
attacks and survives in command lines.

## Query

```eql
sequence by host.name, winlog.event_data.ProcessId with maxspan=30m
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Security" and event.code == "4688" and
     winlog.event_data.ParentProcessName : "*\\w3wp.exe" and
     winlog.event_data.CommandLine : "*set /p*>*"] with runs=5
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Security" and event.code == "4688" and
     winlog.event_data.ParentProcessName : "*\\w3wp.exe" and
     winlog.event_data.CommandLine : ("*certutil*-decode*", "*frombase64string*",
        "*-encodedcommand*", "* -enc *", "*expand *", "*rundll32*", "*regsvr32*")]
```

## Notes

- Needs "Include command line in process creation events". Without it,
  `CommandLine` is empty and nothing matches.
- If the decode runs inside the chunk-writing `cmd.exe` (one long command
  line), only step 1 matches. Step 1 on its own (`with runs=5`, joined the
  same way) is then the rule.
- `CommandLine` goes under `winlog.event_data.*` as keyword. A Base64 chunk
  fits easily: cmd.exe limits command lines to 8,191 characters, far below
  the 32,766-byte keyword limit.

Back to the [rule index](../../README.md).
