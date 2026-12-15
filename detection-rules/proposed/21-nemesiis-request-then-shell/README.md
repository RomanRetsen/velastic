# 21. NemesIIS Successful Attack

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] NemesIIS Successful Attack` |
| Rule type | EQL sequence |
| MITRE ATT&CK | T1190 Exploit Public-Facing Application |
| Hunts | `Custom.Velastic.Applications.IISLogs` (new, see below), Evtx Security (4688). |
| Kibana export | none yet (added when the rule is confirmed) |

Rule 7 in the Part 2 deck (`Velastic_Part2.pptx`). [Rule 25](../../proposed/25-nemesiis-request-in-iis-log/) is the same request check on its own, for every attempt.

## Query

```eql
sequence by host.name with maxspan=2m
  [any where event.dataset == "velociraptor.custom_velastic_applications_iislogs" and
     (url.path : ("*/.../*", "*/(X(*", "*..") or
      url.original : ("*%u201c*", "*%u201d*", "*%u2028*", "*%u2029*",
                      "*%e2%80%9c*", "*%e2%80%9d*", "*%e2%80%a8*", "*%e2%80%a9*",
                      "*\u{201C}*", "*\u{201D}*", "*\u{2028}*", "*\u{2029}*")) and
     length(url.original) > 259]
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Security" and event.code == "4688" and
     winlog.event_data.ParentProcessName : "*\\w3wp.exe" and
     winlog.event_data.NewProcessName : ("*\\vbc.exe", "*\\cmd.exe", "*\\powershell.exe",
        "*\\pwsh.exe", "*\\certutil.exe", "*\\whoami.exe", "*\\net.exe", "*\\net1.exe",
        "*\\nltest.exe", "*\\ipconfig.exe", "*\\systeminfo.exe", "*\\tasklist.exe")]
```

## Artifact and mapping

The IIS log hunt is
[custom-velo-hunts/Custom.Velastic.Applications.IISLogs](../../../custom-velo-hunts/Custom.Velastic.Applications.IISLogs/)
(Grok over the default W3C field set: `date time s-ip cs-method cs-uri-stem
cs-uri-query s-port cs-username c-ip cs(User-Agent) cs(Referer) sc-status
sc-substatus sc-win32-status time-taken`; lines with another `#Fields` layout
are dropped). Upload it to the Velociraptor server before hunting. Its mapping
is
[velo_to_so_full/mappings/Custom.Velastic.Applications.IISLogs.yaml](../../../velo_to_so_full/mappings/Custom.Velastic.Applications.IISLogs.yaml),
so the rows land in
`logs-velociraptor.custom_velastic_applications_iislogs-default`. The fields
the rule uses:

| Artifact column | Field | Type |
|---|---|---|
| `StartTime` | `@timestamp` | date |
| `UriStem` | `url.path` | keyword |
| `Uri` (stem `?` query) | `url.original` | keyword |
| `UriQuery` | `url.query` | keyword |

Every other column is mapped too (`http.*`, `source.ip`, `server.*`,
`user.name`, `user_agent.original`, `iis.*`, `log.file.path`,
`event.original`). URLs keep their case and are indexed whole, with no
`ignore_above`, so the length check sees the full URL.

## Notes

- **Use the request's start time, not the logged time.** IIS writes the
  line when the request **ends**, and the injected code runs during the
  request. The logged time therefore comes after the 4688, and the sequence
  would never match. That's why the artifact subtracts `time-taken`. IIS
  times are UTC with one-second precision, so the start comes out at or
  before the real start, which is the safe side.
- **Don't filter on `sc-status`.** A 500 can still be a working exploit.
- How IIS logs the Unicode characters (still `%u…`/`%e2%80%…`-encoded, or
  decoded) and whether `..?` survives as a stem ending in `..` are guesses.
  Fire the public PoC at a lab server and adjust the step-1 patterns to what
  the log really shows. Step 1 alone, without the sequence, is also a useful
  query for scanning attempts that failed.
- The URL length check runs on `url.original`, so the `?` the artifact puts
  between stem and query counts towards it (one character, harmless).
- If another IIS artifact is used instead, its dataset and column names
  replace the ones above (the dataset is always `velociraptor.` plus the
  artifact name in lower case, with dots as underscores).
- `source.ip` and `server.ip` are typed `ip`. IIS always writes an address
  there; a row with anything else would be rejected and the export would fail
  verification. Switch them to `keyword` in the mapping if that ever happens.

Back to the [rule index](../../README.md).
