# Field Guide security

Field Guide shows the whole GCP organization in one place: projects, GKE clusters and namespaces, Cloud Run, Cloud
Functions, Cloud SQL, Redis, load balancers, firewall paths and findings. A map that detailed is useful to attackers
as well as to us. This page explains how the app is secured, what it can and cannot do, what it publishes, and which
gaps are still open.

Status as of 2026-11-12: running in **preprod** (`platform-hub`) at
https://field-guide.example.com. Not yet in prod.
Tracking story: [PLAT-101](https://tracker.example.com/browse/PLAT-101).
Confluence copy: [Field Guide: Security](docs/security.md)
(this file is the source of truth; update both together).

## In short

- **Read-only.** Field Guide cannot change anything in GCP or Kubernetes. Its identity holds only viewer roles.
- **Login required.** Every page and data file sits behind Google sign-in (example.com accounts). Nothing is public.
- **Internal network only.** The site is served only through the internal Istio ingress gateway, over HTTPS.
- **No keys.** Both components authenticate with GKE Workload Identity. There are no service-account key files anywhere.
- **No secret values.** The app never publishes secret values or environment-variable values. Service-account
  emails and people's addresses are hashed or masked before anything is written. Secret Manager secret *names* are
  shown (decided 2026-11-13).
- **Hardened runtime.** Non-root containers, read-only root filesystem, all Linux capabilities dropped, seccomp,
  Pod Security "restricted".
- **Open gaps are listed below**, with owners and a plan. The main ones before prod: restrict sign-in to a Google group,
  narrow the collector's org roles to a custom role, and tighten the supply chain.

## How it works

```
                      Cloud Asset Inventory + read-only "describe" calls
                                         │
   ┌─────────────────────────────────────▼───────────────────────────────┐
   │ GKE namespace field-guide (platform-hub)               │
   │                                                                     │
   │  CronJob field-guide-collector  (daily 06:00 ET)                    │
   │     identity: field-guide-collector GSA (org-level viewer roles)    │
   │     writes ─────────────────────────────┐                           │
   │                                         ▼                           │
   │                          GCS bucket (private, no public access)     │
   │                                         │ reads (objectViewer only) │
   │  Deployment field-guide-site            ▼                           │
   │     ┌──────────────┐  127.0.0.1  ┌──────────────┐                   │
   │     │ oauth2-proxy │ ──────────▶ │ footprint    │                   │
   │     │ Google login │             │ serve        │                   │
   │     └──────▲───────┘             └──────────────┘                   │
   └────────────┼────────────────────────────────────────────────────────┘
                │ HTTPS (internal ingress gateway, cert-manager TLS)
          signed-in example.com user on the corporate network
```

Two pieces, one container image:

| Component | What it does | Identity | GCP access |
|---|---|---|---|
| Collector (CronJob) | Once a day, reads the inventory, builds the snapshot, findings and diagrams, writes the site to the bucket | `field-guide-collector` GSA via Workload Identity | Org-level **viewer** roles (below); `storage.objectAdmin` on the site bucket only |
| Site (Deployment) | Serves the pages and JSON from the bucket to signed-in users | `field-guide-site` GSA via Workload Identity | `storage.objectViewer` on the site bucket only |

## What data it handles

**Reads:** resource metadata from Cloud Asset Inventory (names, labels, locations, states, versions, Kubernetes
namespaces and workload names), plus a few describe calls: Cloud Functions config, Redis and Cloud SQL instance
details, Shared VPC firewall rules and GKE node pool network tags.

**Does not read:** application data, databases' contents, logs, metrics, secret values from Secret Manager, or
anything inside a running container. It does not talk to Kubernetes clusters at all; workload information comes
from Cloud Asset Inventory.

**Publishes (to signed-in users):** the inventory, the dependency graph, the architecture diagram, findings
(e.g. end-of-life database versions, functions open to all ingress, firewall rules open to the internet), and
day-over-day changes kept for 400 days. Team contact addresses (distribution lists copied from the Platform Services
communication page) are shown per team; people's names are not, the site links to that page instead.

**Never publishes:**

| Item | How it's handled |
|---|---|
| Secret values / env-var values | Never collected into the snapshot. Function env vars are scanned only for Pub/Sub topic paths; the values are dropped. |
| Secret Manager secret names | Shown (`<project>/<name>`), decided 2026-11-13: the site is behind login and the names help teams find what a function depends on. Hashed from 2026-11-12 to 2026-11-13 (audit S2); older history files keep the hashes. Values are never read. |
| Service-account emails | Reduced to their kind ("default compute SA", "App Engine default SA") or a hash for custom SAs. |
| People's email addresses (namespace owner labels) | First letter only. Team Google group addresses are shown; they are not personal data. |
| IP addresses | Not collected. |

This is done in one place (`src/footprint/redact.py`, applied in `model.py`). Any new field that could carry such
values must go through it. Note: the hashes keep names off the page but are not encryption; someone who already
knows a service-account email can confirm it.

## Who can see it

- **Authentication:** an oauth2-proxy sidecar in the site pod sends every request through Google sign-in. Only
  verified `@example.com` accounts get in. Sessions last 12 hours; cookies are `Secure` and `SameSite=Lax`.
- **No bypass:** the app itself listens only on `127.0.0.1` inside the pod, so the proxy is the only way in, both from
  the ingress gateway and from any other pod in the cluster calling the Service directly.
- **Data requests:** `/data/` returns 401 (not a redirect) once a session expires; the page then says "sign in again".
- **Health check:** `/healthz` is the only unauthenticated path. It returns `ok` and nothing else.
- **Audit trail:** the access log records the signed-in user's email per request (pod logs, shipped to Loki).
- **Not yet:** restriction to a specific Google group. Any example.com account can sign in today. Group checks need
  a Workspace admin to grant Directory API read to the OAuth client (see open items).

OAuth client ID/secret and the cookie secret are in the Kubernetes Secret `field-guide-oauth2-proxy`, created by hand
and never committed to git.

## Network exposure

- Reachable only through the **internal** Istio ingress gateway (`istio=internal-ingressgateway`). There is no
  external load balancer, no public IP, and no route from the internet.
- HTTP redirects to HTTPS. TLS certificate from cert-manager (Let's Encrypt), stored in `istio-system`.
- The namespace is outside the service mesh on purpose (a sidecar would keep the collector Job's pod alive). The
  gateway reaches the site over plain HTTP inside the cluster, which is why the app binds to localhost behind the proxy.

## Identities and permissions

- **Workload Identity only.** No JSON keys exist for either service account. The Kubernetes service-account tokens
  are not mounted into the site pod (`automountServiceAccountToken: false`).
- **Collector org roles (all read-only):** `cloudasset.viewer`, `cloudfunctions.viewer`, `redis.viewer`,
  `cloudsql.viewer`, `compute.networkViewer`, `container.clusterViewer`. None of these can create, change or delete
  resources, and none can read Secret Manager values.
- **Site:** read-only on one bucket. It cannot see the org at all.
- **Separation:** the collector writes, the site reads. Compromising the site gives read access to what is already
  published, nothing more.

## Runtime hardening

Both pods:

- run as a non-root user (UID 10001) with `runAsNonRoot`
- read-only root filesystem (only a small `emptyDir` at `/tmp` is writable)
- `allowPrivilegeEscalation: false`, all capabilities dropped, `seccompProfile: RuntimeDefault`
- namespace enforces Pod Security Standard **restricted**
- memory limits and bounded `/tmp`; the collector Job has a 10-minute deadline and never runs twice at once

The oauth2-proxy image is pinned by version and digest.

## Web app hardening

- Security headers on every page and data response: `Content-Security-Policy` (same-origin only, no framing, no
  forms, no plugins), `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`.
- Fonts are self-hosted; the page makes no third-party requests.
- Path traversal is rejected and there are no directory listings. The Changes tab only fetches paths listed in an
  index the collector wrote.
- Every value placed into the page is HTML-escaped. Idle client connections are timed out so slow clients can't tie
  up the server.

## Storage

The site bucket has public access prevention **enforced**, uniform bucket-level access (no per-object ACLs),
versioning with soft delete, and a 400-day lifecycle on history. Old object versions are deleted after 30 days.

## Data integrity

A run that sees more than 10% fewer clusters, projects or namespaces than the day before is rejected and not
published (a permission problem can return fewer results without an error). Findings that couldn't be re-checked are
carried over and labelled, not reported as resolved. `latest.json` is written last, so viewers never see a half-written
run.

## Code and supply chain

- All changes go through GitHub pull requests on `clearspan-engineering/platform-field-guide`. CI runs tests, renders every
  Kubernetes overlay and fails on unfilled placeholders, and builds the image. CodeQL code scanning is on.
- Dependabot opens weekly updates for Python packages, the base image and GitHub Actions.
- CI has read-only repository permissions and holds no cloud credentials.
- Real org data (`fixtures/`, raw exports) is gitignored and excluded from the image. Tests use placeholders, never
  real secret, service-account or person names.

## Monitoring

Prometheus alerts (Alertmanager) fire when the latest scheduled collector run failed, or when no run has succeeded in
26 hours, and when the site has no available replica. A run with failed lookups shows a "partial data" banner on the site and a warning in the pod log.

## Open items

| # | Gap | Risk | Plan | Needs |
|---|---|---|---|---|
| 1 | Any example.com account can sign in, not just a group | Wider audience than needed for an org-wide map | oauth2-proxy `--google-group` restriction | Workspace admin: Directory API read for the OAuth client |
| 2 | Collector org roles are broader than needed (`cloudasset.viewer` includes IAM policy search and export; `cloudfunctions.viewer` can read plaintext function env vars) | A stolen collector identity reads more than the app uses | One custom org role with only the list/search permissions used | Org admin |
| 3 | Anyone able to create a Job in the `field-guide` namespace (cluster-wide edit) can run as the collector identity | Privilege via the cluster, not the app | Document who holds cluster-wide edit; namespace RBAC; long term, a dedicated project/cluster for the identity pool | Platform team |
| 4 | Base image not pinned by digest; no lock file with hashes; no image or dependency scanning in CI | Unreviewed upstream changes in a build | Pin digest, lock file, `pip-audit` + Trivy in CI | — |
| 5 | CSP allows inline scripts (`'unsafe-inline'`) | CSP gives no XSS backstop (escaping does the work today) | Move inline JS to a file, drop `'unsafe-inline'` | — |
| 6 | No HSTS header | Low (internal hostname, HTTPS redirect at the gateway) | Add HSTS | — |
| 7 | Bucket Data Access audit logs off | No GCP-side record of direct bucket reads | Enable DATA_READ audit logs on the bucket | — |
| 8 | Local raw exports (`--save-raw`, `fixtures/`) keep function env vars in plaintext on the developer's laptop | Laptop exposure | Strip env vars when saving raw exports; re-export fixtures | — |
| 9 | Deployed by hand with `kubectl`; Terraform state not in this repo | Drift, no review trail for infra changes | Move to the platform Terraform / Harness flow | Platform team |

## Questions or concerns

Contact the Platform team (`acme-google-platform-team`) or open an issue on the repository. If you think something
sensitive is shown on the site, tell us and we will remove it first and discuss after.
