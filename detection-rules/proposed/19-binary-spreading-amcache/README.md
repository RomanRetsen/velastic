# 19. Tool Spreading Across Hosts

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] Tool Spreading Across Hosts` |
| Rule type | EQL sequence |
| MITRE ATT&CK | T1570 Lateral Tool Transfer |
| Hunts | `Windows.Detection.Amcache` (new; check the artifact name in your Velociraptor version). |
| Kibana export | none yet (added when the rule is confirmed) |

Amcache records each executable's SHA1 per host, along with when it first
appeared. The same hash on several hosts in a short window means a tool or
worm is moving through the network.

## Query

```eql
sequence by file.hash.sha1 with maxspan=1h
  [any where event.dataset == "velociraptor.windows_detection_amcache" and
     not file.path : ("c:\\windows\\*", "c:\\program files*")]
  [any where event.dataset == "velociraptor.windows_detection_amcache" and
     not file.path : ("c:\\windows\\*", "c:\\program files*")]
  [any where event.dataset == "velociraptor.windows_detection_amcache" and
     not file.path : ("c:\\windows\\*", "c:\\program files*")]
```

## Fields to confirm

```yaml
artifact: Windows.Detection.Amcache
fields:
  SHA1:                 {target: file.hash.sha1, type: keyword, lowercase: true}
  FullPath:             {target: file.path,      type: keyword, lowercase: true}
  Name:                 {target: file.name,      type: keyword, lowercase: true}
  LastModifiedKey:      {target: "@timestamp",   type: date}
  Publisher:            {target: file.code_signature.subject_name, type: keyword}
```

## Notes

- **EQL can't say "different hosts".** Three copies on one host under
  different paths also match. The exact version is ES|QL:
  `STATS hosts = COUNT_DISTINCT(host.name), first = MIN(@timestamp) BY file.hash.sha1 | WHERE hosts >= 3`.
  The sequence still adds the time window, and with it the order the hosts
  were hit in.
- Exclude your software deployment tool's staging folder (SCCM `ccmcache`,
  etc.), or every rollout will alert.

Back to the [rule index](../../README.md).
