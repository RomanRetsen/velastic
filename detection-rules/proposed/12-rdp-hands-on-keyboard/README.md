# 12. Hands-on-Keyboard RDP

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] Hands-on-Keyboard RDP` |
| Rule type | EQL sequence |
| MITRE ATT&CK | T1021.001 Remote Desktop Protocol |
| Hunts | `Windows.EventLogs.RDPAuth` (new), `Windows.Forensics.Prefetch`. |
| Kibana export | none yet (added when the rule is confirmed) |

Someone RDPs in, runs a new tool from a user folder, and disconnects: one
interactive intrusion session, from start to end.

## Query

```eql
sequence by host.name with maxspan=4h
  [any where event.dataset == "velociraptor.windows_eventlogs_rdpauth" and
     event.code in ("4624", "1149", "21", "25") and
     not source.ip in ("-", "", "LOCAL", "127.0.0.1", "::1")]
  [any where event.dataset == "velociraptor.windows_forensics_prefetch" and
     prefetch.binary : ("*\\users\\*", "*\\programdata\\*", "*\\windows\\temp\\*", "*\\perflogs\\*")]
  [any where event.dataset == "velociraptor.windows_eventlogs_rdpauth" and
     event.code in ("4779", "24", "23", "4634")]
```

## Fields to confirm

(RDPAuth columns as I remember them):

```yaml
artifact: Windows.EventLogs.RDPAuth
fields:
  EventTime:   {target: "@timestamp",       type: date}
  EventID:     {target: event.code,         type: keyword}
  Channel:     {target: winlog.channel,     type: keyword}
  UserName:    {target: user.name,          type: keyword, lowercase: true}
  DomainName:  {target: user.domain,        type: keyword}
  SourceIP:    {target: source.ip,          type: keyword}   # keyword, not ip: values like "LOCAL"
  LogonType:   {target: winlog.logon.type,  type: keyword}
  Description: {target: event.action,       type: keyword}
```

## Notes

- Prefetch has no user name, so the join is by host only. On a terminal
  server with many users this gets noisy: restrict it to hosts that normally
  see no RDP, or add `and user.name != "<admin account>"` to step 1.
- Even better, add [rule 10](../../proposed/10-user-folder-run-then-log-cleared/)'s log-clear step before the disconnect.

Back to the [rule index](../../README.md).
