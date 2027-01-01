# Namespace Ownership & Team Attribution

Field Guide resolves ownership for every non-system Kubernetes namespace and GCP project in this order:

1. **Namespace `owner` label** matching `teams.owner_pattern` in `config/overrides.yaml` (e.g. `acme-google-<team>-admin_at_example.com` or `-developers_at_example.com`). This is the recommended source of truth.
2. **Namespace `team` label** (`teams.team_label`) when no `owner` group is present.
3. **Static overrides** (`teams.namespaces` / `teams.domains`) in `config/overrides.yaml`.

Because Kubernetes label values cannot contain `@`, group addresses are encoded with `_at_` (for example, `acme-google-platform-team_at_example.com`).

## Generating an Ownership Report

Run the built-in ownership report generator against your latest snapshot to list every team, its distribution list, and any namespaces missing a proper `owner` label:

```bash
footprint ownership --snapshot out/site/data/latest.json --out docs/ownership-report.md
```

Keep generated organization reports out of public version control (add them to `.gitignore` if your repository is open-source).
