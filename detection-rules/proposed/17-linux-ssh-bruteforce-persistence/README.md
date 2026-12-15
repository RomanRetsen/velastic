# 17. SSH Brute Force Then Persistence

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] SSH Brute Force Then Persistence` |
| Rule type | EQL sequence |
| MITRE ATT&CK | T1110 Brute Force, T1098.004 SSH Authorized Keys, T1053.003 Cron, T1543.002 Systemd Service |
| Hunts | `Linux.Syslog.SSHLogin` (new), `Linux.Search.FileFinder` (new) over the persistence paths. |
| Kibana export | none yet (added when the rule is confirmed) |

Linux: SSH brute force → success → persistence written.

## Query

```eql
sequence by host.name with maxspan=1h
  [any where event.dataset == "velociraptor.linux_syslog_sshlogin" and
     ssh.event == "failed"] with runs=10
  [any where event.dataset == "velociraptor.linux_syslog_sshlogin" and
     ssh.event == "accepted"]
  [any where event.dataset == "velociraptor.linux_search_filefinder" and
     file.path : ("*/.ssh/authorized_keys*", "/etc/cron*", "/var/spool/cron/*",
                  "/etc/systemd/system/*", "*/.config/systemd/user/*",
                  "/etc/rc.local", "*/.bashrc", "/etc/ld.so.preload", "/etc/sudoers*")]
```

## Fields to confirm

```yaml
artifact: Linux.Syslog.SSHLogin
fields:
  Timestamp: {target: "@timestamp",   type: date}
  Event:     {target: ssh.event,      type: keyword, lowercase: true}  # "Accepted" / "Failed"
  User:      {target: user.name,      type: keyword}
  IP:        {target: source.ip,      type: keyword}
  Method:    {target: event.action,   type: keyword, lowercase: true}  # password / publickey
```

```yaml
artifact: Linux.Search.FileFinder
fields:
  OSPath: {target: file.path,   type: keyword}
  Ctime:  {target: "@timestamp", type: date}    # ctime, not mtime: `touch` can fake mtime, not ctime
  Mtime:  {target: file.mtime,  type: date}
  Size:   {target: file.size,   type: long}
```

## Notes

- The values are kept as the log writes them (lowercased): a mapping can't
  translate `Accepted`/`Failed` into ECS `event.outcome` `success`/`failure`,
  hence the custom field `ssh.event`.
- Steps 1 and 2 could also join on `source.ip`, but step 3 has no IP, so all
  three join on the host only.
- The SSH brute-force traffic itself is in Security Onion's Zeek/Suricata
  data. This rule's value is that it confirms what happened **on the host**
  afterwards.

Back to the [rule index](../../README.md).
