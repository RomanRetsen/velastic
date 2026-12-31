# 9. New Admin Account Used

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] New Admin Account Used` |
| Rule type | EQL sequence |
| Severity (risk score) | High (73) |
| MITRE ATT&CK | T1136.001 Local Account, T1098 Account Manipulation |
| Hunts | Evtx, Security (4720, 4732, 4624). |
| Kibana export | [`rule.ndjson`](rule.ndjson), written by hand, not yet run on real data |
| Schedule | every `1h`, look-back `7d` |

New local account, added to Administrators, then used.

## Query

```eql
sequence by host.name with maxspan=24h
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Security" and event.code == "4720"]          by winlog.event_data.TargetSid
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Security" and event.code == "4732" and
     winlog.event_data.TargetSid == "S-1-5-32-544"]                  by winlog.event_data.MemberSid
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Security" and event.code == "4624" and
     winlog.event_data.LogonType in ("2", "3", "10")]                by winlog.event_data.TargetUserSid
```

## Notes

- The join is on the SID: each event names the field differently, but the
  value is the same, case doesn't matter, and it survives a rename.
  `S-1-5-32-544` is Administrators in every Windows language.
- **Domain variant:** drop `by host.name`. The SID then links creation on the
  DC to a logon on any host. Add 4728 and 4756 to step 2, with
  `TargetSid : "S-1-5-21-*-512"` (Domain Admins).

Back to the [rule index](../../README.md).
