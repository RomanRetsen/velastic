# 7. Brute Force Then Logon

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] Brute Force Then Logon` |
| Rule type | EQL sequence |
| Severity (risk score) | High (73) |
| MITRE ATT&CK | T1110.001 Password Guessing |
| Hunts | `Windows.EventLogs.Evtx`, Security log (4624, 4625). |
| Kibana export | [`rule.ndjson`](rule.ndjson), written by hand, not yet run on real data |
| Schedule | every `1h`, look-back `7d` |

Five failed logons to one account on one host, then a network or RDP logon to
the same account that works.

## Query

```eql
sequence by host.name, winlog.event_data.TargetUserName with maxspan=10m
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Security" and event.code == "4625"] with runs=5
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Security" and event.code == "4624" and
     winlog.event_data.LogonType in ("3", "10")]
```

## Notes

- 4625 records the user name as it was typed (`admin`), 4624 as the account
  spells it (`Admin`), and the join is case-sensitive. Fix: add
  `EventData.TargetUserName: {target: user.name, type: keyword, lowercase: true}`
  to `Windows.EventLogs.Evtx.yaml` and join on `user.name`. [Rule 6](../../confirmed/06-possible-lateral-movement/) needs
  `user.name` too.
- Password spraying (one source trying many accounts) slips through, because
  the join is per account. A variant joined on `winlog.event_data.IpAddress`
  catches spraying: `by host.name, winlog.event_data.IpAddress`.
- `with runs=` needs Elasticsearch 8.x or later (we have 9.0.8).

Back to the [rule index](../../README.md).
