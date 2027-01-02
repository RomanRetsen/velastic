# velo_to_so_full usage

Exports finished Velociraptor hunt results into Elasticsearch (tested with Security Onion's),
driven by one mapping file per artifact in `mappings/elasticsearch/`. A mapping is an
**allowlist**: only the Velociraptor fields it lists are indexed, each renamed
to its ECS target and given an explicit Elasticsearch type. Every document also
gets `@timestamp`, `host.id`/`host.name` and `event.dataset` (`velociraptor.<artifact_name>`, matching the data stream name), and
`velociraptor.hunt_id`, plus where the row came from (see "Host details"
below). All other fields are dropped
(there is no raw copy of the row). Artifacts without a mapping file are
not exported at all.

`velastic_cli.py` is the command-line tool; `velastic_gui.py` is a desktop
GUI over the same core and options (see "GUI" below). `export.py` is the old
name of `velastic_cli.py` and still works as an alias. For OpenSearch and Wazuh,
see [vopen](#vopen-opensearch-and-wazuh).

## Install

    pip install -r requirements.txt

(The GUI also needs PyQt6, which is in `requirements.txt`.)

## One-shot: export a single finished hunt

    python3 velastic_cli.py \
      --config ../api_client.yaml \
      --es-url https://<elasticsearch-host>:9200 \
      --es-user elastic \
      --es-password '<password>' \
      --hunt H.C1234567

Add `--es-no-verify-certs` if your Elasticsearch presents a
self-signed certificate you haven't imported into your local trust store, or
better, name its CA with `--es-ca-file`.
The tool then prints a single `WARNING: TLS certificate verification is off`
line to stderr instead of a Python warning on every request.

Credentials can also come from environment variables instead of flags:

    export VELO_ES_USER=elastic
    export VELO_ES_PASSWORD='<password>'
    python3 velastic_cli.py --es-url https://<elasticsearch-host>:9200 --hunt H.C1234567

## Watch mode: export every hunt as it finishes

    python3 velastic_cli.py \
      --es-url https://<elasticsearch-host>:9200 \
      --watch \
      --poll-interval 600 \
      --state-file velastic-state.json

Polls Velociraptor every `--poll-interval` seconds for hunts in the `STOPPED`
state whose description starts with `--hunt-prefix` (default `export_`) and
that aren't yet recorded in `--state-file`, and exports each. Hunts without the
prefix are ignored, so name a hunt e.g. `export_pslist_sweep` to opt it in. The
match is case-sensitive. `--hunt <ID>` ignores the prefix.

**Stopping answered hunts.** Velociraptor keeps a hunt running until it expires,
even if every client has answered. At each poll, watch mode therefore stops a
running hunt with the prefix, and exports it right away, once:

- it has run for at least a minute,
- at least one client has answered, and
- every online client it targets has answered (a failed collection counts).

This includes hunts started in Velociraptor's own GUI. Paused hunts are left
alone. Clients that have been offline for more than 5 minutes are not waited
for, so they are never collected. To wait for them, give the hunt another
prefix and export it with `--hunt`, or turn this off with `--no-auto-stop`,
`auto_stop: false` in `velastic.yaml`, or Settings > Watch > Stop answered
hunts. Hunts then stop only when they expire. The API user needs a role that
may start hunts, such as `investigator`.

Polls run every `--poll-interval` seconds, default 600 (the GUI enforces a
10 s minimum). A runtime failure such as a bad config file or the server
being down prints one `LOG:` line and exits 1 instead of a traceback; Ctrl-C
exits 130. `--hunt` and `--watch` check the Elasticsearch connection and
credentials at startup, so a wrong password stops them right away. The GUI
checks both servers (10 s at most each) before every poll or export (a wrong password fails the job
with an error in the log), and logs when a status-dot check starts failing or
recovers. When Elasticsearch rejects the login, the GUI forgets the
password and stops the watch; the next Start watch, Poll now or Export asks
for the user and password again. `--hunt` records the hunt in `velastic-state.json`, so `--watch` won't
export it again.

A prefixed hunt is also ignored when **none** of its artifacts has a mapping
file. It's logged once and *not* recorded in the state file, so it gets exported
on a later poll once you add the mapping. Mapping files are re-read before
every poll, so you don't need to restart `--watch`. If a hunt has some mapped and
some unmapped artifacts, only the mapped ones are exported (the GUI asks first, see
[Missing mappings](#missing-mappings)). The same artifact
rules apply to `--hunt <ID>`, which exits with an error if nothing is mapped. The state
file persists across restarts — stopping and re-running `--watch` will not
re-export hunts already recorded there. `velastic-state.json` is gitignored; back it up
separately if you rely on it. If it can't be read (e.g. a slip while editing
it), nothing is exported and the error names the line: correct it, or delete it
to start over.

## Settings file: velastic.yaml

Both tools read `velastic.yaml` (next to the scripts; `--settings-file` to
use another) for any option you don't give on the command line. Precedence:
command-line flag > environment variable (`VELO_ES_USER`, `VELO_ES_PASSWORD`)
> `velastic.yaml` > built-in default. The GUI's Settings -> Save writes this
file, only with the values that differ from the built-in defaults. It is
gitignored and **never contains the password**.

Default paths are absolute, next to the tool: `--config` is `api_client.yaml`
in the repo root, and `--state-file`, `--mappings-dir`, `--settings-file` and
`--lock-file` are `velastic-state.json`, `mappings/elasticsearch/`, `velastic.yaml` and
`velastic.lock` in `velo_to_so_full/`. A relative path in `velastic.yaml` is
resolved relative to that file; a relative path given as a flag is relative to
the current directory.

```yaml
config: ../api_client.yaml
es_url: https://<elasticsearch-host>:9200
es_user: elastic
es_verify_certs: true
poll_interval: 600
hunt_prefix: export_
```

## One instance at a time

Only one VElastic process, CLI or GUI, in any mode (including `--launch` and
`--hunt`), may run at a time. A second one prints, e.g.,
`velastic already running (pid 1234, gui, since 2026-11-29T11:02:00)` and exits
with code 2. The lock (`velastic.lock`, `--lock-file`) is released
automatically when the process exits, even after a crash. If the lock file
can't be opened, VElastic refuses to start.

## Launching a hunt from the CLI

    python3 velastic_cli.py --launch --launch-artifacts Windows.System.Pslist \
        --launch-description export_pslist_sweep --launch-os windows --launch-expires 3600

The bare hunt ID is printed on stdout (the `launched hunt ...` line goes to
stderr), so `HUNT=$(python3 velastic_cli.py --launch ...)` captures it. The
hunt starts unpaused; watch mode exports it once every online client has
answered, or it has expired. A description that doesn't start with `--hunt-prefix` (default `export_`)
produces a warning, since `--watch` would ignore it. `--launch-param KEY=VALUE`
(repeatable) sets an artifact parameter for every launched artifact; other
options are `--launch-include-labels`, `--launch-exclude-labels`, and
`--launch-expires` (default 3600). Choose clients by OS or by labels, not both:
given an OS, Velociraptor ignores the labels and hunts on every client with
that OS, so VElastic refuses the combination here, in the GUI and in schedules.
Invalid launch options give a usage error (exit code 2). `--launch` needs only the Velociraptor config, not
Elasticsearch.

## Hunt presets

A preset is a named set of artifacts, such as "Persistence". Create it once,
then launch it as often as you like. Each launch is **one hunt** with all of its
artifacts, and watch mode exports it like any other.

In the GUI, press **Presets...** in the status bar: Add..., Edit... and Delete
change the list, and Launch... starts the selected preset after showing where
it will run. You can change the target there; that applies to this launch only.

From the CLI (the bare hunt ID is printed on stdout, as with `--launch`):

    python3 velastic_cli.py --launch-preset Persistence
    python3 velastic_cli.py --launch-preset Persistence --launch-include-labels suspect

The presets are in `velastic-presets.yaml` next to the scripts (`--presets-file`). To
write it by hand, copy [`presets.example.yaml`](presets.example.yaml):

```yaml
presets:
  - name: Persistence
    artifacts:
      - Windows.System.TaskScheduler
      - Windows.Sysinternals.Autoruns
      - Windows.Sys.StartupItems
      - Windows.System.Services
    os: windows
    cpu_limit: 75
    expires: 1h
```

Then check it; this needs no server and exits with 1 if something is invalid:

    python3 velastic_cli.py --list-presets

- **Target:** all machines, one OS, or labels; not an OS together with labels.
  To run a preset on a few machines, give them a label in Velociraptor first. On
  the command line, `--launch-os`, `--launch-include-labels` and
  `--launch-exclude-labels` together replace the preset's whole target, so
  `--launch-include-labels ""` means all machines. The other `--launch-...`
  options are refused: edit the preset instead.
- **CPU limit:** 1 to 100 percent, 75 if you don't set it. It is the average
  share of all cores that the whole Velociraptor client may use on a computer,
  however many artifacts it collects, so there is no need to divide it. Short
  peaks above it are normal. A few artifacts bring their own limit, which then
  applies to them instead.
- **Parameters:** as in [scheduled hunts](#scheduled-hunts), but `{now}` is the
  moment you launch. Placeholders and dates need quotes in the file.
- **Missing artifacts:** if the server doesn't have one of the artifacts,
  nothing is launched and the log names it.
- **Shared limits:** the artifacts of a hunt share its row and upload limits on
  each computer, and the export waits for the slowest one. Split a preset that
  collects very much.
- **Names:** the hunts are called `export_preset_<name>_<date>_<time>`, starting
  with your `--hunt-prefix`.

Saving in the GUI rewrites `velastic-presets.yaml`, so comments you added are lost.

## Detection rules: copy them from Kibana

    python3 velastic_cli.py --rules-list
    python3 velastic_cli.py --rules-export            # all rules
    python3 velastic_cli.py --rules-export --rule 5   # one rule

`--rules-list` compares the rules in Kibana with the folders in
[`detection-rules/`](../detection-rules/) and changes nothing.
`--rules-export` shows the same list, asks, and saves each rule as its
folder's `rule.ndjson`.

| State | Meaning |
|---|---|
| same | Kibana and `rule.ndjson` agree |
| different | both exist but differ; the list shows the changed lines (`-` repository, `+` Kibana). Only saved with `--rules-overwrite` |
| only in Kibana | not saved yet, or `(no folder)`: create a folder with a README first ([how](../CONTRIBUTING.md#adding-a-detection-rule)) |
| only in the repository | `rule.ndjson` exists, but no such rule in Kibana |
| not ready | the folder has no `rule.ndjson`, and Kibana has no such rule |
| problem | see the line below it; nothing is saved for this rule |

- **Which rules:** all whose name starts with `--rules-prefix` (default
  `[VElastic]`), or matches `--rules-match REGEX`. For single rules, use
  `--rule` with the folder number (`5`) or the name (`"Possible Exfil"`, with or
  without the prefix), once per rule. Elastic's own prebuilt rules are never
  included. A rule belongs to the folder whose README has its exact
  name under "Kibana rule name", and once saved, to the folder with its
  `rule_id`, so it may be renamed later.
- **Login:** the Elasticsearch user and password. VElastic logs in through
  Security Onion's web address (`https://<es_url host>/kibana`, port 443), so
  no tunnel or open port 5601 is needed. Another address: `--kibana-url`. An
  account with a second factor doesn't work. Unencrypted `http://` is refused,
  except on this computer (a tunnel).
- **What is saved:** the rule switched off, with only the settings that
  Kibana 8.0 already knew, so any Elastic 8.0 or later can import it, also an
  older one than yours. Names, dates, alert actions, exceptions and newer settings (such as
  alert suppression) are left out; the list names any that were set. A rule on a data
  view is saved with that view's index patterns, because the view itself exists
  only in your Kibana. ES|QL rules need Elastic 8.11 or later, new terms rules 8.4.
- **Before you commit,** read the file. IP addresses, e-mail addresses and
  default Windows computer names are pointed out; other names can't be
  recognised.

`--yes` skips the question, for scripts. The exit code is 1 if a rule has a
problem or Kibana can't be reached.

## Detection rules: send them to Kibana

    python3 velastic_cli.py --rules-import            # all rules
    python3 velastic_cli.py --rules-import --rule 7   # one rule

It shows the same list, asks, and sends the `rule.ndjson` files:

- **Only in the repository:** the rule is created, **switched off**. Read it in
  Kibana and switch it on there.
- **Different:** only with `--rules-overwrite`. Kibana's rule is changed to the
  file's settings. Whether it is on, its alert actions and its exceptions stay.
- **Not ready:** there is no `rule.ndjson` yet, so nothing is sent.

Nothing is deleted. Just before sending, the rules are read again: one that
somebody changed since the list was made is left alone. These need a change in
Kibana by hand, and the message says so:

- A setting that is in Kibana but not in the file: Kibana only takes new
  values, it doesn't clear old ones.
- Other index patterns for a rule on a data view: the view wins over them.
- Another rule type: create a new rule.

The user needs the right to edit rules in Kibana. `--rule`, `--rules-match`
and `--yes` work as for the export.

## Scheduled hunts

VElastic can launch hunts periodically, like cron. It does so **only while
watch mode is on** (`--watch`, or Start watch in the GUI), so every hunt it
launches can also be exported. Nothing is launched while VElastic is closed.

The schedules are in `velastic-schedules.yaml` next to the scripts (`--schedules-file`).
Use the GUI's Schedules... dialog, or copy
[`schedules.example.yaml`](schedules.example.yaml), which has five commented
examples, and edit it by hand:

```yaml
schedules:
  - name: evtx_logons
    cron: "0 6,18 * * *"        # minute hour day-of-month month day-of-week, local time
    artifacts: [Windows.EventLogs.Evtx]
    parameters:
      Windows.EventLogs.Evtx:
        StartDate: "{now-12h}"
        EndDate: "{now}"
        IDRegex: "^(4624|4625)$"
    os: windows
    expires: 6h
```

Then check it; this needs no server and exits with 1 if something is invalid:

    python3 velastic_cli.py --list-schedules

- **Quotes:** placeholders and dates need quotes in the file. Without them YAML
  reads `{now-12h}` as a dictionary, and VElastic rejects the schedule.
- **Placeholders:** `{now}` is the scheduled time in UTC; `{now-12h}` and
  `{now+1d}` move it (`m`, `h`, `d`, `w`). Set both `StartDate` and `EndDate` so
  that windows follow each other. Without an end date, clients that answer late
  also return newer events, and the next hunt exports those a second time.
- **Expiry:** a run is skipped while the schedule's previous hunt is still
  running. Watch mode stops a hunt once every online client has answered (see
  [Watch mode](#watch-mode-export-every-hunt-as-it-finishes)), but a client that
  never answers keeps it running until it expires, so keep `expires` shorter than
  the time between runs. VElastic warns if it isn't.
- **Missed and late runs:** runs missed while watch mode was off are skipped. A
  run that comes due during an export is launched once the export is done, with
  dates still counted from its scheduled time; if several came due, only the
  latest is launched. A launch that fails is logged and waits for the next run.
- **Names:** the hunts are called
  `export_scheduled_<name>_<date>_<time>`, starting with your `--hunt-prefix`.
  The GUI marks them with a ⏱, and typing `scheduled` in the hunts filter lists
  only them.
- **Changes** apply without a restart: `--watch` reads the file again after each
  poll, the GUI every 30 seconds. If the file or one schedule in it is broken,
  its previous version stays in use, until VElastic is closed. The error is
  logged at once and then every hour, and the GUI shows it in red in the status
  bar.
- **Status bar:** next to the server health dots, the GUI shows how many schedules
  are active and which hunt is next. The dot is green while watch mode is on, grey
  while it is off, and red if the file has errors.

In the GUI's schedule editor, parameters are Velociraptor's `specs` JSON. You can
paste a whole request from Velociraptor's hunt wizard, but only its `specs` are
used. **Show parameters** lists what the selected artifacts accept, and
**Parameter guide...** explains the format with an example. Saving in the
GUI rewrites `velastic-schedules.yaml`, so comments you added are lost.

`--watch --no-schedule` exports without launching anything. As with `--launch`,
the API user needs a role that may start hunts, e.g. `investigator`.
`velastic-schedule_state.json`, next to `velastic-schedules.yaml`, records each schedule's last
hunt; you don't need to edit it.

## GUI

    python3 velastic_gui.py            # same options as velastic_cli.py

The window opens centred at 3/4 of the screen. The log takes most of it; the
processed hunts are on the left, newest first. Right-click a hunt to copy its
ID, show it in the log, show its saved log, export it again, or retry it at
the next poll. Double-clicking a hunt opens its saved log. "Show waiting
hunts" lists hunts that aren't finished yet or have no mapping. The legend under
the list explains the dots: green exported, purple exported with mapped fields
missing (see Field check), gold retrying, red failed, blue skipped (see
[Missing mappings](#missing-mappings)), grey waiting.

Nothing runs until you press a button: Start watch / Stop / Poll now (F5) /
Export hunt... / Launch hunt... / Schedules... / Mappings... / ECS hints... /
Settings... (Ctrl+,) / Presets... / Detection rules... / Accounts... / Self-generated network map... (these four in the status bar). Start watch also turns on the [scheduled hunts](#scheduled-hunts). The
countdown to the next poll is at the right of the toolbar. Next to it, small gauges show CPU and memory use of the whole machine
(System) and of VElastic itself (all its threads), refreshed every 2 s; bars
turn gold from 70% and red from 90%. VElastic's CPU is its share of the whole
machine, so one busy core on a 16-core server reads 6%; hover for the figure in
cores. Export hunt... records the hunt in `velastic-state.json`, like `--hunt`. Stop
cancels the running job between rows or chunks; closing the window during a
job asks first and waits at most 15 s.

Mappings... edits the mapping files and can list the fields of sample rows
from a finished hunt. Saving drops comments inside the `fields:` list (the
leading comment block is kept). Changing a field's type offers to roll the
data stream over. Settings... changes every option, with connection tests.

### Self-generated network map

Self-generated network map... (bottom right) shows every client the server knows, the IPv4
subnets they are in, and devices there that have **no Velociraptor agent**: a
machine somebody forgot, a printer or router, or something that shouldn't be
there. It reads from Velociraptor only, and exports go on behind it.

**Opening the map launches a hunt.** The map first shows what is already known.
At the same time it asks all clients for their addresses and ARP caches, with a
hunt named `network_map_search` (`Generic.Network.InterfaceAddresses`,
`Windows.Network.ArpCache`, `Linux.Proc.Arp`; it expires after 10 minutes).
Meanwhile a red line says "Searching for hidden endpoints...", and when the
online clients have answered, or after 2 minutes, the devices are added.

- Opening the map again within those 10 minutes uses the same hunt. **Search
  again** always launches a new one; **Refresh** only reads results again.
- The API user needs a role with `START_HUNT` (e.g. `investigator`). Without it
  the map still works, with the data of earlier hunts.
- Watch mode doesn't export this hunt, because its name lacks the hunt prefix.
- Nothing is sent to the unknown devices: there is no ping or port scan.

**Reading the map**

- Circles are clients: the colour is the operating system, an outline means
  offline (not seen in the last 5 minutes). Heavier links belong to hosts in
  several subnets.
- Squares are devices without an agent: red if unknown, grey if you marked them
  as known.
- Click a subnet to show or hide what is in it (more than 30 start hidden), a
  host or device for its details, and the background for a list of all unknown
  devices that you can copy.
- **Mark as known...** gives a device a name, such as "Printer 2nd floor". Names
  are kept by MAC address in `velastic-known_devices.yaml`, next to the tool. Known means
  recognised, not trusted: a MAC address can be copied.
- `(!)` marks a device that uses the address of a client with another MAC: a
  reused DHCP address, or something posing as that client.
- Searching for `no agent` highlights the unknown devices.
- **Drag** a host, a device or a subnet to move it; a subnet takes its hosts
  along, and so does the title "Subnet unknown". Positions are saved in
  `velastic-network_map_layout.json`, next to the tool. From the first move on, every
  subnet stays where it is, so a large one that you open can cover its
  neighbours: drag it away. New subnets appear below the others. **Reset
  layout** forgets all positions, but not what you drew.
- **Draw** opens a panel to add what the endpoints can't report: a router,
  switch, firewall, the internet, a note, or a **Line** between two things
  (click one, then the other; Esc ends). Right-click a drawn item or line to
  rename or remove it; Delete removes the item you clicked last. All of this is
  dashed and has no colour, so that your own notes can't be taken for evidence,
  and it isn't in the table or the CSV.
- Your router is probably on the map already, as a device without an agent.
  Right-click it for **Show as router** (or switch, or firewall). It stays red
  until you mark it as known.
- A drawn line is hidden while one of its ends isn't on the map, e.g. because
  its subnet is closed; the line at the bottom says how many. **Subnet lines**
  in the panel shows or hides all automatic lines.
- Drag the background to pan, turn the mouse wheel to zoom; **Fit** shows the
  whole map again.
- **Table** shows the same data as a list with one row per address, including
  the addresses that aren't drawn and why. Click a title to sort. The search
  hides the hosts and devices that don't match, and shows every address of
  those that do.
- **Export...** saves what is shown: the map as SVG or PNG, the table as CSV
  with the rows in the order on the screen. The file contains hostnames and
  internal IP and MAC addresses. In the CSV, a value that a spreadsheet would
  run as a formula starts with an extra `'`.

**An empty list doesn't mean a clean network.** Devices are found in the ARP
caches of clients, which hold only what a client talked to in the last minutes
or hours, in its own subnet. The map can't see:

- a device no client has talked to recently (search again at other times)
- subnets where no client reports, and devices behind a router or NAT
- a device that copies the MAC address of a client
- what only Macs see: there is no ARP artifact for macOS

### Detection rules

Detection rules... (bottom right) is `--rules-list`, `--rules-export` and
`--rules-import` in a window
([states, login and what is saved](#detection-rules-copy-them-from-kibana),
[what is sent](#detection-rules-send-them-to-kibana)).
It reads the rules when it opens and on Refresh. Select a rule to see what
differs. Tick one or several, or use **Select all** (only the rules found by
the search). **Save to repository** asks before replacing a file that differs;
**Send to Kibana** always asks and names the rules. A rule that differs can go
either way, so look at the differences first. Rules without a tick box can't be
copied: they are the same, not ready, have a problem or have no folder.

### Accounts

**Experimental:** the counting was checked with sample logs, with invented events
and with real PowerShell remoting on live computers, but not yet with real
remote desktop and `runas` logons. Compare the first results with Windows' Event Viewer.

Accounts... (bottom right) shows which accounts were used on which Windows
computers in the last 7 days, how often and in what way, and **what is new
compared with a baseline** you approved. A new account, or an account's first
remote desktop logon on a computer, is how a stolen account usually shows up.

**Opening the window launches a hunt** named `account_baseline` on all Windows
clients. It uses Velociraptor's own `Windows.EventLogs.Evtx`, limited to event
4624 of the last 7 days in the Security log, so there is nothing to install. The
events stay on the Velociraptor server, which counts them; VElastic receives
only the totals. The table appears when every computer
that is online or already reading has answered, or after 10 minutes. If some are
offline, it waits at least 2 minutes, in case one is just starting. **Show now**
skips the wait. Computers that answer later are added to the table by themselves,
as long as the window is open. **Cancel** stops the hunt and shows
what has arrived. A result less than an hour old is shown right away;
**Collect again** starts a new hunt. The API user needs a role with
`START_HUNT`. Watch mode doesn't export this hunt.

**Reading the table**

- **Above:** accounts are rows, and columns are the **target**, the computer that
  was logged on to. A cell is the number of logons: the more, the darker.
- **Below:** the same logons with their **logon type, source and target**. Click a
  column title to sort. Ctrl+C copies the selected cells or lines.
- Click a cell or a line for its days and times at the right.
- The **source** is what the target's log says: an address, a computer name or
  both. An address gets the name of the Velociraptor client that last used it.
  "Not recorded" means that Windows left it out. The name in an NTLM logon is sent
  by the other side, so an attacker can invent it.
- What is counted (event 4624):

  | Kind | Logon types |
  |---|---|
  | At the keyboard | 2, 11 |
  | Remote desktop | 10, 12 |
  | Other credentials | 9: `runas /netonly`, also typical of pass-the-hash |
  | From the network | 3, 8, if they came from another computer: PowerShell remoting, file shares, remote administration |
  | Unlock | 7, 13: only in the details. With a source address it is a remote desktop reconnect |
  | Background | all others: services, scheduled tasks, a computer's network logons to itself. Hidden until you tick **Background logons** |

- Computer and service accounts are left out. Local accounts of the same name
  share a row, but are compared one by one.

**The baseline**

1. Review the first result, then press **Save as baseline...** Whatever happened
   in those 7 days counts as normal from then on, also what an attacker did.
2. After that, a red frame and the word "new" mark an account no computer in the
   baseline knows, one that is new on this computer, or one used there in a new
   way. More logons than before are not marked.
3. **Mark as expected** approves one cell; saving again approves everything.
   Both only add. **Start over...** forgets the whole baseline.

"(not compared)" under a computer means that it isn't in the baseline yet. The
baseline is kept in `velastic-account_baseline.json`, next to the tool, readable only by
the user who runs it. It says who worked where and when: check whether your
organisation has rules for such data.

**What it can't tell you**

- Windows writes new events to the log file with a short delay. After a logon,
  wait a minute before you press Collect again.
- The Security log overwrites itself, and an administrator can clear it. If a
  computer's first logon event is much younger than 7 days, the window says so;
  it can't tell this from a computer that was off.
- Every logon event is sent to the server, also those of computers and services,
  at 1.5 KB or more each. A domain controller with a large log may not finish in
  10 minutes, or may reach Velociraptor's limit of 1 million rows. It is then
  listed as failed.
- Linux and macOS clients are not included.

A client can also be listed as unknown, if its network adapter was replaced
since its addresses were collected.

**Where subnets come from:** the addresses and masks each client reported in its
newest answer. Clients without any are listed under "Subnet unknown". Loopback,
link-local, IPv6, /32 and host-only addresses (Docker, WSL, VirtualBox...) aren't
drawn, but are in the host's details with the reason. The map shows subnet
membership, not cabling, switches or routes. Two sites that use the same range,
such as `192.168.1.0/24`, appear as one subnet.

### Keyword search

Wherever you pick an artifact or a hunt there is a search box: Launch hunt...,
the schedule editor, Export hunt..., and in Mappings... the drop-down lists and
New.... As in Velociraptor, every word must match, in any order: `windows pslist`
finds artifacts with both words in their name or description. Descriptions come
from the server; without it, only names are searched. Hunts are found by ID,
description or artifact (in Mappings..., ID or description). Ticked artifacts
stay visible whatever you search for.

### Missing mappings

When a poll, Export hunt... or Export again meets a finished hunt with results
that no mapping covers, the GUI holds the hunt back and lists those results in
the Missing mappings window. Polls and other exports go on behind it. For each
result:

- **Create mapping...** opens the mapping editor with sample rows of that hunt.
- **Skip** leaves the result out of that hunt's export, even if you add a
  mapping later. The next hunt with the same artifact asks again.

Once everything in a hunt is decided it is exported, unless all of it was
skipped. Closing the window decides nothing; the Missing mappings button above
the hunts list reopens it. Skips are saved in `velastic-state.json`; right-click a hunt
and choose **Undo skip** to export it again and be asked again. Results without
rows are never asked about, and sources of a multi-source artifact are listed
one by one.

The CLI never asks: it exports what is mapped and logs the rest. It respects
skips made in the GUI.

### ECS hints

The mapping editor suggests ECS targets from `ecs_hints.yaml`. In a new mapping
the suggested fields are already ticked. A field it doesn't know has a blank,
highlighted target: enter one before ticking it. Check the suggestions: the
file knows field names, not what your artifact means by them.

ECS hints... edits the file, as a table or as raw YAML:

```yaml
hints:
  - {field: OSPath, target: file.path, type: keyword}
  - {field: Name, artifact: "*Pslist*", target: process.name, type: keyword}
```

- `field`: case, spaces, `_` and `-` don't matter. A dotted name must match as
  a whole (`Hash.MD5`, not just `MD5`).
- `artifact` (optional): a wildcard on the mapping name. An entry that has one
  beats an entry without.
- A hint isn't used when the sample value doesn't fit its `type`.

Edits in the table drop comments inside the list (it asks first); raw text is
saved as typed. The exporter doesn't read this file.

If the password isn't given by `--es-password` or `VELO_ES_PASSWORD`, the
GUI asks for it the first time it needs Elasticsearch, and keeps it in
memory only.

The GUI needs a desktop session. On Linux with Qt >= 6.5, if it fails with
"Could not load the Qt platform plugin xcb", install `libxcb-cursor0`. To run
it on a workstation, open the SSH tunnel to the Velociraptor API first
(see [INSTALL.md](../INSTALL.md) §1.1).

A `--config` file that isn't an API client config (for example
`client.config.yaml`) is rejected with a clear message.

## Saved logs

The CLI and the GUI save their log under `--log-dir` (default `logs/` next
to the scripts; `log_dir` in `velastic.yaml`, or Settings):

- `velastic.log` gets every line, from every run; it rotates at 5 MB and
  keeps 5 files.
- `hunts/<hunt ID>.log` gets every line about that hunt, from every run:
  lines logged while it was exported (even ones that don't name it, such as
  an Elasticsearch error mid-export) and lines that name its ID (launch,
  waiting, retries). These files are never rotated or deleted; delete one to
  forget that hunt's history.

Per-batch progress lines are not saved. If the log directory can't be used,
one warning is logged and the tool keeps running without saving. In the GUI,
double-click a hunt in Processed hunts (or right-click > Show hunt log...) to
see its saved log in its own window, also after a restart; it has Refresh,
Open folder and Save... buttons. Show in log still filters the live Activity
log.

## Field check

Before indexing anything, the tool reads up to 20 result rows of each artifact
and compares their columns with the mapping:

- **Some mapped fields are missing:** a `FIELD MISMATCH` warning, in red,
  lists them, and the rest is exported. The GUI gives the hunt a purple dot;
  hover over it to see the missing fields.
- **None of an artifact's mapped fields is present:** the hunt isn't exported,
  and a `field mismatch` error lists them. `--hunt` exits non-zero; in
  `--watch` it counts as a failed attempt (see `--max-attempts` below).

A field marked `optional: true` is never reported as missing. A null value counts
as present. For a dotted field such as `EventData.User`
only the column (`EventData`) has to exist. Columns the mapping doesn't list
are ignored, and an artifact without results isn't checked.

If a field was renamed in the artifact, correct its name in the mapping. That
applies to new exports: exporting the same hunt again doesn't add the field to
documents already in Elasticsearch, which count as already present. Delete the
hunt's documents (by `velociraptor.hunt_id`) first, then export it again.

## Host details

Each document also gets these fields, when Velociraptor knows them:

| Field | Value |
|---|---|
| `host.ip` | the IP the client last connected to Velociraptor from |
| `host.os.type` | `windows`, `linux` or `macos` |
| `host.os.name` | the OS release, as Velociraptor reports it |
| `velociraptor.flow_id` | the collection (flow) the row came from |

- The IP and OS are read once per hunt, at export time. With DHCP, VPN, NAT or a
  proxy, the IP may not be the one the host had when the event happened.
  A loopback address is left out.
- If a mapping writes to one of these fields itself (`Windows.Sys.Interfaces`
  writes `host.ip`), only the mapping's value is used.
- Existing data streams get the new fields at the next export, without a
  rollover. Documents already exported are not updated.
- If the client list can't be read, the hunt isn't exported; `--watch` retries it.

## Import verification

After indexing each artifact, the tool checks that the import succeeded:

1. Any row Elasticsearch rejected (other than "already present") is a failure.
2. It refreshes the data stream and counts the documents whose
   `velociraptor.hunt_id` is this hunt. The count must reach the number of
   rows sent. Every row has its own document ID: a hash of the row, with
   identical rows (e.g. two equal log lines) numbered `-2`, `-3`, ...

A count that is too high is only a warning (duplicates after a rollover).
Documents exported before `velociraptor.hunt_id` existed are not updated; on
re-export they are accepted as already present, with a warning.

`--hunt` exits non-zero if verification fails. `--watch` retries on later polls;
after `--max-attempts` failures it records the hunt as `failed` under
`failed_hunts` in the state file, with the reason, and stops retrying. After
fixing the cause, stop `--watch`, delete that entry and restart.

An error on one artifact (e.g. Elasticsearch refuses its field types) doesn't
stop the hunt's other artifacts: they are exported, and the hunt then counts as
one failed attempt. Errors that may pass by themselves don't count as attempts
and are retried indefinitely: a server that is unreachable (which also ends the
hunt's export for now), overloaded or timing out, or a missing permission.

If the only problem is rows whose data Elasticsearch refuses (status 400), the
hunt is recorded as `failed` right away: the same rows would be refused again.
All other rows are already indexed. A retry always reads the whole hunt again,
because Velociraptor can't be asked for single rows, but rows already in
Elasticsearch aren't written twice.

The check doesn't compare field values, and can't tell whether Velociraptor
returned every row.

## vopen: OpenSearch and Wazuh

`vopen_cli.py` and `vopen_gui.py` do the same for OpenSearch. They are tested
with the Wazuh 5.0.0 indexer (OpenSearch 3.6.0). Everything in this guide
applies, except:

- **Detection rules** aren't supported: no `--rules-*` flags and no button.
- **The server's options** are called `--indexer-url`, `--indexer-user`,
  `--indexer-password`, `--indexer-verify-certs` / `--indexer-no-verify-certs`,
  `--indexer-ca-file`, `--indexer-timeout` and `--indexer-workers`, and
  `indexer_url` and so on in `vopen.yaml` (see `vopen.example.yaml`).
- **The login** comes from `VELO_OS_USER` and `VELO_OS_PASSWORD`; vopen never
  reads `VELO_ES_*`.

```bash
export VELO_OS_USER=vopen
export VELO_OS_PASSWORD='<password>'
python3 vopen_cli.py --indexer-url https://<wazuh-indexer>:9200 --indexer-ca-file /path/to/root-ca.pem --watch
```

Results land in the same `logs-velociraptor.<artifact>-default` data streams.
To see them in the Wazuh dashboard, create the index pattern
`logs-velociraptor.*` with `@timestamp` as its time field and open Discover.
They don't become Wazuh alerts.

### Files of each tool

Each tool has its own copy of every file it writes, next to the scripts, so a
preset, a device name or a mapping fix made in one doesn't reach the other.

| | VElastic | vopen |
|---|---|---|
| Settings | `velastic.yaml` | `vopen.yaml` |
| Lock | `velastic.lock` | `vopen.lock` |
| Exported hunts | `velastic-state.json` | `vopen-state.json` |
| Schedules and their last runs | `velastic-schedules.yaml`, `velastic-schedule_state.json` | `vopen-schedules.yaml`, `vopen-schedule_state.json` |
| Presets | `velastic-presets.yaml` | `vopen-presets.yaml` |
| Known devices | `velastic-known_devices.yaml` | `vopen-known_devices.yaml` |
| Network map layout | `velastic-network_map_layout.json` | `vopen-network_map_layout.json` |
| Approved accounts | `velastic-account_baseline.json` | `vopen-account_baseline.json` |
| Logs | `logs/` | `vopen-logs/` |
| Mappings | `mappings/elasticsearch/` | `mappings/opensearch/` |
| ECS hints | `ecs_hints.yaml` | `vopen-ecs_hints.yaml` |

Elsewhere this guide gives VElastic's names.

### Running both at once

Both can watch the same Velociraptor server. Each exports every finished hunt
with the prefix and keeps its own record. Keep in mind:

- A schedule present in both schedules files launches its hunt twice.
- Whichever tool stops an answered hunt first, the other sees it as finished.
  Turning auto-stop off in one has no effect while the other has it on.
- After changing a field's type, roll the data stream over in each tool.

### A user for vopen

Don't use `admin`. [`tools/create_vopen_user.py`](../tools/create_vopen_user.py)
creates a limited user; [INSTALL.md](../INSTALL.md) §3.3 has the whole Wazuh
setup. The role allows exporting, not deleting, and nothing outside vopen's
streams. To do it by hand, send these as an administrator, for example in the
dashboard's Dev Tools:

```
PUT _plugins/_security/api/roles/vopen_writer
{
  "cluster_permissions": ["cluster:monitor/main", "indices:data/write/bulk", "indices:admin/index_template/put"],
  "index_permissions": [{
    "index_patterns": ["logs-velociraptor.*", ".ds-logs-velociraptor.*"],
    "allowed_actions": [
      "indices:data/write/*", "indices:data/read/search*", "indices:data/read/count*", "indices:admin/get",
      "indices:admin/exists", "indices:admin/mappings/get", "indices:admin/mapping/put",
      "indices:admin/mapping/auto_put", "indices:admin/auto_create", "indices:admin/create",
      "indices:admin/data_stream/create", "indices:admin/refresh*", "indices:admin/rollover",
      "indices:monitor/stats"]
  }]
}

PUT _plugins/_security/api/internalusers/vopen
{"password": "<password>"}

PUT _plugins/_security/api/rolesmapping/vopen_writer
{"users": ["vopen"]}
```

OpenSearch allows 1,000 shards per node by default. Each exported artifact
uses at least one, and each rollover adds one.

## Flags

| Flag | Default | Meaning |
|---|---|---|
| `--config` | `api_client.yaml` in the repo root (absolute path) | Velociraptor API client config (from `velociraptor config api_client`) |
| `--hunt` | — | Export this one finished hunt ID and exit |
| `--watch` | off | Poll continuously for newly-finished hunts |
| `--no-schedule` | off | With `--watch`: don't launch the hunts in the schedules file |
| `--launch-preset` | — | Launch the [hunt preset](#hunt-presets) with this name, print the hunt's ID and exit |
| `--list-presets` | — | Check the presets file, print each preset and exit |
| `--list-schedules` | — | Check the schedules file, print each schedule's next five runs and exit |
| `--rules-list` | — | Compare the detection rules in Kibana with the repository and exit |
| `--rules-export` | — | Save detection rules from Kibana to the repository and exit |
| `--rule` | all with the prefix | Only this rule, by folder number or name; repeatable |
| `--rules-import` | — | Send detection rules from the repository to Kibana and exit |
| `--rules-match` | — | Only rules whose name matches this regular expression |
| `--rules-overwrite` | off | With `--rules-export` or `--rules-import`: also replace rules that differ |
| `--yes` | off | With `--rules-export` or `--rules-import`: don't ask before writing |
| `--kibana-url` | `/kibana` on the `--es-url` host | Kibana address for the detection rules |
| `--rules-prefix` | `[VElastic]` | Only rules whose name starts with this |
| `--rules-dir` | `detection-rules/` in the repo root | Folder with `confirmed/` and `proposed/` |
| `--schedules-file` | `velastic-schedules.yaml` next to the scripts | Hunts to launch periodically in watch mode |
| `--presets-file` | `velastic-presets.yaml` next to the scripts | Hunt presets |
| `--poll-interval` | `600` | Seconds between the end of one poll and the start of the next in `--watch` mode (polls never overlap) |
| `--hunt-prefix` | `export_` | `--watch` only exports hunts whose description starts with this |
| `--auto-stop` / `--no-auto-stop` | on | `--watch` stops a running hunt once every online client has answered, then exports it |
| `--max-attempts` | `3` | `--watch` stops retrying a hunt after this many failed exports (see [Import verification](#import-verification)) |
| `--mappings-dir` | `mappings/elasticsearch/` next to the scripts | Per-artifact mapping files, `<Artifact.Name>.yaml` |
| `--es-url` | — (required) | Elasticsearch endpoint |
| `--es-user` | `$VELO_ES_USER` | Elasticsearch username |
| `--es-password` | `$VELO_ES_PASSWORD` | Elasticsearch password |
| `--es-verify-certs` / `--es-no-verify-certs` | verify on | TLS cert verification for the ES connection |
| `--es-ca-file` | the usual CAs | CA certificate (PEM) the server's certificate is checked against |
| `--allow-sensitive` / `--no-allow-sensitive` | off | Also export results that hold secrets or personal data (see "Sensitive data" below) |
| `--state-file` | `velastic-state.json` next to the scripts | Where `--watch` mode tracks already-exported hunt IDs |
| `--log-dir` | `logs/` next to the scripts | Where the log is saved: `velastic.log` (rotated, 5 × 5 MB) and `hunts/<hunt ID>.log` |
| `--chunk-size` | `2000` | Rows per Elasticsearch bulk request |
| `--es-workers` | `2` | Bulk requests sent to Elasticsearch at the same time (`1` = one after another) |
| `--es-timeout` | `120` | Seconds to wait for one Elasticsearch request before the client retries it |
| `--velo-timeout` | `21600` (6 h) | Seconds one Velociraptor result query may stay open (it streams while indexing) |

## Large hunts (1M+ rows)

Results are streamed: rows are read from Velociraptor, normalized and sent to
Elasticsearch in chunks of `--chunk-size`, `--es-workers` at a time, as they arrive, so memory stays
around 100–200 MB regardless of hunt size (measured with 1M synthetic Pslist rows: ~135 MB
peak). Progress goes to stdout: one line per batch fetched from Velociraptor
(up to 1,000 rows) and one per chunk indexed (`--chunk-size` rows, with new /
already present / failed counts and the running rows/s).

Slowdowns are absorbed rather than fatal:

- A bulk request that times out or loses its connection is retried by the
  Elasticsearch client (up to 5 times), per chunk.
- Rows rejected with 429 (Elasticsearch overloaded) are re-sent with backoff
  (2 s, 4 s, ... capped at 60 s, 8 retries — about 4 minutes per chunk).
- If a failure outlasts those retries, the export of that hunt stops and
  `--watch` retries it on the next poll, from the start (already-indexed rows
  are skipped/overwritten thanks to the deterministic `_id`).

If Elasticsearch is struggling, set `--es-workers 1`, lower
`--chunk-size` (e.g. `200`) and raise `--es-timeout`. If one artifact of a hunt takes longer than
`--velo-timeout` to export, raise it.

To find the fastest settings for your server, run `tools/bench_es.py` from the
repo root. It indexes real rows of one hunt into temporary `velastic-bench-*`
indices (deleted after each run) with several `--chunk-size` / `--es-workers`
values:

```bash
python3 tools/bench_es.py --hunt H.C1234567 --artifact Windows.System.Pslist
```

## Where results land

Each artifact gets its own **data stream**,
`logs-velociraptor.<artifact-name>-default` (lowercased, dots replaced with
underscores). For example, `Linux.Sys.Pslist` →
`logs-velociraptor.linux_sys_pslist-default`. Because the name starts with
`logs-`, Elastic rules, dashboards and data views that query
`logs-*` see these documents too.

Data streams are append-only, so the tool writes with `create` operations, using
an `_id` built from the row's content. If you export the same hunt again, rows
that are already there are **skipped, not overwritten**. They are reported as
"N already present" in the output, not as errors. One exception: after the
data stream has rolled over to a new backing index, a re-export can create
duplicates.

## Adding a new artifact mapping

Create `mappings/elasticsearch/<Exact.Artifact.Name>.yaml`. The file name, without
extension, must equal the artifact name as it appears in `hunts().Artifacts`,
and must match the `artifact:` key inside the file:

```yaml
# mappings/elasticsearch/Windows.System.Pslist.yaml
artifact: Windows.System.Pslist
fields:
  Pid:         {target: process.pid,          type: long}
  Ppid:        {target: process.parent.pid,   type: long}
  Name:        {target: process.name,         type: keyword}
  CommandLine: {target: process.command_line, type: keyword}
  Exe:         {target: process.executable,   type: keyword}
```

- **Keys under `fields`** are Velociraptor column names. They're case-sensitive,
  so use them exactly as they appear in the hunt results.
- **`target`** is the dotted ECS field the value is written to.
- **`type`** is one of `keyword`, `text`, `ip`, `long`, `double`, `date`,
  `boolean`, `object` (see below). A `date` field accepts ISO-8601 strings and epoch seconds or
  milliseconds. `@timestamp` itself is mapped without the epoch formats,
  because they stop EQL sequences from matching; a number mapped to it is
  converted from epoch seconds on export.
- **`lowercase: true`** (optional, `keyword` and `text` only) indexes the
  value in lower case; for a list, each string in it. Useful for Windows
  names, paths and hashes, which Velociraptor often reports in upper case
  (see `mappings/elasticsearch/Windows.Forensics.Prefetch.yaml`). Only new exports are
  affected; no rollover is needed. In the GUI's mapping editor it's the
  Lowercase column.
- **`optional: true`** (optional, any type) marks a field that results may
  normally not have, so the field check doesn't report it as missing (see
  `UserData` in `mappings/elasticsearch/Windows.EventLogs.Evtx.yaml`). It doesn't change
  what is exported. In the GUI's mapping editor it's the Optional column.
- **Unlisted fields** are not indexed. If a listed field is missing from a
  row, or null, it's left out of that document.
- **Values the type can't hold** never get a row rejected: a dictionary (or a
  list of them) in a `keyword` or `text` field is indexed as its JSON text; an
  empty string or a dictionary in a `long`, `double`, `date`, `ip` or
  `boolean` field is left out, and so is a number too large for a `long`. A `keyword` value longer than 8,191 characters
  is kept in the document but isn't searchable.

**Sensitive data.** Some mappings export secrets or personal data: saved
passwords, SSH private keys, BitLocker recovery passwords, browser cookies,
autofill and card data, clipboard and SMS contents. They are listed, with what
they hold, in `SENSITIVE` in `sensitive.py`. They are
**not exported by default**, because they become searchable by anyone who can
read the data stream. To export them, use `--allow-sensitive`, set
`allow_sensitive: true` in `velastic.yaml`, or tick Settings > Elasticsearch >
Export sensitive data. While it is off:

- A hunt's other results are exported as usual, and a warning names what was
  left out. The hunt counts as exported: to add the sensitive results later,
  turn the option on and export the hunt again.
- `--watch` leaves a hunt with only sensitive results waiting, and exports it
  once the option is on; `--hunt` on one exits with an error.

Launching such a hunt, or exporting its sensitive results, logs a warning
either way.

For artifacts with nested results (see `mappings/elasticsearch/Windows.EventLogs.Evtx.yaml`):

- **Dotted keys** read inside a dictionary column: `System.Provider.Name`
  takes `row["System"]["Provider"]["Name"]`.
- **A list of targets** writes one value to several fields:
  `EventID: {target: [winlog.event_id, event.code], type: keyword}`.
- **`type: object`** copies a whole dictionary, whatever keys it has, and
  indexes every subfield as `keyword`. For example, `EventData` →
  `winlog.event_data.TargetUserName`, `winlog.event_data.LogonType`, … for
  any event ID. A value longer than 1,024 characters is kept in the document
  but isn't searchable. A row whose value isn't a dictionary skips the field.
- **`target: "@timestamp"`** (type `date` only) uses the row's own time as
  the document time. The export time then goes to `event.ingested`. Without
  it, `@timestamp` is the export time, as it is for a row whose time is
  empty, unreadable or unset (`0001-01-01`, epoch 0).
- **Checking:** files are checked when the tool starts. Bad YAML, an unknown
  type, a missing `target`, a duplicate target, or a target that clashes with
  another target or with the base fields (`@timestamp`, `host.id`, `host.name`, `event.dataset`, `velociraptor.hunt_id`) stops the
  tool with an error naming the file. In `--watch` mode, a file that breaks
  later is logged and the previous good mappings stay in use.

Before indexing an artifact, the tool creates or updates a data stream index
template with the same name as the data stream, carrying these types, at
priority 500 so it wins over Elasticsearch's built-in `logs-*-*` template.
**Elasticsearch only applies a template when a new backing index is created.**
After changing a `type`, roll the data stream over to apply it to new
documents. Documents already indexed keep their old types:

    POST logs-velociraptor.linux_sys_pslist-default/_rollover

The template sets no lifecycle (ILM) policy, so the data stream never rolls
over or expires on its own.

### Artifacts with several sources

Some artifacts return several tables, one per named source
(`Windows.Forensics.SRUM` has `Execution Stats`, `Network Usage`, …).
Velociraptor keeps their results per source, so the tool exports them per
source: write **one mapping file per source**, named after Velociraptor's
full name `Artifact/Source`. In the file name, `@` stands for the `/`:

```yaml
# mappings/elasticsearch/Windows.Forensics.SRUM@Network Usage.yaml
artifact: "Windows.Forensics.SRUM/Network Usage"
fields:
  TimeStamp:  {target: "@timestamp",       type: date}
  BytesSent:  {target: srum.bytes_sent,    type: long}
```

- A hunt of `Windows.Forensics.SRUM` exports every source that has a mapping,
  each into its own data stream:
  `logs-velociraptor.windows_forensics_srum_network_usage-default`. Sources
  without a mapping (e.g. `Upload`) are skipped.
- A mapping for the plain artifact name gets no rows for such an artifact:
  map its sources instead. The GUI's mapping editor offers the
  `Artifact/Source` names in **New…**.
- Progress lines, log messages and verification name the source too
  (`H.xxxx/Windows.Forensics.SRUM/Network Usage`). `velastic-state.json` records the
  hunt once all its mapped sources are exported.
- Shipped: the four row sources of `Windows.Forensics.SRUM`. For a custom
  copy of the artifact, copy the files and change the artifact name in the
  file names and the `artifact:` keys.

Run `pytest tests/test_mappings.py -v`, which includes a check that every file
shipped in `mappings/elasticsearch/` is valid. Then export a real hunt and check the
documents in Kibana Discover.
