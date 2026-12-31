# 11. Archive Then Large Upload

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] Archive Then Large Upload` |
| Rule type | EQL sequence |
| Severity (risk score) | Medium (47) |
| MITRE ATT&CK | T1560.001 Archive via Utility, T1567 Exfiltration Over Web Service |
| Hunts | `Windows.Forensics.Usn`, `Windows.Forensics.SRUM` (Network Usage). |
| Kibana export | [`rule.ndjson`](rule.ndjson), written by hand, not yet run on real data |
| Schedule | every `1h`, look-back `31d` |

Archive created, then a large upload.

## Query

```eql
sequence by host.name with maxspan=2h
  [any where event.dataset == "velociraptor.windows_forensics_usn" and
     usn.reason in ("FILE_CREATE", "RENAME_NEW_NAME") and
     file.name : ("*.zip", "*.7z", "*.rar", "*.tar", "*.gz")]
  [any where event.dataset == "velociraptor.windows_forensics_srum_network_usage" and
     srum.bytes_sent >= 52428800 and
     not process.executable : ("*\\svchost.exe", "*\\msmpeng.exe")]
```

## Notes

- Browsers are deliberately not excluded: an upload to a file-sharing site is
  the case to catch.
- SRUM's `TimeStamp` is when the hourly record was written, after the upload,
  hence `maxspan=2h`. SRUM writes to disk only about once an hour, so hunt it
  an hour or more after the activity.

Back to the [rule index](../../README.md).
