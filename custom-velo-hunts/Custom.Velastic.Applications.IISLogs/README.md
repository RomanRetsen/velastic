# Custom.Velastic.Applications.IISLogs

Reads IIS W3C log files on Windows hosts and returns one row per request,
parsed with Grok. Based on `Custom.Applications.IISLogs.v2` (Matt Green,
updated by Stephan Mikiss), changed for the NemesIIS rules:

- parses **every** line by default (`SearchRegex` `.`), because the exploit is
  an ordinary GET;
- uses `NOTSPACE` instead of `URIPATH`/`IPORHOST`, which dropped exactly the
  lines with odd characters that the exploit produces;
- adds `StartTime` (logged time minus `time-taken`): IIS logs the request's
  **end**, and the injected code runs during the request, so a sequence needs
  the start;
- adds `Uri` (stem `?` query) so the URL length can be checked on one field.

Only the default W3C field set is parsed (`date time s-ip cs-method
cs-uri-stem cs-uri-query s-port cs-username c-ip cs(User-Agent) cs(Referer)
sc-status sc-substatus sc-win32-status time-taken`). Lines from logs with
another `#Fields` layout are dropped.

| Parameter | Default | Meaning |
|---|---|---|
| `IISLogFiles` | see the YAML | Glob of log files |
| `MoreRecentThan` | empty | Only files modified after this time |
| `SearchRegex` | `.` | Keep lines matching this |
| `WhitelistRegex` | empty | Drop lines matching this |

**Mapping:** [`velo_to_so_full/mappings/elasticsearch/Custom.Velastic.Applications.IISLogs.yaml`](../../velo_to_so_full/mappings/elasticsearch/Custom.Velastic.Applications.IISLogs.yaml)
(data stream `logs-velociraptor.custom_velastic_applications_iislogs-default`).

**Used by:** rules [21](../../detection-rules/proposed/21-nemesiis-request-then-shell/)
and [25](../../detection-rules/proposed/25-nemesiis-request-in-iis-log/).
