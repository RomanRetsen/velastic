# VElastic Bridger, part 2: demo script

Companion to [Velastic_Part2.pptx](Velastic_Part2.pptx). One section per slide: **SAY** is the narration, **DO** the clicks and commands to show on screen, **NOTE** things to know before recording. The same text is in each slide's speaker notes.

## Before recording

- A terminal on the Velociraptor server, in `velo_to_so_full/` (or an SSH tunnel to port 8001 from a workstation).
- The VElastic GUI open and **not** watching (only one VElastic runs at a time, so close it before the CLI demo and reopen it after).
- Kibana open in four tabs: Security > Rules, Security > Alerts, Discover, Dev Tools.
- A finished SRUM hunt and a finished Pslist hunt to export; the USN + Prefetch data of the 2026-12-05 test for the EQL slide.
- Connection options (`--config`, `--es-url`, `--es-user`) saved in `velastic.yaml` (GUI: Settings > Save), so the CLI commands on screen stay short; the password comes from `VELO_ES_PASSWORD` or the prompt.
- The API user needs `START_HUNT` (e.g. the investigator role) for the launch demos.
- Kibana shows local time (UTC-5 here); every Dev Tools time filter is in UTC with a `Z`.
- Don't show `api_client.yaml` or the Elasticsearch password on screen.

## 1. VElastic Bridger, part 2

**SAY:** Part one explained what VElastic Bridger is and how it moves Velociraptor hunt results into Security Onion's Elasticsearch. This part is hands-on: I'll show the command line briefly, every feature of the desktop app, and then build eight detection rules on the exported data, from a one-line query up to an EQL sequence that follows a file being created, run and deleted.
**DO:** Have open before recording: a terminal on the Velociraptor server in velo_to_so_full/, the VElastic GUI (not watching), Kibana > Security > Rules, Kibana > Discover, Kibana > Dev Tools.

## 2. What this video covers

**SAY:** Three parts. First the command line, quickly, because most of you will use the GUI. Then the GUI, one feature at a time. Then eight rules, each a step harder than the last: an EQL sequence and the story of why it didn't fire at first, and two rules for the NemesIIS attacks on IIS: a sequence across two hunts for a successful attack, and a single query for any attempt.
**DO:** Nothing; stay on the slide.

## 3. Part 1 · The CLI

**SAY:** The CLI and the GUI share the same core, the same options and the same files. The CLI is what you run unattended on a server.

## 4. Four things the CLI does

**SAY:** Four modes. --hunt exports one finished hunt by ID, whatever its name, and records it so watch mode won't export it again. --watch polls every ten minutes for hunts that are STOPPED, whose description starts with export_, and that have a mapping file. --launch starts a hunt and prints only its ID, so a script can capture it. Options can come from flags, the VELO_ES_USER and VELO_ES_PASSWORD variables, or velastic.yaml, in that order.
**DO:** In the terminal: python3 velastic_cli.py --help | head -30

## 5. Demo: launch, then export with the CLI

**SAY:** Here's the whole cycle in the terminal. Launch prints the hunt ID. The hunt runs until it expires, ten minutes here. Then --hunt exports it: you see progress lines with totals, then 'exported' and 'verified'. In production you'd just leave --watch running.
**DO:** Run the launch command (Pslist, expires 600). Show the ID. Either wait or use an already finished hunt: python3 velastic_cli.py --hunt <ID>. Point at the 'exported' and 'verified' lines. Then start --watch for a few seconds and Ctrl-C (exit code 130).
**NOTE:** The hunt ID and row counts on the slide are illustrative; use the ones from your run.

## 6. Part 2 · The GUI

**SAY:** Same options, same files, same lock. Everything the CLI does, plus mapping editing and a live view of what's happening.
**DO:** Switch to the VElastic window.

## 7. The main window at a glance

**SAY:** The window is mostly log. On the left, the hunts VElastic has processed, newest first: green exported, gold retrying, red given up. The toolbar has every action. At the bottom, two dots tell you whether Velociraptor and Elasticsearch answer, checked every minute, and the countdown to the next poll. And nothing runs until you press a button.
**DO:** Hover over each area in order 1-5. Point at the two status dots.

## 8. Watch mode: poll, export, wait, repeat

**SAY:** Start watch polls immediately and then every ten minutes. A poll that takes long only delays the next one: they never overlap. Poll now does one poll without waiting. Stop cancels the running job between rows, so you never end up with a half-verified export. Right-click a hunt to copy its ID, filter the log to it, export it again, or retry it after it failed. Show waiting hunts tells you why a hunt hasn't been exported yet: still running, or no mapping.
**DO:** Press Start watch. Watch the countdown in the toolbar. Press Poll now. Right-click a hunt > Show in log. Tick 'Show waiting hunts'. Press Stop.

## 9. Launch hunt: start a hunt watch mode will export

**SAY:** Launch hunt starts a hunt that watch mode will export. The list shows artifacts that have a mapping, because only those get exported. The description already starts with export_. You can set artifact parameters, the target OS, client labels and the expiry. At the bottom is the exact VQL that will run. The hunt starts unpaused and stops when it expires, which is when VElastic exports it.
**DO:** Launch hunt… > type export_srum_demo > tick Windows.Forensics.SRUM > Expires 10 minutes > show the VQL > Launch. Point at the 'launched hunt' log line.
**NOTE:** Launching needs the API user to have the START_HUNT permission (e.g. the investigator role).

## 10. Export hunt: one hunt, right now

**SAY:** Export hunt exports one finished hunt immediately, whatever its name. That's how you bring in a hunt someone started in Velociraptor's own console. It's recorded like the CLI's --hunt, so watch mode skips it later.
**DO:** Export hunt… > pick the SRUM hunt from the list > Export. Show the progress bar with 'N of TOTAL' and the ETA, then the per-source 'exported' and 'verified' lines.

## 11. Mappings: choose fields from real sample rows

**SAY:** Mappings decide what gets indexed and under which ECS name. Pick a finished hunt and fetch sample rows: every column shows up with a sample value, unticked. Tick the ones you want, name the target field, pick the type. Lowercase matters for rules, because Elasticsearch compares keywords case-sensitively. The YAML tab shows the file you'll get. If you change a field's type, it offers to roll the data stream over.
**DO:** Mappings… > select Windows.Forensics.SRUM/Network Connections > pick the SRUM hunt > Fetch sample rows. Tick one extra field, show the YAML preview, then untick it and Close without saving.

## 12. New: artifacts with several result tables

**SAY:** New in this version. Some artifacts return several tables. SRUM, the Windows resource usage database, has five. Velociraptor stores each one separately, and before this change VElastic exported nothing from them. Now you write one mapping per source, named Artifact slash Source; the file uses an @ instead of the slash. Each source lands in its own data stream, with its own fields. VElastic ships mappings for the four SRUM tables with rows.
**DO:** Mappings… > New… > scroll to show the Windows.Forensics.SRUM/... entries > Cancel. In a file manager or terminal: ls mappings/ | grep SRUM.

## 13. Settings: every option, with connection tests

**SAY:** Settings has every option on five tabs, with a connection test for each server. Save writes velastic.yaml, only the values that differ from the defaults, and never the password. Apply uses the values until you close VElastic. The CLI reads the same file.
**DO:** Settings… (Ctrl+,) > Velociraptor tab > Test Velociraptor connection > Elasticsearch tab > Test Elasticsearch connection > Watch tab > Cancel.

## 14. When something goes wrong

**SAY:** What happens when things go wrong. If a server doesn't answer, its dot turns red, and every job checks both servers first, so it fails within ten seconds instead of hanging. A wrong password stops the watch and you're asked again. If an export doesn't verify, the hunt is retried on the next poll, and after three failures it's parked as failed. Once you've fixed the cause, Retry at next poll; already indexed rows are recognised, so nothing is duplicated.
**DO (optional):** Settings > Elasticsearch > enter a wrong password > Apply > Poll now: show the error and the re-prompt. Then enter the right one.

## 15. Part 3 · From hunt to alert

**SAY:** Now the part where exported data earns its keep: detection rules in Elastic Security, running on schedule over every hunt VElastic exports.
**DO:** Switch to Kibana > Security > Rules.

## 16. Eight rules: seven steps harder, then a wide net

**SAY:** Here is the plan: eight rules. The first is a one-line KQL query. Then a regular expression, a long pattern list, a threshold rule that counts hosts per user, an ES|QL query that adds up bytes, an EQL sequence that ties three events from two different artifacts together, and finally a sequence for NemesIIS, the IIS attack of December 2026: a web request in the IIS log, then the web server starting a compiler or a shell: a successful attack. And last, a wide net: one ES|QL filter on the IIS log alone that flags every request shaped like the exploit, whether it worked or not.

## 17. Every rule has the same four parts

**SAY:** Every rule has four parts: where it reads, what it looks for, when it runs, and how loud it is. Use index patterns like logs-velociraptor dot artifact, not the old velociraptor data view, which still includes leftover indices from the removed light tool. The one thing to understand is @timestamp. For some artifacts it's the export time, so a short look-back is enough. For event logs, USN, Prefetch and SRUM it's when the event happened, maybe days before the export, so the rule must look back that far.
**DO:** Open one of the rules in Kibana and point at Definition, Schedule and the index pattern.

## 18. Rule 1 · Tmux use: a one-line KQL query

**SAY:** The simplest possible rule: any process whose executable path contains tmux. Pslist's timestamp is the export time, so a five-minute schedule with a six-minute look-back catches every new export. Every export alerts once per running tmux process.
**DO:** Kibana > Rules > [VElastic] Tmux use > show Definition. Then launch a Linux.Sys.Pslist hunt on a host with tmux running (or export an existing one) and show the alert in Alerts.

## 19. Rule 2 · URL visited by IP address: a regex

**SAY:** Second rule: a browser visited a URL that contains an IP address instead of a host name. KQL can't do regular expressions, so this one is Lucene. A Lucene regex must match the whole value, hence the dot-star at both ends. In between: four groups of one to three digits separated by dots.
**DO:** Kibana > Discover > Lucene > paste the query > index logs-velociraptor.windows_applications_firefox_history-* > show matching URLs. Then show the rule's Definition.

## 20. Rule 3 · Suspicious services: many patterns, one field

**SAY:** Third rule: a service whose command line points at a shell, a living-off-the-land binary, a user-writable folder, or a remote-execution tool like PsExec. Attackers install services for persistence and to move between machines. It's one field, process.command_line, with twenty-five patterns. Note the doubled backslashes: KQL needs them.
**DO:** Kibana > Rules > [VElastic] Suspicious Services Running > Definition. Optional live test: on a lab host, sc create demo binPath= "cmd.exe /c echo hi" ; run a Windows.System.Services hunt named export_services_demo; after export, show the alert. Delete the service afterwards: sc delete demo.

## 21. Rule 4 · Lateral movement: count hosts per user

**SAY:** Fourth rule, a threshold rule: one account logging on over the network or by RDP to two or more hosts. That's how an attacker with stolen credentials moves. Logon event 4624 with logon type 3, 10 or 9, leaving out machine and built-in accounts and local logons. The threshold groups by user and alerts when the unique host count reaches two.
**IMPORTANT:** Our Evtx mapping keeps Windows event fields under winlog.event_data.*, so the rule uses winlog.event_data.TargetUserName, LogonType and IpAddress, not the Winlogbeat names user.name and source.ip. A version written with those names never fires on this data (see detection-rules/confirmed/06-lateral-movement-logons).
**DO:** Kibana > Discover > logs-velociraptor.windows_eventlogs_evtx-* > event.code: 4624 > add the winlog.event_data.* columns to show the field names. Then show the rule's threshold settings.

## 22. Rule 5 · Possible exfiltration: add up the bytes

**SAY:** Fifth rule, ES|QL, which reads like a pipeline. Take the SRUM network usage records, which say how many bytes each application sent per hour. Add them up per host and application, keep those over one megabyte that aren't browsers or other known chatty programs, biggest first. SRUM keeps about thirty days, so even a program that uploaded data and was deleted still shows up.
Two things to get right: the SRUM mapping lowercases the application path, so the exclusion list must be lower case, as here. And @timestamp is the SRUM record time, up to a month old, so the rule needs a long look-back, about 31 days, and should run daily.
**DO:** Kibana > Discover > ES|QL > paste the query > run: show the table of hosts and apps with MB sent. Then show the rule.

## 23. Rule 6 · Created, run and deleted: an EQL sequence

**SAY:** The last rule ties events from two artifacts together. A program file is created, according to the NTFS USN journal; it runs, which creates its Prefetch file; and it's deleted again, all on one host within ten minutes. That's what droppers and attacker tools that clean up after themselves look like. Each step has its own join key, because Prefetch's file.name is the .pf file; the program name is in process.name. The names are lowercased by the mappings, because EQL joins are case-sensitive and Prefetch writes names in upper case.
This is the real test from December 5th: the Python installer created at 19:55:03 UTC, first run seven seconds later, deleted at 19:55:17.
**DO:** Kibana > Dev Tools > run the query against logs-velociraptor.windows_forensics_*/_eql/search with a filter on that time range (times in UTC with a Z). Show the one sequence with its three events. Then Security > Rules > the EQL rule > Alerts.

## 24. Why the sequence stayed silent: one date format

**SAY:** That rule didn't fire at first, and finding out why is a good lesson. Each step fired on its own. The full sequence found nothing, even pinned to one file in a ten-minute window. Even the simplest sequence, two USN events with no join, found nothing, so the rule wasn't the problem. Then two tiny test indices: same documents, default date format: match. Add the exporter's custom format with epoch_second to @timestamp: nothing. That was it. On Elasticsearch 9.0.8, an epoch_second format on @timestamp makes every EQL sequence come back empty, while normal queries work. The exporter now maps @timestamp as a plain date; after a re-export, the rule fired.
**DO (optional):** In Dev Tools, create eql-test-fmt with the epoch_second format and two docs, run 'sequence [any where file.name == "x"] [any where file.name == "x"]' and show the empty result; same with the default format, show the match. DELETE the test indices afterwards.

## 25. NemesIIS: one request runs code inside IIS

**SAY:** Before rule seven, the story behind it. NemesIIS, CVE-2026-142748, was patched on December 8th. It lets anyone run code on an IIS server with ASP.NET on the .NET Framework, with one request: no login, no click, default settings. It chains three bugs. Three dots in a path act as a parent-directory step, and a path over 259 characters only gets a weaker check, so the request reaches pages under the Windows folder, in WinSxS. The cookieless-session filter moves text from the query into the path after the checks have run. And curly quotes, which Windows allows in file names, break out of a comment in the Visual Basic code ASP.NET generates for the page. IIS compiles that code with vbc.exe and runs it. Microsoft patched it six days after the report, real exploitation started about thirteen hours after the patch, and two days later Huntress counted over three thousand servers hit. So there are two traces to hunt: the strange URL in the IIS log, and w3wp.exe starting the compiler and then a shell. And a 404 or 500 in the log doesn't mean the attack failed.
**DO:** Nothing; stay on the slide.
**NOTE:** Figures from the InfoSec Mastery video 'NemesIIS (CVE-2026-142748): Everything You Need to Know' (as of 2026-12-10) and Unit 42 (2026-12-10).

## 26. Rule 7 · NemesIIS successful attack: request, then shell

**SAY:** Rule seven, named NemesIIS successful attack, ties those two traces together. Step one is the request in the IIS log: three dots, a cookieless token, or an encoded curly quote or line separator, in a URL longer than 259 characters. Step two, on the same host within two minutes, is Security event 4688: w3wp.exe starting the VB compiler, a shell, or a recon tool like whoami or nltest. Two details matter. IIS writes the log line when the request ends, after the injected code has run, so the IIS artifact subtracts time-taken to get the start time; with the logged time the sequence would never match. And the rule doesn't filter on the status code, because a 500 can still be a working exploit. This one isn't tested yet: it needs a new IIS log artifact, and the URL patterns are guesses until we fire the public proof of concept at a lab server. It only fires when the attack got as far as running something; rule eight catches the attempts.
**DO:** Show detection-rules/proposed/21-nemesiis-request-then-shell: the Custom.Velastic.Applications.IISLogs artifact (custom-velo-hunts/Custom.Velastic.Applications.IISLogs/) and its mapping in velo_to_so_full/mappings/. Optional: step 1 alone in Discover on logs-velociraptor.custom_velastic_applications_iislogs-* also finds scans that failed.
**NOTE:** Process-creation auditing with command lines must be on for the IIS servers, and the Security log on a busy IIS server rolls over within days: hunt soon after the alert.

## 27. Rule 8 · Possible NemesIIS attack: one ES|QL filter

**SAY:** Rule eight, Possible NemesIIS attack, is the wide net. It is step one of rule seven on its own: any request in the IIS log longer than 259 characters with three dots in the path, a cookieless token, a path ending in two dots, or a curly quote or line separator, encoded or not. It doesn't need the Security log, so it fires on every attempt: scans, failed tries and real attacks alike, whatever status IIS returned. Why ES|QL and not KQL? KQL can match the patterns but can't count characters, and the length is what keeps normal URLs out. ES|QL has LENGTH. Two tricks: TO_LOWER, because LIKE is case-sensitive and IIS keeps the client's case; and the line separator is invisible, so the query builds it from its UTF-8 bytes with FROM_BASE64 instead of pasting it. The METADATA line and _id in KEEP let Kibana recognise a request it already alerted on.
**DO:** Kibana > Discover > ES|QL > paste the query > run on the IIS log data stream. Then Security > Rules > Create rule > ES|QL, name it Possible NemesIIS attack, severity medium, risk 47.
**NOTE:** Checked on Elasticsearch 9.2 with ten sample IIS rows: all seven attack-shaped URLs matched, the three normal ones (a short /.../, a long clean URL, a long URL with ../) did not. Not yet run against a real attack or the public PoC; @timestamp is the request time, so look back as far as the hunted logs reach.

## 28. Checklist for your own rules on VElastic data

**SAY:** Six things to check when you write your own rules on this data. Read one data stream. Look up the real field names in Discover, because the mapping decides them. Match the case. Fit the look-back to what @timestamp means for that artifact. Use UTC in Dev Tools. And for sequences, make sure @timestamp has no custom format.

## 29. Hunt in Velociraptor. Alert in Elastic.

**SAY:** That's VElastic Bridger in practice: hunt in Velociraptor, export with the CLI or the GUI, and alert in Elastic, with rules from one line of KQL up to EQL sequences. Every rule from this video is in the detection-rules folder on GitHub, one folder per rule, with its settings and a Kibana export you can import; the two NemesIIS rules are still under proposed until they have been tested on a real attack.
