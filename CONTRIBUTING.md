# Contributing

The two most common changes are a new **mapping** (to export another
Velociraptor artifact) and a new **detection rule**. Each touches a few files;
the checklists below list them all.

`velo_to_so_full/tests/test_repo_consistency.py` checks most of these steps
(marked ✔ below) and names the file to fix when one is missed. Run the tests
before you commit:

```bash
cd velo_to_so_full && pytest -q
```

CI runs the same tests on every push (GitHub Actions and Azure Pipelines).
GitHub Actions also checks the code style: run `ruff check` in the repo root
(`pip install ruff`; the rules are in `ruff.toml`).

---

## Adding a mapping

1. **The mapping file**: `velo_to_so_full/mappings/elasticsearch/<Artifact.Name>.yaml`
   - ✔ Put a copy in `velo_to_so_full/mappings/opensearch/` too: that is where
     vopen reads it. The same goes for later fixes.
   - For one source of a multi-source artifact:
     `<Artifact.Name>@<Source Name>.yaml` (e.g. `Windows.Forensics.SRUM@Network Usage.yaml`).
   - Start from `Windows.System.Pslist.yaml`, or use the GUI's mapping
     editor. Field syntax: [velo_to_so_full/USAGE.md](velo_to_so_full/USAGE.md).
   - For use in EQL sequences, send the event's own time to `"@timestamp"`,
     and set `lowercase: true` on fields used as join keys (see the
     [rule conventions](detection-rules/README.md#conventions-for-every-rule)).
   - Set `optional: true` on a field the results may normally not have, so the
     field check doesn't warn about it.
   - ✔ The file loads and validates (`test_shipped_mappings_dir_is_valid`).
   - If the artifact has a field name that always means the same ECS field,
     add it to `velo_to_so_full/ecs_hints.yaml` (or the GUI's ECS hints...), so
     the editor suggests it next time. ✔ The file is valid.
2. ✔ **README.md**: add the artifact to **Supported artifacts** (for a
   multi-source artifact, the source name too).
3. **A custom artifact** (name starts with `Custom.`), also:
   - ✔ `custom-velo-hunts/<Artifact.Name>/<Artifact.Name>.yaml`, with
     `name: <Artifact.Name>` inside;
   - ✔ `custom-velo-hunts/<Artifact.Name>/README.md`: what it collects, its
     parameters, where it came from (credit the original author), its
     mapping, and the rules that use it;
   - ✔ a row in [custom-velo-hunts/README.md](custom-velo-hunts/README.md);
   - credit an adapted artifact's author in [NOTICE](NOTICE) as well.
4. **Rules that waited for this mapping**: update their "Fields to confirm"
   and "Hunts" in each rule's README.
5. Changing a field's `type` in an existing mapping: the data stream needs a
   `POST <data-stream>/_rollover` before the new type applies, on each server.
6. **Secrets or personal data** (passwords, keys, cookies, payment or
   message contents): add the mapping name and what it holds to `SENSITIVE`
   in `velo_to_so_full/sensitive.py`, so it is only exported with
   `allow_sensitive` on (✔ `test_every_sensitive_name_is_a_mapping` checks the names).

## Adding a detection rule

1. **Pick the next free number.** Numbers are never reused, even when a rule
   is deleted. ✔ Folder names are `NN-short-name` (lower case, hyphens) and
   numbers are unique.
2. **Create `detection-rules/proposed/NN-short-name/README.md`** from the
   template below. ✔ It starts with `# NN. <Name>`, and its Status row matches
   its folder.
   - **The name is short and to the point** (2–5 words, e.g. `Anti-Forensic
     Cleanup`, `LSASS Dump`); the description explains the rest.
   - ✔ The **Kibana rule name** row is `[VElastic] <Name>`, exactly, and the
     rule is created in Kibana under that name.
3. ✔ **Add a row to [detection-rules/README.md](detection-rules/README.md)**
   (link text = the name) under **Proposed rules**, in the group that fits (existing mappings,
   unmapped hunts, or a campaign such as NemesIIS).
4. **Missing data?** If the rule needs a new mapping or custom artifact, add
   it (see above) or list the fields under "Fields to confirm".

### Promoting a rule to confirmed

Once it has run in Kibana and fired on test data:

1. `git mv detection-rules/proposed/NN-name detection-rules/confirmed/NN-name`
2. Save it as `confirmed/NN-name/rule.ndjson` with
   `python3 velastic_cli.py --rules-export`
   ([how](velo_to_so_full/USAGE.md#detection-rules-copy-them-from-kibana)).
   Then remove host names, IP addresses and user names from the query. ✔ The
   file has the README's rule name and only the fields that the export writes.
3. ✔ In its README, set the Status row to `✅ Confirmed: created and run in
   Kibana`, link `rule.ndjson`, and add a **Tested** section (date, what was
   run, what matched).
4. ✔ Move its row in detection-rules/README.md from **Proposed rules** to
   **Confirmed rules**, with its severity.

### Rule README template

```markdown
# NN. <Short name>

| | |
|---|---|
| Status | 🧪 Proposed: not yet run on real data |
| Kibana rule name | `[VElastic] <Short name>` |
| Rule type | EQL sequence / Custom query (KQL) / ES\|QL / Threshold |
| Severity (risk score) | Medium (47) |
| MITRE ATT&CK | T1234.001 <Technique name> |
| Hunts | `<Artifact.Name>`, ... |
| Kibana export | none yet (added when the rule is confirmed) |

<What it detects and why it matters, in two or three sentences.>

## Query

<The query, in a fenced code block tagged eql, kql or esql.>

## Data it needs

<Hunts, mapping settings that matter (@timestamp, lowercase join keys).>

## Notes

- <False positives, tuning, limits.>

Back to the [rule index](../../README.md).
```

---

## Everything else

- Keep `README.md`, `INSTALL.md` and `velo_to_so_full/USAGE.md` in step with
  user-visible changes (flags, options, setup steps).
- ✔ Relative links in every Markdown file must resolve.
- Never commit `api_client.yaml`, `velastic.yaml`, `vopen.yaml`, a `*-state.json` or anything
  with real host names, IP addresses, user names or keys. The `*.example.yaml`
  files show the layouts with placeholders.
- Import server calls from `backend.py`, never from `es_index.py` or
  `os_index.py`. A launcher calls `product.select()` before any other import.
- After changing `os_index.py`, `bulk_index.py` or the index templates, run
  `tests/test_os_live.py` against a throwaway OpenSearch (its docstring names
  the variables to set; without them it is skipped).
- New Python files start with:

  ```python
  # Copyright 2026 Roman Nester
  # SPDX-License-Identifier: Apache-2.0
  ```
