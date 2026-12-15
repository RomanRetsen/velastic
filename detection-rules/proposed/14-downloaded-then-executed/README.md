# 14. Downloaded File Executed

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] Downloaded File Executed` |
| Rule type | EQL sequence |
| MITRE ATT&CK | T1105 Ingress Tool Transfer, T1204.002 Malicious File |
| Hunts | `Windows.Analysis.EvidenceOfDownload` (new), `Windows.Forensics.Prefetch`. |
| Kibana export | none yet (added when the rule is confirmed) |

The Mark of the Web (`Zone.Identifier`) records where a file came from
(`HostUrl`, `ReferrerUrl`). Joined with Prefetch, it gives "this program came
from *that URL* and ran a few minutes later".

## Query

```eql
sequence by host.name with maxspan=1h
  [any where event.dataset == "velociraptor.windows_analysis_evidenceofdownload" and
     file.name : ("*.exe", "*.scr", "*.com", "*.msi") and
     not url.domain : ("*.microsoft.com", "*.windowsupdate.com", "*.google.com")]  by file.name
  [any where event.dataset == "velociraptor.windows_forensics_prefetch"]           by process.name
```

## Fields to confirm

```yaml
artifact: Windows.Analysis.EvidenceOfDownload
fields:
  DownloadedFilePath: {target: file.path,          type: keyword}
  HostUrl:            {target: url.original,       type: keyword}
  ReferrerUrl:        {target: http.request.referrer, type: keyword}
  ZoneId:             {target: file.zone_id,       type: keyword}
  # needs a file-name column and a time column (see notes)
```

## Notes

- **The join needs `file.name` (lowercased)**, and the artifact probably
  outputs only the full path. Mappings can't take a base name. Either wrap
  the artifact in a small custom one that adds `basename(path=…) AS Name`
  plus the file's creation time (`stat()`'s `Btime`), or join on
  `host.name` only.
- **`url.domain`** also needs a column. Without it, filter on
  `url.original : (...)` instead.
- **Fallback on existing hunts:** browsers write `Zone.Identifier` as an
  alternate data stream, which USN records as a change to the file itself
  (`usn.reason` containing `NAMED_DATA_EXTEND`/`STREAM_CHANGE`). A
  `[usn … by file.name] [prefetch … by process.name]` sequence then works
  today. EvidenceOfDownload supplies the URL afterwards.

Back to the [rule index](../../README.md).
