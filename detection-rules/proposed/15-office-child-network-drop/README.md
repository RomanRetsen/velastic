# 15. Office Document Dropper

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] Office Document Dropper` |
| Rule type | EQL sequence |
| MITRE ATT&CK | T1566.001 Spearphishing Attachment, T1204.002 Malicious File |
| Hunts | `Windows.EventLogs.Evtx` with `EvtxGlob` pointing at `Microsoft-Windows-Sysmon%4Operational.evtx` (needs Sysmon on the hosts). The existing Evtx mapping already copies `EventData`. |
| Kibana export | none yet (added when the rule is confirmed) |

True process lineage: every step is joined on the same `ProcessGuid`, so all
three events belong to one process. This is the cleanest kind of sequence.

## Query

```eql
sequence by host.name with maxspan=5m
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Microsoft-Windows-Sysmon/Operational" and event.code == "1" and
     winlog.event_data.ParentImage : ("*\\winword.exe", "*\\excel.exe", "*\\powerpnt.exe",
                                      "*\\outlook.exe", "*\\onenote.exe", "*\\mshta.exe") and
     winlog.event_data.Image : ("*\\powershell.exe", "*\\cmd.exe", "*\\wscript.exe",
                                "*\\cscript.exe", "*\\rundll32.exe", "*\\regsvr32.exe",
                                "*\\mshta.exe", "*\\certutil.exe", "*\\bitsadmin.exe")]
                                                                     by winlog.event_data.ProcessGuid
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Microsoft-Windows-Sysmon/Operational" and event.code == "3" and
     not winlog.event_data.DestinationIp : ("10.*", "192.168.*", "127.*", "172.1?.*", "172.2?.*", "172.3?.*")]
                                                                     by winlog.event_data.ProcessGuid
  [any where event.dataset == "velociraptor.windows_eventlogs_evtx" and
     winlog.channel == "Microsoft-Windows-Sysmon/Operational" and event.code == "11" and
     winlog.event_data.TargetFilename : ("*.exe", "*.dll", "*.scr", "*.ps1", "*.hta", "*.js")]
                                                                     by winlog.event_data.ProcessGuid
```

## Fields to confirm

the field names are standard Sysmon. Check that the
channel name and the `{GUID}` value of `ProcessGuid` come through as written.
The `172.1?` patterns are a rough stand-in for 172.16/12. Expect to tidy them.

Back to the [rule index](../../README.md).
