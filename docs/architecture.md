# Field Guide architecture

How Field Guide is built and deployed, and why. For the path a run and a page request take through the code, see [code-flow.md](code-flow.md). For the snapshot format, see [snapshot-schema.md](snapshot-schema.md).

**Contents:** [Goals](#goals-and-constraints) · [C4 context](#c4-level-1-system-context) · [C4 containers](#c4-level-2-containers) · [C4 components](#c4-level-3-components) · [Deployment](#deployment) · [Data and storage](#data-and-storage) · [Security](#security) · [Reliability](#reliability) · [Performance](#performance) · [Observability](#observability) · [Decisions](#key-decisions) · [Open items](#open-items)

## Goals and constraints

- **One daily picture of the whole org**, read-only, for engineers and managers: where apps run, who owns them, how prod is wired, what needs attention, what changed.
- **No agents, no cluster access.** Everything comes from Cloud Asset Inventory (CAI) plus a handful of describe APIs. Kubernetes objects (namespaces, Deployments, StatefulSets, DaemonSets) are read through CAI too, so the collector never talks to a cluster.
- **Facts vs guesses stay visible.** Edges read from configuration (forwarding rules, VPC connector, PSC, SQL replica, secret refs) are solid; edges inferred from names are dashed. Blast radius only calls an impact *certain* through config edges.
- **Hand-kept knowledge lives in one file**, `config/overrides.yaml`. Environment and app decisions happen in Python (`model.py`), never in the page.
- **Cheap to run.** One container image, a CronJob that runs for under a minute, a small web server, one bucket. No database.

## C4 level 1: system context

```mermaid
flowchart TB
  eng(["<b>Engineer / manager</b><br/><i>[Person]</i><br/>example.com Google account"])
  fg["<b>Field Guide</b><br/><i>[Software system]</i><br/>Daily map of the GCP org"]
  gcp["<b>Google Cloud org</b><br/><i>[External system]</i><br/>CAI + Functions, Redis, Cloud SQL,<br/>Compute, GKE APIs"]
  google["<b>Google sign-in</b><br/><i>[External system]</i><br/>OAuth 2.0 / OIDC"]
  prom["<b>Prometheus / Alertmanager</b><br/><i>[External system]</i><br/>In-cluster monitoring"]
  eng -- "Reads the site<br/><i>HTTPS</i>" --> fg
  fg -- "Reads inventory once a day<br/><i>Workload Identity</i>" --> gcp
  fg -- "Signs users in" --> google
  prom -- "Watches Job / Deployment state<br/><i>kube-state-metrics</i>" --> fg
  classDef person fill:#08427b,stroke:#052e56,color:#ffffff
  classDef system fill:#1168bd,stroke:#0b4884,color:#ffffff
  classDef container fill:#438dd5,stroke:#2e6295,color:#ffffff
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#0b2a4a
  classDef external fill:#8a8a8a,stroke:#6b6b6b,color:#ffffff
  class eng person
  class fg system
  class gcp,google,prom external
```

## C4 level 2: containers

```mermaid
flowchart TB
  eng(["<b>Engineer / manager</b><br/><i>[Person]</i>"])
  subgraph ns["namespace field-guide (GKE)"]
    direction TB
    gw["<b>Gateway + VirtualService</b><br/><i>[Container: Istio internal ingress]</i><br/>TLS, field-guide.example.com"]
    proxy["<b>oauth2-proxy</b><br/><i>[Container: Go, sidecar]</i><br/>Google sign-in, example.com accounts"]
    site["<b>Site</b><br/><i>[Container: Python · footprint serve]</i><br/>Serves the bucket from an in-memory cache"]
    job["<b>Collector</b><br/><i>[Container: Python · footprint run]</i><br/>CronJob 06:00 ET: collect, normalize,<br/>findings, diff, render"]
  end
  bucket[("<b>Site bucket</b><br/><i>[Container: Cloud Storage]</i><br/>Pages, latest + history snapshots,<br/>diffs, trend")]
  gcp["<b>Google Cloud org</b><br/><i>[External system]</i><br/>CAI + describe APIs"]
  google["<b>Google sign-in</b><br/><i>[External system]</i>"]
  eng -- "HTTPS" --> gw
  gw -- "HTTP :4180" --> proxy
  proxy -- "OAuth 2.0" --> google
  proxy -- "HTTP 127.0.0.1:8080" --> site
  site -- "Reads<br/><i>GSA field-guide-site</i>" --> bucket
  job -- "Writes" --> bucket
  job -- "Reads<br/><i>GSA field-guide-collector</i>" --> gcp
  classDef person fill:#08427b,stroke:#052e56,color:#ffffff
  classDef system fill:#1168bd,stroke:#0b4884,color:#ffffff
  classDef container fill:#438dd5,stroke:#2e6295,color:#ffffff
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#0b2a4a
  classDef external fill:#8a8a8a,stroke:#6b6b6b,color:#ffffff
  class eng person
  class gw,proxy,site,job,bucket container
  class gcp,google external
  style ns fill:none,stroke:#7a8a99,stroke-dasharray:6 4,color:#5a6b78
```

| Container | Image / runtime | Identity | Notes |
|---|---|---|---|
| Collector | `field-guide` image, `footprint run --dest gs://…` | KSA `field-guide` → GSA `field-guide-collector` | CronJob, 06:00 America/New_York; one run takes ~30 s; Job deadline 10 min |
| Site | same image, `footprint serve --root gs://… --host 127.0.0.1` | KSA `field-guide-site` → GSA `field-guide-site` | Listens on localhost only; reachable solely through the proxy |
| oauth2-proxy | `quay.io/oauth2-proxy/oauth2-proxy` (pinned digest) | n/a | Sidecar in the site pod; `/healthz` skips auth; `/data/` gets 401 instead of a redirect |
| Gateway | Istio `Gateway` + `VirtualService` + `DestinationRule` | n/a | Internal ingress only; HTTP → HTTPS redirect; cert from cert-manager (`letsencrypt-prod`, DNS01) |
| Bucket | Cloud Storage | n/a | Uniform access, public access prevention, versioning (30-day noncurrent), 400-day history |

## C4 level 3: components

### Collector (`footprint run`)

```mermaid
flowchart LR
  subgraph run["Container: Collector · footprint run"]
    direction LR
    cli["<b>cli.py</b><br/><i>[Component]</i><br/>Entry point, exit codes,<br/>run summary"]
    pipe["<b>pipeline.py</b><br/><i>[Component]</i><br/>Orders the run; drop gate;<br/>baseline; write order"]
    col["<b>collect.py</b><br/><i>[Component]</i><br/>CAI searches, describe calls,<br/>timeouts + retries"]
    model["<b>model.py</b><br/><i>[Component]</i><br/>Raw → snapshot: env, app,<br/>team, ingress"]
    rules["<b>rules.py</b><br/><i>[Component]</i><br/>config/overrides.yaml"]
    red["<b>redact.py</b><br/><i>[Component]</i><br/>No SA emails or people"]
    fnd["<b>findings.py</b><br/><i>[Component]</i><br/>Rules, carry-over, posture"]
    gph["<b>graph.py</b><br/><i>[Component]</i><br/>Dependency graph"]
    diff["<b>diff.py</b><br/><i>[Component]</i><br/>Snapshot vs snapshot"]
    arch["<b>arch.py</b><br/><i>[Component]</i><br/>Prod architecture SVG"]
    store["<b>store.py</b><br/><i>[Component]</i><br/>Local dir or gs://"]
  end
  gcp["<b>Google Cloud org</b><br/><i>[External system]</i>"]
  bucket[("<b>Site bucket</b><br/><i>[Container: Cloud Storage]</i>")]
  cli --> pipe
  pipe -- "collect_raw" --> col
  col -- "Reads" --> gcp
  pipe -- "normalize" --> model
  model --> rules
  model --> red
  model -- "build, posture" --> fnd
  model -- "build" --> gph
  pipe -- "diff, windows" --> diff
  pipe -- "build_svg" --> arch
  pipe -- "write" --> store
  store -- "Writes" --> bucket
  classDef person fill:#08427b,stroke:#052e56,color:#ffffff
  classDef system fill:#1168bd,stroke:#0b4884,color:#ffffff
  classDef container fill:#438dd5,stroke:#2e6295,color:#ffffff
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#0b2a4a
  classDef external fill:#8a8a8a,stroke:#6b6b6b,color:#ffffff
  class cli,pipe,col,model,rules,red,fnd,gph,diff,arch,store component
  class gcp external
  class bucket container
  style run fill:none,stroke:#7a8a99,stroke-dasharray:6 4,color:#5a6b78
```

### Site (`footprint serve`) and the pages

```mermaid
flowchart LR
  eng(["<b>Browser</b><br/><i>[Person]</i>"])
  subgraph pod["Container: Site pod"]
    direction LR
    proxy["<b>oauth2-proxy</b><br/><i>[Component: sidecar]</i><br/>Session cookie, Google sign-in"]
    handler["<b>_GcsHandler</b><br/><i>[Component: cli.py]</i><br/>Path checks, gzip, ETag/304,<br/>security headers, access log"]
    cache["<b>BlobCache</b><br/><i>[Component: servecache.py]</i><br/>Objects + gzip in memory;<br/>re-checked every 60 s"]
  end
  bucket[("<b>Site bucket</b><br/><i>[Container: Cloud Storage]</i>")]
  subgraph page["In the browser"]
    direction TB
    index["<b>index.html</b><br/><i>[Component: vanilla JS + CSS]</i><br/>Nine tabs, charts"]
    archp["<b>architecture.html</b><br/><i>[Component]</i><br/>Full-page prod diagram"]
  end
  eng -- "HTTPS via gateway" --> proxy
  proxy -- "HTTP + X-Forwarded-Email" --> handler
  handler -- "get(path)" --> cache
  cache -- "metadata check;<br/>download on change" --> bucket
  eng --- page
  index -. "fetch data/*.json" .-> proxy
  classDef person fill:#08427b,stroke:#052e56,color:#ffffff
  classDef system fill:#1168bd,stroke:#0b4884,color:#ffffff
  classDef container fill:#438dd5,stroke:#2e6295,color:#ffffff
  classDef component fill:#85bbf0,stroke:#5d82a8,color:#0b2a4a
  classDef external fill:#8a8a8a,stroke:#6b6b6b,color:#ffffff
  class eng person
  class proxy,handler,cache,index,archp component
  class bucket container
  style pod fill:none,stroke:#7a8a99,stroke-dasharray:6 4,color:#5a6b78
  style page fill:none,stroke:#7a8a99,stroke-dasharray:6 4,color:#5a6b78
```

## Deployment

```mermaid
flowchart LR
  user(["<b>Engineer</b><br/>VPN / Zscaler"]) -->|HTTPS| gw

  subgraph cluster["GKE cluster · platform-hub"]
    direction LR
    subgraph istio["istio-system"]
      gw["internal-ingressgateway<br/><i>internal LoadBalancer</i>"]
      cert[("Secret field-guide-tls<br/><i>cert-manager, letsencrypt</i>")]
    end
    subgraph ns["namespace field-guide · outside the mesh"]
      gwobj["Gateway + VirtualService<br/>+ DestinationRule"]
      subgraph sitepod["Deployment field-guide-site"]
        proxy["oauth2-proxy<br/><i>:4180</i>"]
        app["footprint serve<br/><i>127.0.0.1:8080</i>"]
      end
      sec[("Secret<br/>field-guide-oauth2-proxy")]
      cron["CronJob field-guide-collector<br/><i>06:00 ET</i>"]
      rule["PrometheusRule field-guide"]
    end
  end

  subgraph proj["project my-platform-project"]
    gsa1["GSA field-guide-site<br/><i>storage.objectViewer</i>"]
    gsa2["GSA field-guide-collector<br/><i>storage.objectAdmin + org read roles</i>"]
    bucket[("Site bucket")]
  end

  org["Google Cloud org<br/><i>CAI + describe APIs</i>"]
  goog["Google sign-in"]

  gw -- "TLS from" --- cert
  gw --> gwobj --> proxy -->|HTTP| app
  proxy -. "OAuth 2.0" .-> goog
  sec -. "client id/secret,<br/>cookie secret" .-> proxy
  app -->|Workload Identity| gsa1 -->|reads| bucket
  cron -->|Workload Identity| gsa2
  gsa2 -->|writes| bucket
  gsa2 -->|reads| org
  rule -. "alerts on" .-> cron
  rule -. "alerts on" .-> sitepod

  classDef person fill:#08427b,stroke:#052e56,color:#ffffff
  classDef container fill:#438dd5,stroke:#2e6295,color:#ffffff
  classDef infra fill:#85bbf0,stroke:#5d82a8,color:#0b2a4a
  classDef external fill:#8a8a8a,stroke:#6b6b6b,color:#ffffff
  class user person
  class proxy,app,cron container
  class gw,gwobj,cert,sec,rule,gsa1,gsa2,bucket infra
  class org,goog external
  style cluster fill:none,stroke:#7a8a99,stroke-dasharray:6 4,color:#5a6b78
  style istio fill:none,stroke:#9aa7b2,stroke-dasharray:3 3,color:#5a6b78
  style ns fill:none,stroke:#9aa7b2,stroke-dasharray:3 3,color:#5a6b78
  style sitepod fill:none,stroke:#438dd5,color:#2e6295
  style proj fill:none,stroke:#7a8a99,stroke-dasharray:6 4,color:#5a6b78
```

- **Namespace outside the mesh:** an Istio sidecar would keep the CronJob's pod alive after the job finishes. The gateway reaches the site in plain HTTP, made explicit by the `DestinationRule` (`tls: DISABLE`).
- **No NetworkPolicy:** the platform clusters don't enforce them. Isolation of the app comes from binding it to `127.0.0.1` behind the proxy.
- **Pod security:** both pods run as non-root (uid 10001) with a read-only root filesystem, all capabilities dropped and the RuntimeDefault seccomp profile, which meets Pod Security `restricted`. The site pod doesn't mount a Kubernetes token.
- **Deploys** are `kubectl apply` of the kustomize overlay today. The target is the platform Harness flow.

## Data and storage

```mermaid
flowchart TB
  subgraph bucket["gs://<site bucket>"]
    direction TB
    pages["index.html · architecture.html · logo / favicon<br/>fonts/*.woff2 + fonts-&lt;hash&gt;.css"]
    svg["architecture.svg · architecture-light.svg · architecture.png"]
    subgraph data["data/"]
      latest["latest.json<br/>today's snapshot (commit point, written last)"]
      diff["diff.json<br/>vs previous day"]
      trend["trend.json<br/>one row per day"]
      hist["history/&lt;date&gt;.json + index.json<br/>400 days"]
      diffs["diffs/&lt;date&gt;.json · window-7d / 30d · index.json"]
      rej["rejected/&lt;date&gt;.json<br/>snapshots that failed the drop gate"]
    end
  end
```

| Object | Written by | Read by | Kept |
|---|---|---|---|
| `data/latest.json` | every run (last) | every page | overwritten; 30 days of old versions |
| `data/history/<date>.json` | every run, backfills | windows, baseline for re-runs | 400 days (lifecycle) |
| `data/diff.json`, `data/diffs/*` | every run | Overview, Changes | daily diffs 400 days |
| `data/trend.json` | every run (upsert) | Overview tiles and trend chart | rows pruned at 400 days |
| `data/rejected/<date>.json` | runs that drop > 10% | people, by hand | 400 days |

The snapshot is about 0.7 MB of JSON (about 47 KB gzipped). Its format is in [snapshot-schema.md](snapshot-schema.md).

## Security

- **Authentication:** oauth2-proxy with Google sign-in, any verified example.com account. A Google-group restriction is possible later (it needs a Workspace admin to grant directory read). The app listens on `127.0.0.1`, so every path in, including pod-to-pod, goes through the proxy.
- **Workload identity, no keys:**
  - The collector's GSA has `cloudasset.viewer`, `cloudfunctions.viewer`, `redis.viewer`, `cloudsql.viewer`, `compute.networkViewer` and `container.clusterViewer` at org level, plus `storage.objectAdmin` on the bucket.
  - The site's GSA can only read the bucket.
  - A custom least-privilege org role is an open audit item (S4).
- **What's published:** service-account emails and people's addresses are redacted before the snapshot is written (`redact.py`). Secret Manager secret names are shown (values are never read). Function environment-variable values are never copied. Team group addresses are shown. There are no IP addresses in the snapshot.
- **HTTP hardening:**
  - CSP allows same-origin only, plus inline script/style; fonts are self-hosted, so there's no third-party origin.
  - `nosniff`, `no-referrer` and `X-Frame-Options: DENY` are set.
  - Directory listings are off and `..` paths are rejected.
  - Idle sockets time out after 30 s.
- **Supply chain:** CI runs tests, renders the manifests, builds the image, and runs CodeQL; Dependabot keeps pip, Docker and Actions current. Pinned digests and a lock file are open audit items (P7).

## Reliability

```mermaid
flowchart LR
  A[Collect] --> B{Detail lookup<br/>failed?}
  B -- yes --> C[Carry over its findings<br/>marked 'not re-checked']
  B -- no --> D[Fresh findings]
  C --> E{Counts dropped<br/>more than 10%?}
  D --> E
  E -- yes --> F[Reject: snapshot to data/rejected/<br/>latest.json untouched, exit 2]
  E -- no --> G[Render everything in memory]
  G --> H[Write history, diffs, trend,<br/>diagram, pages]
  H --> I[Write latest.json LAST]
```

- **Partial data is labelled, not hidden:**
  - A failed describe call shows a "partial data" banner.
  - Findings that depend on the failed lookup are carried over, so the diff doesn't call them resolved.
  - A failed cluster or firewall read stops the diagram from claiming "no direct path".
- **Drop gate:** a permission gap in CAI returns fewer rows without an error, so a run whose clusters, projects or namespaces drop by more than 10% is rejected. `--allow-drop` publishes it anyway.
- **Commit point:** `latest.json` is written last, and a rendering failure writes nothing the site reads.
- **Bounded calls:**
  - REST calls have a 60 s socket timeout and 3 retries.
  - gRPC calls retry throttling and server errors for up to 5 minutes.
  - The Job deadline is 10 minutes.
  - Exit code 2 (rejected snapshot) fails the Job without a retry.
- **Deterministic output:** the same input gives byte-identical output (tested), so diffs show real changes only.
- **Re-runs and backfills:** a same-day re-run or a `--date` backfill compares against the newest *older* snapshot; a backfill never replaces `latest.json`.

## Performance

| Path | Typical |
|---|---|
| Collector run (live) | ~30 s: 3 CAI searches in parallel, ~57 describe calls on 8 threads |
| Site, cached object | < 1 ms inside the pod |
| Site, cold object | ~100 ms (one GCS metadata call + download), then cached |
| Page weight | ~36 KB HTML + ~47 KB snapshot (gzipped); fonts 173 KB once, cached for a year |

The site keeps every object it serves (and its gzip) in memory, re-checks them against GCS every 60 seconds in the background, and only downloads an object again when its generation changed. A request never waits on GCS unless nobody has asked for that file yet. The page starts all its data fetches at once, in `<head>`.

## Observability

- **Alerts:** a `PrometheusRule` on kube-state-metrics, sent through the cluster's Alertmanager:
  - `FieldGuideCollectorFailed`: the newest scheduled run failed.
  - `FieldGuideCollectorNotRunning`: no successful scheduled run for 26 h.
  - `FieldGuideSiteDown`: no available site pods.
- **Logs** go to Loki:
  - The collector prints a run summary, including `WARNING: N detail lookups failed`.
  - The site logs one line per request with the signed-in user, and skips probes.
- **In-app:** the Overview's Data card and the stale/partial banners show the snapshot's age and completeness.

## Key decisions

| Decision | Why | Instead of |
|---|---|---|
| Cloud Asset Inventory for everything, including Kubernetes objects | One read path, no cluster credentials, works for every cluster (some need Connect Gateway) | Calling each cluster's API |
| Static site + JSON in a bucket | Nothing to keep running but a file server; history is just files | A database and an API |
| Hand-kept rules in one YAML file | App boundaries, sandbox naming and accepted findings are human knowledge; reviewable in PRs | Hard-coding in Python or the page |
| Logic in Python, the page only renders | One place to test; byte-identical output | Computing in JS |
| "poc" means sandbox, `-preprod` checked before `-prod` | Both burned us once (see CLAUDE.md) | Trusting folder names |
| oauth2-proxy sidecar | No auth code to own; protects pod-to-pod too | IAP (would bypass the Istio gateway pattern) or in-app OIDC |
| Self-hosted fonts and an in-memory GCS cache | Each removed a 0.2–0.3 s wait from every page load | Google Fonts and per-request GCS reads |
| Prometheus alerts, not Cloud Monitoring | The platform's alerting already runs there | A second alerting stack |

## Open items

From the [audit](audit-2026-11-12.md) and the [backlog](enhancement-backlog.md):

- Least-privilege custom org role (S4).
- Terraform state backend and imports (P4).
- CI pushing images, through GitHub to GCP Workload Identity Federation (P3).
- Lock file and pinned base image (P7).
- A prod overlay with 2 replicas and a PDB (P5, P6).
- Restricting sign-in to a Google group.
- Mapping `app_name` / `app_team` labels to apps.
- Per-app usage of shared tools from Prometheus/Loki (Shared tab, phase 2).
- Cost per app from the billing export.
