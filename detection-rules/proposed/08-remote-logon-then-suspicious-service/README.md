# 8. Remote Service Execution

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] Remote Service Execution` |
| Rule type | EQL sequence |
| Severity (risk score) | High (73) |
| MITRE ATT&CK | T1021.002 SMB/Windows Admin Shares, T1569.002 Service Execution |
| Hunts | Evtx, Security (4624) and System (7045), in one hunt or two. |
| Kibana export | [`rule.ndjson`](rule.ndjson), written by hand, not yet run on real data |
| Schedule | every `1h`, look-back `7d` |

A network logon, then within 2 minutes a service whose image path is a
remote-execution tool or a shell. This is the event-log version of [rule 2](../../confirmed/02-suspicious-services-running/).

## Query

```eql
sequence by host.name with maxspan=2m
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Security" and event.code == "4624" and
     winlog.event_data.LogonType == "3" and
     not winlog.event_data.IpAddress in ("-", "127.0.0.1", "::1")]
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "System" and event.code == "7045" and
     winlog.event_data.ImagePath : ("*psexesvc*", "*remcom*", "*paexec*", "*%comspec%*",
        "*cmd*/c*", "*powershell*", "*\\admin$\\*", "*\\windows\\temp\\*",
        "*\\users\\*", "*.bat*")]
```

## Notes

- 7045 has no logon ID, so the join is by host only. With "Audit Security
  System Extension" enabled, Security 4697 has one: join exactly with
  `by winlog.event_data.TargetLogonId` (4624) and
  `by winlog.event_data.SubjectLogonId` (4697).
- The `ImagePath` filter is what keeps this quiet on servers, which see
  network logons all the time.

Back to the [rule index](../../README.md).
