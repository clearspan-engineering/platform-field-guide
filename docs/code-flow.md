# Field Guide code flow

How a daily run turns the GCP org into a site, and how a page request is answered. Read it with the code open: every step names the function that does it. For the why, see [architecture.md](architecture.md).

**Contents:** [Module map](#module-map) · [A run, end to end](#a-run-end-to-end) · [1. Collect](#1-collect) · [2. Normalize](#2-normalize) · [3. Pick a baseline](#3-pick-a-baseline) · [4. Gate and diff](#4-gate-and-diff) · [5. Write the site](#5-write-the-site) · [Serving a request](#serving-a-request) · [The page](#the-page) · [Where to change things](#where-to-change-things) · [Tests](#tests)

## Module map

Everything is in `src/footprint/`. Arrows point from caller to callee.

```mermaid
flowchart LR
  cli[cli.py<br/>run · collect · render · serve]
  pipe[pipeline.py<br/>orders a run]
  col[collect.py<br/>CAI + describe APIs]
  rules[rules.py<br/>overrides.yaml]
  model[model.py<br/>raw → snapshot]
  red[redact.py]
  fnd[findings.py<br/>rules · carry-over · posture]
  gph[graph.py<br/>dependency graph]
  diff[diff.py]
  arch[arch.py<br/>prod SVG]
  store[store.py<br/>local / gs://]
  cache[servecache.py<br/>BlobCache]
  web[web/<br/>index.html · architecture.html · fonts]

  cli --> pipe
  cli --> cache
  pipe --> col
  pipe --> model
  pipe --> fnd
  pipe --> diff
  pipe --> arch
  pipe --> store
  pipe --> web
  model --> rules
  model --> red
  model --> fnd
  model --> gph
  diff --> red
```

| Module | Main entry points | Responsibility |
|---|---|---|
| `cli.py` | `main`, `cmd_run`, `cmd_serve` | Arguments, exit codes, the run summary; the HTTP handlers for `serve` |
| `pipeline.py` | `run`, `collect_raw`, `write_site` | The order of a run, the drop gate, baseline choice, what gets written and when |
| `collect.py` | `collect_live_inventory`, `collect_live_details`, `load_dir`, `save_dir` | Talking to Google; timeouts and retries; saving/loading a raw export |
| `rules.py` | `Rules.load` | Parses and validates `config/overrides.yaml` |
| `model.py` | `normalize`, `build_teams`, `ingress_access` | Raw export → snapshot: environments, apps, teams, ingress |
| `redact.py` | `secret_ref`, `service_account`, `person` | Keeps SA emails and people out of the output; formats secret refs (names shown since 2026-11-13) |
| `findings.py` | `build`, `carry_over`, `posture` | Findings rules and policy, carrying findings over failed lookups, prod posture ratios |
| `graph.py` | `build` | Nodes and `in` / `cfg` / `inf` edges for Blast radius |
| `diff.py` | `diff` | What changed between two snapshots |
| `arch.py` | `build_svg` | The prod architecture diagram (theme-aware or light) |
| `store.py` | `open_dest`, `LocalDest`, `GcsDest` | Where the site is written |
| `servecache.py` | `BlobCache` | The site server's in-memory copy of the bucket |

## A run, end to end

`footprint run --dest gs://<bucket>` (the CronJob) or `make run-fixtures` (from a saved export):

```mermaid
sequenceDiagram
  autonumber
  participant CLI as cli.cmd_run
  participant P as pipeline.run
  participant C as collect
  participant M as model.normalize
  participant F as findings
  participant D as diff
  participant S as store (Dest)

  CLI->>P: run(rules, dest, ...)
  P->>C: collect_raw()
  C-->>P: raw export (core, k8s, projects, details, failed)
  P->>M: normalize(raw, rules)
  M->>F: build() · posture()
  M-->>P: snapshot (projects, clusters, teams, findings, posture, graph)
  P->>S: read latest.json / history index
  P->>P: pick baseline (prev)
  P->>F: carry_over(prev, snap)
  P->>P: check_drop(prev, snap)
  alt counts dropped > 10%
    P->>S: write data/rejected/<date>.json
    P-->>CLI: DegradedSnapshot → exit 2
  else ok
    P->>D: diff(prev, snap) · window_diffs()
    P->>P: write_site(): render all in memory
    P->>S: history, diffs, trend, SVG/PNG, pages
    P->>S: data/latest.json (last)
    P-->>CLI: summary → stdout (Loki)
  end
```

### 1. Collect

`pipeline.collect_raw` either loads a saved export (`collect.load_dir`) or reads live:

1. **Inventory** (`collect.collect_live_inventory`): three org-scoped Cloud Asset Inventory searches in parallel:
   - **core:** clusters, node pools, functions, Run, SQL, Redis, Spanner, Composer, App Engine, forwarding rules;
   - **k8s:** namespaces, Deployments, StatefulSets, DaemonSets;
   - **projects:** projects and folders.
2. **Which details to fetch** (`pipeline.detail_targets`): a first `normalize` decides which projects need describe calls:
   - Functions and Redis: prod and shared projects;
   - Cloud SQL: every project (version end-of-life costs money in preprod too);
   - firewalls: the Shared VPC host;
   - clusters: every project with a cluster.
3. **Details** (`collect.collect_live_details`): about 57 calls on 8 threads.
   - Each call has a timeout and bounded retries (`HTTP_TIMEOUT`, `REST_RETRIES`, `_grpc_retry`).
   - A call that still fails is recorded as `failed: ["<kind>/<project>", …]` instead of stopping the run.

`--save-raw <dir>` writes the raw export with `save_dir`; that's how `fixtures/` was made.

### 2. Normalize

`model.normalize(raw, rules)` builds the snapshot ([snapshot-schema.md](snapshot-schema.md)). In order:

1. **Projects:** environment from the project name (`rules`; "poc" means sandbox, `-preprod` is checked before `-prod`), app (domain) from `overrides.yaml`, services by kind. Gen2 functions also appear as Cloud Run services and are de-duplicated.
2. **Details merged in:** function config (`_fn_config`: ingress, egress, state, runtime, VPC connector, topics, secret refs), Redis tier/size, SQL version/tier/HA/replica.
   - Service accounts pass through `redact` here; secret refs are formatted there as `<project>/<name>`.
3. **Clusters and namespaces** from the k8s search:
   - workload counts per namespace;
   - system vs app namespaces;
   - the owner group from the `owner` label (a person's label is redacted);
   - mesh membership from `istio.io/rev` / `istio-injection`;
   - shared tools per cluster (from Deployments, StatefulSets and DaemonSets).
4. **Ingress** (`ingress_access`): which edge providers (CDN/WAF, Apigee) and which `0.0.0.0/0` rules can reach each cluster's nodes, from the Shared VPC firewall rules and node tags or service accounts.
5. **Teams** (`build_teams`): owner groups, the namespaces and projects they own, and apps with no owner.
6. **Findings** (`findings.build`): rules over the snapshot, with the `findings:` policy applied (enabled, severity, accepted with owner and expiry). Bad policy fails the run.
7. **Posture** (`findings.posture`): prod ratios for the Overview meters.
8. **Graph** (`graph.build`): nodes and edges for Blast radius. `cfg` edges are config facts; `inf` edges are guesses from names.

Anything built from sets or dicts is sorted, so the same input always gives byte-identical output.

### 3. Pick a baseline

`pipeline.run` decides what today is compared against:

```mermaid
flowchart TD
  A[Read data/latest.json] --> B{Exists?}
  B -- no --> N[prev = none<br/>baseline run]
  B -- yes --> C{latest date vs today}
  C -- older --> D[prev = latest<br/>normal daily run]
  C -- same day --> E[prev = newest history file<br/>older than today]
  C -- newer --> F[backfill:<br/>prev = newest history file older than --date<br/>latest.json is not replaced]
  E --> G{found?}
  F --> G
  G -- no --> N
  G -- yes --> H[prev = that snapshot]
```

### 4. Gate and diff

1. **Carry over** (`findings.carry_over`): findings that today couldn't re-check, because their detail lookup failed, are copied from `prev` and marked `stale: {lastSeen, reason}`. Matching is by finding-id prefix in `DETAIL_DEPENDENT`, so a new detail-dependent rule must be added there.
2. **Drop gate** (`check_drop`): more than a 10% drop in clusters, projects or namespaces raises `DegradedSnapshot`. The snapshot goes to `data/rejected/`, `latest.json` is left alone, and the CLI exits 2. `--allow-drop` overrides.
3. **Diff** (`diff.diff`): projects, services (with size and config fields), clusters (node pools, ingress, shared tool versions), namespaces (workloads) and findings (new, resolved, accepted, severity). Older snapshots' service-account emails are normalized, so redaction doesn't show as a change.
4. **Windows** (`window_diffs`): net diffs for the last 7 and 30 days, from the history files.

### 5. Write the site

`write_site` renders everything first and writes `latest.json` last:

```mermaid
flowchart LR
  subgraph mem[In memory first]
    a[pages + fonts<br/>web_assets]
    b[architecture.svg<br/>arch.build_svg web]
    c[architecture-light.svg<br/>+ PNG]
  end
  mem --> w1[history/&lt;date&gt;.json<br/>+ index] --> w2[diff.json<br/>diffs/*] --> w3[trend.json] --> w4[SVGs, PNG] --> w5[pages, fonts] --> w6[[data/latest.json<br/>commit point]]
```

If rendering fails, nothing the site reads has been written. A backfill (`latest=False`) writes only its history file and trend row.

## Serving a request

`footprint serve --root gs://<bucket>` in the site pod, behind oauth2-proxy:

```mermaid
sequenceDiagram
  autonumber
  participant B as Browser
  participant G as Istio gateway
  participant O as oauth2-proxy :4180
  participant H as _GcsHandler (cli.py)
  participant K as BlobCache
  participant S as Cloud Storage

  B->>G: GET /data/latest.json (cookie)
  G->>O: HTTP
  alt no or expired session
    O-->>B: 401 for /data/*, 302 to Google for pages
  else signed in
    O->>H: GET + X-Forwarded-Email
    H->>H: path checks (no "..", no dirs)
    H->>K: get("data/latest.json")
    alt cached
      K-->>H: bytes + gzip + ETag (from memory)
      opt due for a re-check
        K--)S: background: metadata, download only if changed
      end
    else cold miss
      K->>S: get_blob + download (if_generation_match)
      S-->>K: object
      K-->>H: bytes + gzip + ETag
    end
    H-->>B: 200 gzip, or 304 if ETag matches, + CSP / nosniff / no-referrer
  end
```

At startup `cmd_serve` preloads what the first page view needs (`_warm`) and starts the refresher thread. `serve --root <dir>` (local) uses `_NoCache`, which serves files from disk with the same headers.

## The page

`src/footprint/web/index.html` is one file of vanilla JS and CSS, with no build step.

```mermaid
sequenceDiagram
  autonumber
  participant Head as <head> script
  participant Boot as boot()
  participant R as render()
  participant V as render<Tab>()

  Head->>Head: fetch latest.json, diff.json, trend.json (in parallel)
  Head->>Head: load fonts stylesheet
  Boot->>Boot: await all three, build lookups (domains, namespace rows)
  Boot->>Boot: banners: stale (> 36 h) / partial data
  Boot->>R: first render
  R->>V: #overview → renderOverview, #teams → renderTeams, ...
  Note over R,V: hashchange, search box and env switch call render() again
```

- **Filtering:** search (`Q`) and the environment switch (`ENV`) apply to every tab through shared helpers (`envOk`, `hit`).
- **Untrusted values:** every value from GCP goes through `esc()` before it reaches `innerHTML`, and tooltips use `textContent`.
- **Charts** on the Overview are SVG or HTML drawn from `snapshot.posture` and `trend.json`. The page only counts the filtered findings; it doesn't compute anything else.
- **`architecture.html`** loads `architecture.svg` and `latest.json` and shows the diagram full page.
- **Details panel** (`panel.js` + `panel.css`, shared by both pages): anything with a `data-ref` attribute opens a side
  panel. A ref is a graph node id (`project:`, `cluster:`, `ns:`, `fn:`, `sql:`, ... from `graph.py`) or a diagram-only
  ref that `arch.py` writes in web mode (`group:`, `nsgroup:`, `ingress:`, `edgep:`, `ext:`, `vpn:`, `psa`, `internet`,
  `corp`, and `rel:<type>|<from>|<to>` for a drawn link). The panel only looks facts up; it decides nothing. Its ref
  rides in the hash after `!` (`#architecture!cluster:p/c`; on architecture.html just `#<ref>`), set with
  `replaceState` so opening it doesn't re-render the view. The standalone SVG/PNG carry no refs.

## Where to change things

| To… | Change | Then |
|---|---|---|
| Move a namespace or project to another app | `config/overrides.yaml` `domains` | Re-run; no code change |
| Add a findings rule | `findings.build`; if it depends on a detail lookup, also `DETAIL_DEPENDENT` | Add a label in `index.html` `RULES`; test in `tests/test_findings.py` |
| Add a posture meter | `findings.posture` | Shows up automatically; test in `tests/test_overview.py` |
| Add a field from a describe API | `collect.py` (fetch) → `model.py` (copy into the snapshot) → `docs/snapshot-schema.md` | If it names secrets, accounts or people, pass it through `redact.py` |
| Track a field in the diff | `diff.SIZE_FIELDS` | |
| Add a tab | `index.html`: a `<section id="v-…">`, a nav link, an entry in `VIEWS` and in `render()` | Add it to `PANEL_VIEWS` if it has `data-ref` elements |
| Make something open the details panel | Put `data-ref="<ref>"` on it (and `tabindex="0"` if it isn't a link or button) | New ref type: a resolver `R.<type>` in `panel.js`; `tests/test_panel.py` checks every SVG ref has one |
| Change how long history is kept | `pipeline.KEEP_DAYS` and the bucket lifecycle in `terraform/main.tf` | Keep the two equal |
| Change the server's cache interval | `FOOTPRINT_CACHE_TTL` env var on the site Deployment | |

## Tests

`make test` runs pytest; `fixtures/` (real data, gitignored) enables one extra test.

| File | Covers |
|---|---|
| `test_pipeline.py` | normalize on a small synthetic org, graph edges, end-to-end run |
| `test_rules.py` | environment rules ("poc", `-preprod` before `-prod`), overrides validation |
| `test_findings.py` | each findings rule, policy, accepted and expiring findings |
| `test_teams.py`, `test_shared.py` | owner groups, shared tools and tenancy |
| `test_hardening.py` | drop gate, backfills, re-runs, determinism, firewall semantics, carry-over, write order, stored diffs |
| `test_overview.py` | posture ratios, `trend.json` |
| `test_redact.py` | nothing sensitive in the snapshot |
| `test_serve.py`, `test_servecache.py` | headers, gzip/ETag, access log, the in-memory cache, self-hosted fonts |
