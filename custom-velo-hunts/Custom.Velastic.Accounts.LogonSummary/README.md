# Custom.Velastic.Accounts.LogonSummary

Counts how often each account logged on to a Windows computer, from event 4624
in its Security log. It returns totals, not events: one row per account, logon
type, source address and day, so a week usually fits in a few dozen rows. The
[Accounts window](../../velo_to_so_full/USAGE.md#accounts) of the VElastic GUI
launches it and shows the result. Written for this project.

| Parameter | Default | Meaning |
|---|---|---|
| `SecurityEvtx` | `%SystemRoot%\System32\winevt\Logs\Security.evtx` | The log to read |
| `DaysBack` | `7` | Count the logons of this many days, up to now |

| Column | Meaning |
|---|---|
| `Kind` | `logon`: a total. `other logon`: logons that were left out. `log`: all other events |
| `Sid`, `User`, `Domain` | The account |
| `LogonType` | 2 keyboard, 3 network, 9 other credentials, 10 remote desktop, ... |
| `Ip` | Source address, for types 2, 7 and 9 to 13 |
| `Outbound` | Type 9: the account whose credentials were used |
| `Day` | Days since 1970-01-01 (UTC) |
| `Count`, `First`, `Last` | How many, and when |
| `Since` | Start of the period. If no row's `First` is older, the log doesn't go back that far |

What it leaves out:

- computers, SYSTEM, service, IIS and window manager accounts, by SID, so the
  Windows language doesn't matter;
- names ending in `$`, which includes group managed service accounts;
- the second event of an administrator's logon: Windows logs an elevated and a
  non-elevated one, and only the elevated one is counted.

It reads the whole log, at about 2 MB per second. A log of more than 1 GB, as on
some domain controllers, may not finish in Velociraptor's 10 minutes.

**Mapping:** none. The totals say who worked where and when, and are not
exported to Elasticsearch.
