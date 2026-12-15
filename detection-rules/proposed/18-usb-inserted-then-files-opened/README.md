# 18. USB Files Opened

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] USB Files Opened` |
| Rule type | EQL sequence |
| MITRE ATT&CK | T1091 Replication Through Removable Media, T1052.001 Exfiltration over USB |
| Hunts | Evtx with `Microsoft-Windows-Partition%4Diagnostic.evtx` (event 1006), `Windows.Forensics.Lnk` (new). |
| Kibana export | none yet (added when the rule is confirmed) |

USB drive inserted, then files opened from it.

## Query

```eql
sequence by host.name with maxspan=30m
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Microsoft-Windows-Partition/Diagnostic" and event.code == "1006"]
  [any where event.dataset == "velociraptor.windows_forensics_lnk" and
     lnk.drive_type : "*removable*"] with runs=3
```

## Fields to confirm

```yaml
artifact: Windows.Forensics.Lnk
fields:
  SourceFile.OSPath:        {target: file.path,              type: keyword}
  SourceFile.Btime:         {target: "@timestamp",           type: date}   # LNK created = first open of the target
  LinkTarget:               {target: file.target_path,       type: keyword}
  LinkInfo.DriveType:       {target: lnk.drive_type,         type: keyword}
  LinkInfo.DriveSerialNumber: {target: lnk.drive_serial,     type: keyword}
  LinkInfo.VolumeLabel:     {target: lnk.volume_label,       type: keyword}
```

## Notes

- 1006 has the device's `Model`, `SerialNumber` and `Manufacturer` in
  `EventData`, which helps with "whose USB stick was it". It is logged on
  removal as well (capacity 0), which doesn't harm the order.
- The Raspberry Robin pattern (an LNK **on** the USB stick that starts
  `msiexec`/`cmd`) fits the same shape: replace step 2 with Sysmon 1 where
  `ParentImage : "*\\explorer.exe"` and `CommandLine : "*msiexec*http*"`.

Back to the [rule index](../../README.md).
