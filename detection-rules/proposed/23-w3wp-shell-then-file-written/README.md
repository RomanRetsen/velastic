# 23. Webshell Dropped

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] Webshell Dropped` |
| Rule type | EQL sequence |
| Severity (risk score) | High (73) |
| MITRE ATT&CK | T1505.003 Web Shell |
| Hunts | Evtx Security (4688), `Windows.Forensics.Usn` (mapped). |
| Kibana export | [`rule.ndjson`](rule.ndjson), written by hand, not yet run on real data |
| Schedule | every `1h`, look-back `7d` |

Persistence and second stages: an `.aspx` dropped in the web root, or a tool
downloaded to a writable folder.

## Query

```eql
sequence by host.name with maxspan=15m
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Security" and event.code == "4688" and
     winlog.event_data.ParentProcessName : "*\\w3wp.exe" and
     winlog.event_data.NewProcessName : ("*\\cmd.exe", "*\\powershell.exe", "*\\pwsh.exe",
        "*\\certutil.exe")]
  [any where event.dataset == "velociraptor.windows_forensics_usn" and
     usn.reason in ("FILE_CREATE", "RENAME_NEW_NAME") and
     (file.name : ("*.aspx", "*.ashx", "*.asmx", "*.asp", "*.cshtml", "*.svc") or
      (file.name : ("*.exe", "*.dll", "*.ps1", "*.bat", "*.vbs", "*.txt", "*.b64") and
       file.path : ("*\\inetpub\\*", "*\\users\\*", "*\\programdata\\*",
                    "*\\windows\\temp\\*", "*\\perflogs\\*"))) and
     not file.path : "*\\temporary asp.net files\\*"]
```

## Notes

- **The `Temporary ASP.NET Files` exclusion is required.** ASP.NET writes
  compiled `App_Web_*.dll` files there all the time, and the exploit's
  compilation does too.
- Check the form of `file.path` in Discover (drive letter or `\\.\C:` and so
  on) and adjust the patterns.
- `.txt` and `.b64` are there for the chunked Base64 rebuild ([rule 24](../../proposed/24-base64-chunk-rebuild/)): the
  attacker writes the chunks to a text file before decoding it.
- A web-root `.aspx` created by a deployment tool would also match a shell
  started by the app. Exclude your deployment account's process if that
  happens.

Back to the [rule index](../../README.md).
