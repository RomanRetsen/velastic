# Detection rules

Elastic Security detection rules over the Velociraptor hunt results that
[`velo_to_so_full`](../velo_to_so_full/) exports to Elasticsearch
(`logs-velociraptor.<artifact>-default` data streams).

## Layout

```
detection-rules/
├── confirmed/            rules created and run in Kibana
│   └── NN-short-name/
│       ├── README.md     what it detects, query, settings, data it needs, test, limits
│       └── rule.ndjson   the rule as saved by velastic_cli.py --rules-export
└── proposed/             rules written but not yet run on real data
    └── NN-short-name/
        ├── README.md
        └── rule.ndjson   only once the fields it uses are known to exist
```

Rule numbers are permanent: a rule keeps its number when it moves from
`proposed/` to `confirmed/`, and numbers are never reused.

To send rules to Kibana, one or all: `velastic_cli.py --rules-import` or the
GUI's Detection rules window
([how](../velo_to_so_full/USAGE.md#detection-rules-send-them-to-kibana)). By
hand: Kibana → Security → Rules → **Import rules**, then pick a `rule.ndjson`.
Rules arrive switched off. Change the index patterns, schedule and look-back to
fit your environment.

## Confirmed rules

| # | Rule | Type | Severity | Data |
|---|---|---|---|---|
| 1 | [Anti-Forensic Cleanup](confirmed/01-anti-forensic-cleanup/) | EQL sequence | High | Usn, Prefetch |
| 2 | [Suspicious Services Running](confirmed/02-suspicious-services-running/) | KQL | Medium | Services |
| 3 | [URL visited by direct IP address](confirmed/03-url-visited-by-direct-ip-address/) | Lucene | Critical | Firefox history |
| 4 | [Tmux use](confirmed/04-tmux-use/) | KQL | Low | Linux Pslist |
| 5 | [Possible Exfil](confirmed/05-possible-exfil/) | ES\|QL | High | SRUM |
| 6 | [Possible Lateral movement](confirmed/06-possible-lateral-movement/) | Threshold | High | Evtx |

## Proposed rules

**On existing mappings:** they use only artifacts that already have a mapping
in [`velo_to_so_full/mappings/elasticsearch/`](../velo_to_so_full/mappings/elasticsearch/). What the
values look like (SID strings, `LogonType` as `"3"`, and so on) still needs
checking in Discover.

| # | Rule | Type | Data |
|---|---|---|---|
| 7 | [Brute Force Then Logon](proposed/07-password-guessing-then-logon/) | EQL sequence | Evtx |
| 8 | [Remote Service Execution](proposed/08-remote-logon-then-suspicious-service/) | EQL sequence | Evtx |
| 9 | [New Admin Account Used](proposed/09-new-admin-account-then-used/) | EQL sequence | Evtx |
| 10 | [Log Cleared After Execution](proposed/10-user-folder-run-then-log-cleared/) | EQL sequence | Prefetch, Evtx |
| 11 | [Archive Then Large Upload](proposed/11-archive-then-large-upload/) | EQL sequence | Usn, SRUM |

**On hunts not mapped yet:** they need new hunts and mappings. Their artifact
column names and target fields are **guesses**, listed under "Fields to
confirm" with a suggested mapping. Some use only Evtx, which is mapped, but
need logs that aren't collected by default (Sysmon, PowerShell, Partition).

| # | Rule | Type | Data |
|---|---|---|---|
| 12 | [Hands-on-Keyboard RDP](proposed/12-rdp-hands-on-keyboard/) | EQL sequence | RDPAuth (new), Prefetch |
| 13 | [PsExec Lateral Movement](proposed/13-psexec-cross-host/) | EQL sequence | Sysinternals Eulacheck (new), Evtx |
| 14 | [Downloaded File Executed](proposed/14-downloaded-then-executed/) | EQL sequence | EvidenceOfDownload (new), Prefetch |
| 15 | [Office Document Dropper](proposed/15-office-child-network-drop/) | EQL sequence | Evtx (Sysmon) |
| 16 | [LSASS Dump](proposed/16-lsass-read-then-dump/) | EQL sequence | Evtx (Sysmon), Usn |
| 17 | [SSH Brute Force Then Persistence](proposed/17-linux-ssh-bruteforce-persistence/) | EQL sequence | SSHLogin (new), FileFinder (new) |
| 18 | [USB Files Opened](proposed/18-usb-inserted-then-files-opened/) | EQL sequence | Evtx (Partition), Lnk (new) |
| 19 | [Tool Spreading Across Hosts](proposed/19-binary-spreading-amcache/) | EQL sequence | Amcache (new) |
| 20 | [PowerShell Download Cradle](proposed/20-powershell-cradle-drop-execute/) | EQL sequence | Evtx (PowerShell), Usn, Prefetch |

**NemesIIS (CVE-2026-142748):** exploitation of the IIS/ASP.NET pre-auth RCE
and what follows it (see [NemesIIS](#nemesiis-cve-2026-142748) below).

| # | Rule | Type | Data |
|---|---|---|---|
| 21 | [NemesIIS Successful Attack](proposed/21-nemesiis-request-then-shell/) | EQL sequence | IIS logs (custom), Evtx 4688 |
| 22 | [NemesIIS Exploit Execution](proposed/22-nemesiis-w3wp-vbc-then-shell/) | EQL sequence | Evtx 4688 |
| 23 | [Webshell Dropped](proposed/23-w3wp-shell-then-file-written/) | EQL sequence | Evtx 4688, Usn |
| 24 | [Base64 Chunk Rebuild](proposed/24-base64-chunk-rebuild/) | EQL sequence | Evtx 4688 |
| 25 | [Possible NemesIIS Attack](proposed/25-nemesiis-request-in-iis-log/) | ES\|QL | IIS logs (custom) |

## Conventions for every rule

- **Dataset names.** `event.dataset` is `velociraptor.` followed by the
  artifact name in lower case, with every character other than `a-z`, `0-9`
  and `_` replaced by `_` (`normalized_artifact_name()` in
  [`es_index.py`](../velo_to_so_full/es_index.py)).
  `Windows.EventLogs.RDPAuth` becomes `velociraptor.windows_eventlogs_rdpauth`,
  and its data stream is `logs-velociraptor.windows_eventlogs_rdpauth-default`.
- **Use index patterns, not a data view.** List each data stream a rule reads,
  e.g. `logs-velociraptor.windows_eventlogs_evtx-*`. A broad data view can
  pick up unrelated indices whose field types differ, and validation fails.
- **`@timestamp` has to be the event's own time for a sequence.** A sequence
  puts its steps in `@timestamp` order. Data whose `@timestamp` is the export
  time (Pslist, Services, Firefox, Timestomp today) can't be a sequence step.
  A new mapping must send the artifact's event time to `"@timestamp"`.
- **Don't set a timestamp override** (`event.ingested`) on sequences. Set a
  look-back that covers how far back the hunts reach instead: `from: now-7d`
  for most rules, `now-31d` for anything with SRUM.
  [Rule 1](confirmed/01-anti-forensic-cleanup/#as-a-scheduled-rule) explains
  why.
- **Case.** In EQL, `==`, `in` and join keys are case-sensitive and `:`
  (wildcard) is not. Map join keys with `lowercase: true` when two sources
  spell the same value differently.
- **Join keys.** If one step uses `by <field>`, every step must use `by`, with
  the same number of fields. When one source has no field that corresponds to
  the others, join on `sequence by host.name` only.
- **Same hosts, same time.** All hunts behind a rule must cover the same hosts
  and overlapping time ranges. The USN journal is only a few days deep.
- **EQL and ES|QL rules need Elastic Security.** Security Onion's own
  Detections module takes Sigma, Suricata and YARA. Check that the Security
  app is available in SO's Kibana.

### Kibana API skeleton

Any rule here can also be created with `POST /api/detection_engine/rules`
(header `kbn-xsrf: true`):

```json
{
  "type": "eql",
  "language": "eql",
  "name": "[VElastic] <short name>",
  "description": "<one line>",
  "severity": "high",
  "risk_score": 73,
  "tags": ["velociraptor", "velastic"],
  "index": ["logs-velociraptor.<dataset>-*", "..."],
  "query": "<the EQL, on one line, quotes escaped>",
  "interval": "1h",
  "from": "now-7d",
  "enabled": true
}
```

## Promoting a proposed rule

[CONTRIBUTING.md](../CONTRIBUTING.md#adding-a-detection-rule) has the
checklist for adding a rule; these are the steps for promoting one.

1. Send the rule to Kibana (`--rules-import --rule NN`) or create it there,
   switch it on, and run it against test data until it fires.
2. `git mv proposed/NN-name confirmed/NN-name`.
3. Save it with `python3 velastic_cli.py --rules-export`
   ([how](../velo_to_so_full/USAGE.md#detection-rules-copy-them-from-kibana)).
   This leaves out who made the rule and when, and settings that an older
   Kibana doesn't know.
4. Before committing `rule.ndjson`, look for host names, IP addresses and user
   names in the query. Generalise what you don't want published.
5. In its `README.md`, change the Status row to Confirmed, add a "Tested"
   section (date, what was run, what matched) and link `rule.ndjson`.
6. Move its row from "Proposed rules" to "Confirmed rules" above.

## NemesIIS (CVE-2026-142748)

Source: [Unit 42, 2026-12-10](https://unit42.paloaltonetworks.com/nemesiis-cve-2026-142748/)
(only about the first two-thirds of the page was read). Unit 42 describes a
pre-auth code injection in classic ASP.NET on IIS (.NET Framework 3.5–4.8.1),
patched on 2026-12-08. A single GET does three things. A URL over 259
characters with `/.../` segments lets the request through the path check to
`.aspx` files under `C:\Windows\WinSxS`. A cookieless token `/(X(...))/` plus
`..?` desynchronises how `aspnet_filter.dll` splits the path from the query.
Encoded Unicode quotes and line separators then inject VB.NET, which
**`w3wp.exe` compiles with `vbc.exe`**. Seen afterwards: recon, machineKey
theft, PowerShell/certutil downloads (TDGate, FinalNimAgent), and files
rebuilt from Base64 chunks with `echo|set /p=`. **Exploitation can succeed
even when IIS logs a 500.**

Common to rules 21–25:

- **Process creation comes from Security 4688.** Prefetch is off by default
  on Windows Server, so it can't be used here. Enable "Audit Process
  Creation" and "Include command line in process creation events" on the IIS
  servers, then hunt `Windows.EventLogs.Evtx` (the Security log is enough).
  4688 has `NewProcessName`, `ParentProcessName` (Windows 10 / Server 2016
  and later), `CommandLine`, and `ProcessId`, which is the **creator's** PID.
- **Join key `winlog.event_data.ProcessId`**: every child of the same
  `w3wp.exe` shares it, so the steps belong to one worker process. Check in
  Discover that Velociraptor writes it the same way in every event (hex
  `0x1a2c` or decimal).
- **Sysmon variant**: replace `winlog.channel == "Security" and event.code ==
  "4688"` with `winlog.channel == "Microsoft-Windows-Sysmon/Operational" and
  event.code == "1"`, `ParentProcessName` with `ParentImage`,
  `NewProcessName` with `Image`, and join on
  `winlog.event_data.ParentProcessGuid`, which is unique, unlike a PID.
- **Hunt fast.** The Security log on a busy IIS server rolls over within
  days. Hunt as soon as the alert or patch window opens.
- The IIS log artifact is in
  [`custom-velo-hunts/Custom.Velastic.Applications.IISLogs/`](../custom-velo-hunts/Custom.Velastic.Applications.IISLogs/).
