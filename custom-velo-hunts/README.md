# Custom Velociraptor artifacts

Artifacts written or adapted for the detection rules in
[`detection-rules/`](../detection-rules/) or for the VElastic GUI. Each folder holds the artifact
YAML and a README that says what it collects and which rules and mapping use
it.

| Artifact | Used by | Mapping |
|---|---|---|
| [Custom.Velastic.Applications.IISLogs](Custom.Velastic.Applications.IISLogs/) | Rules [21](../detection-rules/proposed/21-nemesiis-request-then-shell/), [25](../detection-rules/proposed/25-nemesiis-request-in-iis-log/) | [yes](../velo_to_so_full/mappings/Custom.Velastic.Applications.IISLogs.yaml) |
| [Custom.Velastic.Accounts.LogonSummary](Custom.Velastic.Accounts.LogonSummary/) | [Accounts window](../velo_to_so_full/USAGE.md#accounts) of the GUI | none, not exported |

To install one: Velociraptor GUI → View Artifacts → Add an Artifact (or
Upload Artifact Pack), paste or upload the YAML. To export its hunts, the
artifact also needs a mapping file in
[`velo_to_so_full/mappings/`](../velo_to_so_full/mappings/).
