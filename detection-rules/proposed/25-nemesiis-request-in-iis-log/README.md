# 25. Possible NemesIIS Attack

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] Possible NemesIIS Attack` |
| Rule type | ES|QL |
| Severity (risk score) | Medium (47) |
| MITRE ATT&CK | T1190 Exploit Public-Facing Application |
| Hunts | `Custom.Velastic.Applications.IISLogs` (see [rule 21](../../proposed/21-nemesiis-request-then-shell/)). |
| Kibana export | [`rule.ndjson`](rule.ndjson), written by hand, not yet run on real data |
| Schedule | every `1h`, look-back `7d` |

Step 1 of [rule 21](../../proposed/21-nemesiis-request-then-shell/) on its own, as an **ES|QL rule**: it fires on every request
shaped like the exploit, including scans and attempts that failed, whatever
status IIS returned. Severity medium, risk 47.

## Query

```esql
FROM logs-velociraptor.custom_velastic_applications_iislogs-*
     METADATA _id, _index, _version
| EVAL u = TO_LOWER(url.original)
| WHERE LENGTH(url.original) > 259 AND (
    u LIKE "*/.../*" OR u LIKE "*/(x(*" OR url.path LIKE "*.."
    OR u LIKE "*%u201c*" OR u LIKE "*%u201d*"
    OR u LIKE "*%u2028*" OR u LIKE "*%u2029*"
    OR u LIKE "*%e2%80%9c*" OR u LIKE "*%e2%80%9d*"
    OR u LIKE "*%e2%80%a8*" OR u LIKE "*%e2%80%a9*"
    OR u LIKE "*“*" OR u LIKE "*”*"
    OR LOCATE(u, FROM_BASE64("4oCo")) > 0  // U+2028
    OR LOCATE(u, FROM_BASE64("4oCp")) > 0) // U+2029
| KEEP @timestamp, host.name, source.ip, url.original,
       http.response.status_code, _id, _index, _version
```

## Why ES|QL, not KQL

KQL can match the patterns with wildcards but has no
way to measure a string, and the length check (over 259 characters) is what
keeps ordinary URLs with `..` or quotes out. ES|QL has `LENGTH()`.

## Notes

- `LIKE` is case-sensitive, and IIS logs the URL in the client's case, so the
  patterns run on `TO_LOWER(url.original)` (`%U201C` and `/(X(` match too).
- ES|QL strings have no `\u` escape (`"\u2028"` is a parse error), and a
  pasted U+2028 is invisible. The query builds U+2028/U+2029 from their UTF-8
  bytes: `FROM_BASE64("4oCo")` and `FROM_BASE64("4oCp")`.
- `METADATA _id, _index, _version` and `_id` in `KEEP` let Kibana's ES|QL rule
  recognise a document it already alerted on (a non-aggregating query
  without `_id` alerts again on every run).
- `@timestamp` is the request's start time (see [rule 21](../../proposed/21-nemesiis-request-then-shell/)), so the look-back
  must reach as far back as the hunted IIS logs.
- **Checked 2026-12-13** on Elasticsearch 9.2.0 (local Docker, ten sample
  rows with the mapping's field types): all seven attack-shaped URLs matched
  (`/.../`, `/(X(`, stem ending `..`, `%U201C`, `%E2%80%A8`, a literal `”`,
  a literal U+2028); the three normal ones (a short `/.../`, a long clean URL,
  a long URL with `../`) did not. Not yet run on real IIS logs or against the
  public PoC; the same caveat as [rule 21](../../proposed/21-nemesiis-request-then-shell/) about how IIS logs the Unicode
  characters applies.

Back to the [rule index](../../README.md).
