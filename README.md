<p align="center">
  <img src="src/footprint/web/logo.svg" alt="" width="84">
</p>

<h1 align="center">Field Guide</h1>

<p align="center">
  A daily, interactive map of your GCP organization: what runs where, who owns it, how prod is wired,<br>
  what needs attention, and what changed since yesterday.
</p>

<p align="center">
  <a href="https://github.com/clearspan-engineering/platform-field-guide/actions/workflows/ci.yml"><img src="https://github.com/clearspan-engineering/platform-field-guide/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="License: Apache-2.0"></a>
  <img src="https://img.shields.io/badge/python-3.15-3776ab" alt="Python 3.15">
  <img src="https://img.shields.io/badge/runs%20on-GKE-4285f4" alt="Runs on GKE">
</p>

<p align="center">
  <a href="docs/architecture.md">Architecture</a> ·
  <a href="docs/code-flow.md">Code flow</a> ·
  <a href="docs/snapshot-schema.md">Snapshot schema</a> ·
  <a href="docs/security.md">Security</a> ·
  <a href="docs/ownership.md">Ownership</a> ·
  <a href="SECURITY.md">Security Policy</a>
</p>

---

## What it shows

Once a day a collector reads the whole org through Cloud Asset Inventory and a few describe APIs, and writes a static site to a bucket. The site has one tab per question:

| Tab | Answers |
|---|---|
| **Overview** | How healthy is the estate? Open findings, trends, findings by team and type, prod posture |
| **By app** | Where does each app run: cluster › namespace, plus its Functions, Run, SQL, Redis, Spanner, Composer |
| **Teams** | What does each owner group own, what does it depend on, what's wrong with it |
| **Topology** | Which namespaces run on which clusters, and which projects they talk to |
| **Architecture** | A Google Cloud-style diagram of prod: edge (CDN/WAF, Apigee), Shared VPC, clusters, PSC, VPN |
| **Shared** | Shared tooling per cluster (mesh, log shippers, …), versions, drift, tenants |
| **Blast radius** | If this breaks, what certainly breaks with it (config facts) and what possibly does (inferred) |
| **Inventory** | Every resource, filterable |
| **Changes** | What changed since the previous run, or over the last 7 / 30 days |

Click any box, namespace, link or row on Architecture, Topology, Blast radius, Inventory or Changes (and resource chips on By app and Teams) to open a details panel: what it is, who owns it, its findings and recent changes, and *why* a link is drawn (config fact or inferred from names). The panel's state is in the URL, so you can share it.

Rules that need human knowledge (which namespaces belong to which app, what counts as a sandbox, third-party PSC targets, accepted findings) live in one file: [`config/overrides.yaml`](config/overrides.yaml).

## How it fits together

**System context** (C4 level 1): who uses Field Guide and what it talks to.

```mermaid
flowchart TB
  eng(["<b>Engineer / manager</b><br/><i>[Person]</i><br/>example.com Google account"])
  fg["<b>Field Guide</b><br/><i>[Software system]</i><br/>Daily map of the GCP org: inventory, ownership,<br/>wiring, findings, changes"]
  gcp["<b>Google Cloud org</b><br/><i>[External system]</i><br/>Cloud Asset Inventory + describe APIs"]
  google["<b>Google sign-in</b><br/><i>[External system]</i><br/>OAuth 2.0 / OpenID Connect"]
  eng -- "Reads<br/><i>HTTPS, internal gateway</i>" --> fg
  fg -- "Reads inventory daily<br/><i>Workload Identity, read-only</i>" --> gcp
  fg -- "Signs users in<br/><i>OAuth 2.0</i>" --> google
  classDef person fill:#08427b,stroke:#052e56,color:#ffffff
  classDef system fill:#1168bd,stroke:#0b4884,color:#ffffff
  classDef container fill:#438dd5,stroke:#2e6295,color:#ffffff
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#0b2a4a
  classDef external fill:#8a8a8a,stroke:#6b6b6b,color:#ffffff
  class eng person
  class fg system
  class gcp,google external
```

**Containers** (C4 level 2): one image, two workloads, one bucket.

```mermaid
flowchart TB
  eng(["<b>Engineer / manager</b><br/><i>[Person]</i>"])
  subgraph gke["namespace field-guide"]
    direction TB
    proxy["<b>oauth2-proxy</b><br/><i>[Container: Go sidecar]</i><br/>Google sign-in, example.com only"]
    site["<b>Site</b><br/><i>[Container: footprint serve]</i><br/>Serves the bucket from memory"]
    job["<b>Collector</b><br/><i>[Container: CronJob 06:00 ET]</i><br/>collect → normalize → findings<br/>→ diff → render"]
  end
  bucket[("<b>Site bucket</b><br/><i>[Container: Cloud Storage]</i><br/>Pages, snapshots, history,<br/>diffs, trend")]
  gcp["<b>Google Cloud org</b><br/><i>[External system]</i><br/>CAI + describe APIs"]
  eng -- "HTTPS<br/><i>internal Istio gateway</i>" --> proxy
  proxy -- "HTTP<br/><i>127.0.0.1</i>" --> site
  site -- "Reads" --> bucket
  job -- "Writes" --> bucket
  job -- "Reads" --> gcp
  classDef person fill:#08427b,stroke:#052e56,color:#ffffff
  classDef system fill:#1168bd,stroke:#0b4884,color:#ffffff
  classDef container fill:#438dd5,stroke:#2e6295,color:#ffffff
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#0b2a4a
  classDef external fill:#8a8a8a,stroke:#6b6b6b,color:#ffffff
  class eng person
  class proxy,site,job container
  class bucket container
  class gcp external
  style gke fill:none,stroke:#7a8a99,stroke-dasharray:6 4,color:#5a6b78
```

More detail, including components, deployment, security and reliability, is in [docs/architecture.md](docs/architecture.md). The path a run and a page request take through the code is in [docs/code-flow.md](docs/code-flow.md).

## Quick start

No GCP access needed: the fixtures are a saved export of the org.

```bash
make venv          # .venv on python3.15 with all extras
make test          # pytest
make run-fixtures  # build out/site from fixtures/2026-11-06
make serve         # http://localhost:8080
make demo-diff     # optional: fake "tomorrow" so the Changes tab has content
```

> `fixtures/` holds real org data and is gitignored. Without it, `make test` skips the one real-data test and everything else still runs.

Against live GCP, with your own credentials:

```bash
gcloud auth application-default login
make run-live      # also saves the raw export to out/raw/<date>/ (reusable as a fixture)
make serve
```

`--no-details` skips the per-project describe calls if you only have Cloud Asset Viewer.

In the container (the same image runs the collector and the site in GKE):

```bash
make docker-run-fixtures   # build, run the job on fixtures, serve on :8080
make docker-run-live       # mounts your ADC file into the container
```

## Changing what it shows

| Want to… | Edit in [`config/overrides.yaml`](config/overrides.yaml) |
|---|---|
| Put a namespace or project under a different app | `domains[].namespaces` / `projects` / `labels` |
| Mark something as a POC / sandbox | `environments.sandbox_patterns` / `sandbox_projects` |
| Add a third-party PSC target | `externals` |
| Add a note to a project box | `notes` |
| Stop drawing guessed arrows to a project | `diagram.unlinked_projects` |
| Turn a findings rule off, change its severity, or accept a finding | `findings.rules` / `findings.ignore` |

A bad policy entry (unknown rule, missing reason) fails the run rather than being ignored.

## Deploy

Everything runs in GKE behind Google sign-in via `oauth2-proxy` (replace `field-guide.example.com` in the overlay with your internal host).

1. **GCP side:** [`terraform/`](terraform/) creates the site bucket, the collector and site Google service accounts, and their Workload Identity bindings. The collector's org-level read roles need an org admin. Run it through the platform Terraform/Harness flow.
2. **Image:** build for `linux/amd64` and push to `us-docker.pkg.dev/my-platform-project/platform-artifact-registry/field-guide`, tagged `<date>-<git sha>`. Set `newTag` in the overlay.
3. **Cluster:** apply [`deploy/k8s/overlays/dev`](deploy/k8s/overlays/dev/kustomization.yaml) (kustomize). It brings the namespace, CronJob, site Deployment with its oauth2-proxy sidecar, a Gateway on the internal Istio ingress, a cert-manager Certificate, and Prometheus alerts.
4. **Login secret:** create Secret `field-guide-oauth2-proxy` (`client-id`, `client-secret`, `cookie-secret`) first; the OAuth client needs `https://<host>/oauth2/callback` as a redirect URI.
5. **First run:** `kubectl -n field-guide create job --from=cronjob/field-guide-collector manual-1`.

```bash
TAG=$(date +%Y%m%d)-$(git rev-parse --short=7 HEAD)
IMG=us-docker.pkg.dev/my-platform-project/platform-artifact-registry/field-guide
docker build --platform linux/amd64 -t $IMG:$TAG . && docker push $IMG:$TAG
kubectl kustomize deploy/k8s/overlays/dev | kubectl apply -f -
```

## Repository map

```
config/overrides.yaml   all hand-kept knowledge (apps, environments, externals, findings policy)
src/footprint/          the Python package and CLI (`footprint run | collect | render | serve`)
src/footprint/web/      the two pages (index.html, architecture.html), the shared details panel (panel.js/.css), icons, fonts
deploy/k8s/             kustomize base + overlays: CronJob, site, routing, cert, alerts
terraform/              bucket, service accounts, Workload Identity bindings
docs/                   architecture, code flow, snapshot schema, security, ownership (generated)
tests/                  pytest; fixtures/ (real data) is optional and gitignored
```

## License

Apache License 2.0 — see [LICENSE](LICENSE).

---

### Maintained by [Clearspan Engineering](https://clearspanengineering.com)

Free to self-host under Apache License 2.0 with zero vendor lock-in. Need org-wide GCP Cloud Asset Inventory mapping, architecture governance, or ongoing platform stewardship? Contact James Greene at [james.greene@clearspanengineering.com](mailto:james.greene@clearspanengineering.com).
