# 22. NemesIIS Exploit Execution

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] NemesIIS Exploit Execution` |
| Rule type | EQL sequence |
| Severity (risk score) | Critical (99) |
| MITRE ATT&CK | T1190 Exploit Public-Facing Application, T1059.003 Windows Command Shell |
| Hunts | Evtx Security (4688). |
| Kibana export | [`rule.ndjson`](rule.ndjson), written by hand, not yet run on real data |
| Schedule | every `1h`, look-back `7d` |

The exploit's own footprint: the same worker process first starts the VB.NET
compiler, then the command it injected. Evtx only.

## Query

```eql
sequence by host.name, winlog.event_data.ProcessId with maxspan=2m
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Security" and event.code == "4688" and
     winlog.event_data.ParentProcessName : "*\\w3wp.exe" and
     winlog.event_data.NewProcessName : "*\\vbc.exe"]
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Security" and event.code == "4688" and
     winlog.event_data.ParentProcessName : "*\\w3wp.exe" and
     winlog.event_data.NewProcessName : ("*\\cmd.exe", "*\\powershell.exe", "*\\pwsh.exe",
        "*\\certutil.exe", "*\\whoami.exe", "*\\net.exe", "*\\net1.exe", "*\\nltest.exe",
        "*\\ipconfig.exe", "*\\systeminfo.exe", "*\\tasklist.exe", "*\\quser.exe",
        "*\\nslookup.exe", "*\\curl.exe", "*\\bitsadmin.exe", "*\\rundll32.exe")]
```

## Notes

- A legitimate VB.NET site also makes `w3wp.exe` start `vbc.exe` on its
  first request after a deploy or recycle. A shell right after it is what
  isn't normal, so expect few false positives.
- The shell started through `System.Diagnostics.Process.Start` or the
  header command channel has `w3wp.exe` as its direct parent. When the
  injected code goes through `WScript.Shell`, the parent can still be
  `w3wp.exe`. Check this against a lab run.
- A shell under `w3wp.exe` with **no** `vbc.exe` before it is worth a look
  too (other webshells): it's rule 22's step 2 on its own, as a single-event
  query.

Back to the [rule index](../../README.md).
