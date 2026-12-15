# 1. Anti-Forensic Cleanup

| | |
|---|---|
| Status | ✅ Confirmed: created and run in Kibana |
| Kibana rule name | `[VElastic] Anti-Forensic Cleanup` |
| Rule type | EQL sequence |
| Severity (risk score) | Medium (47) |
| MITRE ATT&CK | T1070.004 File Deletion |
| Kibana export | [`rule.ndjson`](rule.ndjson) |

A program file appears on disk, runs, and is deleted again shortly after:
typical of droppers and tools an attacker cleans up after use.

## Query

```eql
sequence by host.name with maxspan=10m
  [any where event.dataset == "velociraptor.windows_forensics_usn" and
     usn.reason in ("FILE_CREATE", "RENAME_NEW_NAME") and
     file.name : ("*.exe", "*.com", "*.scr")]                     by file.name
  [any where event.dataset == "velociraptor.windows_forensics_prefetch"] by process.name
  [any where event.dataset == "velociraptor.windows_forensics_usn" and
     usn.reason == "FILE_DELETE"]                                 by file.name
```

## Running it by hand

In Kibana Dev Tools:

```
GET logs-velociraptor.windows_forensics_*/_eql/search
{ "query": "<the rule above>" }
```

Over all the USN data this can outlast Dev Tools' request timeout. To check
one case, limit the search with a time filter and pin each step to the program
name (`and file.name == "<name>"`, `and process.name == "<name>"`). Write the
filter's times in UTC with a trailing `Z`: Kibana shows local time, and a
wrong offset silently searches an empty window.

```
GET logs-velociraptor.windows_forensics_*/_eql/search
{
  "filter": { "range": { "@timestamp": { "gte": "2026-12-05T19:50:00Z", "lte": "2026-12-05T20:00:00Z" } } },
  "query": """ <the rule, steps pinned to one name> """
}
```

For a longer search, run it asynchronously: add `"wait_for_completion_timeout":
"5s", "keep_on_completion": true` and fetch the result with
`GET _eql/search/<id>`.

## As a scheduled rule

In Elastic Security, a rule only searches documents
whose time falls in its window (interval + additional look-back), and orders
sequence steps by that same time.

Don't use a timestamp override (`event.ingested`) for this sequence. Kibana
then orders the steps by export time, and the exporter writes one artifact
after the other: in the 2026-12-04 test Prefetch was exported at 21:06:29 and
USN at 21:08:06, so the Prefetch step came before the USN create and the rule
never fired, although by `@timestamp` the order was create 20:56:34 → run
20:56:44 → delete 20:56:46. (The override is fine for single-event rules,
which have no order to get wrong.)

Keep `@timestamp` and widen the look-back instead. All events of a match are
within `maxspan` of each other and come from the USN journal, which is only a
few days deep, so they are always recent:

| Setting (Create rule → Event Correlation) | Value |
|---|---|
| Source → Index patterns | `logs-velociraptor.windows_forensics_usn-*`, `logs-velociraptor.windows_forensics_prefetch-*` |
| EQL query | the query above |
| Advanced → Timestamp override | empty |
| Schedule → Runs every / Additional look-back | `1h` / `7d` |

Use index patterns, not a data view: the `velociraptor` data view also matched
leftover `velociraptor-*` indices of the removed light tool, where `host.name`
is `text`, and validation failed. A run in which no Prefetch document falls in
the window may fail with "Unknown column [process.name]"; that is harmless.
Not yet confirmed: that overlapping runs (every hour over 7 days) don't
duplicate alerts.

## Kibana API

The same rule through the Kibana API (`POST /api/detection_engine/rules`,
header `kbn-xsrf: true`):

```json
{
  "type": "eql",
  "language": "eql",
  "name": "[VElastic] Anti-Forensic Cleanup",
  "description": "USN journal create -> Prefetch first run -> USN delete of the same program name on one host.",
  "severity": "medium",
  "risk_score": 47,
  "index": ["logs-velociraptor.windows_forensics_usn-*",
            "logs-velociraptor.windows_forensics_prefetch-*"],
  "query": "sequence by host.name with maxspan=10m [any where event.dataset == \"velociraptor.windows_forensics_usn\" and usn.reason in (\"FILE_CREATE\", \"RENAME_NEW_NAME\") and file.name : (\"*.exe\", \"*.com\", \"*.scr\")] by file.name [any where event.dataset == \"velociraptor.windows_forensics_prefetch\"] by process.name [any where event.dataset == \"velociraptor.windows_forensics_usn\" and usn.reason == \"FILE_DELETE\"] by file.name",
  "interval": "1h",
  "from": "now-7d",
  "enabled": true
}
```

## Data it needs

Hunts of `Windows.Forensics.Usn` and
`Windows.Forensics.Prefetch` on the same hosts, collected close together (the
USN journal is a rolling log, often only a few days deep), exported with the
mappings in `velo_to_so_full/mappings/`. These mapping settings matter:

- Usn `Filename` and Prefetch `Executable` are `lowercase: true`. EQL join keys
  compare case-sensitively, and Prefetch stores names in upper case.
- Usn `Timestamp` and Prefetch `CreationTime` (the program's first run) are
  `@timestamp`. With the export time there, Prefetch events would sort after
  the deletion and the sequence would never match.
- `@timestamp` is mapped as a plain `date`. Before 2026-12-05 the exporter gave
  it the format `strict_date_optional_time||epoch_second||epoch_millis`, and
  with `epoch_second` in it every EQL sequence found nothing, even a trivial
  one, while single-event queries worked (Elasticsearch 9.0.8). That is why
  the rule never fired, although each of its steps did. Check with
  `GET logs-velociraptor.windows_forensics_*/_mapping/field/@timestamp`: there
  must be no `format` line. Data streams created before the fix must be
  deleted (or rolled over after the exporter has updated their template) and
  the hunts re-exported.

## How it differs from the generic version

The generic version uses `file where ... event.action ==
"file_created"` and `process where event.type == "start"`. Our documents have no
`event.category`, `event.action`, `event.type` or `file.extension`, so steps
filter on `event.dataset` and `usn.reason`, match extensions with `:` (a
case-insensitive wildcard), and each step has its own join key, because
Prefetch's `file.name` is the .pf file, not the program.

## Tested (2026-12-05)

On WIN-TESTHOST01, `python-3.12.4-amd64.exe` was
downloaded to Documents, run, and deleted (USN hunt `H.DCA6OH8S3F3N6`).
After the `@timestamp` mapping fix and a re-export, the rule's `_eql/search`
matched (times UTC):

```
19:55:03.890  usn       FILE_CREATE   \\.\C:\Windows\Temp\{AAC88ED0-1530-4B77-8221-…}\.cr\python-3.12.4-amd64.exe
19:55:10.710  prefetch                python-3.12.4-amd64.exe-2312f683.pf
19:55:17.285  usn       FILE_DELETE   \\.\C:\Users\administrator\Documents\python-3.12.4-amd64.exe
```

This also confirms that `==`/`in` on the multi-valued `usn.reason` (e.g.
`[CLOSE, FILE_DELETE]`) matches any element, inside a sequence too.

## Limits

- Only programs that get their own Prefetch file: `.dll`, `.ps1` and `.bat`
  show up as `RUNDLL32.EXE`, `POWERSHELL.EXE`, `CMD.EXE`. For those, use a
  two-step create → delete sequence, or `prefetch.files_accessed` (needs the
  Prefetch hunt with files-accessed collection on).
- Joins on the name only: the steps may come from different copies of the file
  (in the test, create and delete are different paths). Paths can't be joined,
  because Prefetch records `\VOLUME{…}\…` and USN `\\.\C:\…`.
- Only the first run of a program matches: there is one Prefetch document per
  program (and path), timed at its first run.
- Prefetch truncates executable names to 29 characters, so longer names don't
  join.
- Installers and updaters that unpack into `\.cr\` under Temp, run and delete
  themselves (as in the test, Chrome/Edge updates) also match. Candidate
  exclusion for the first step:
  `not file.path : "*\\Windows\\Temp\\*\\.cr\\*"`.
- EQL rules run in Elastic Security's detection engine; Security Onion's own
  Detections module takes Sigma, Suricata and YARA. Check the Security app is
  available in SO's Kibana before relying on it as a scheduled rule.

Back to the [rule index](../../README.md).
