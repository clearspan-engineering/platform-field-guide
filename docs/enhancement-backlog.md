# Field Guide: enhancement backlog

As of 2026-11-05. Online copy: https://claude.ai/artifact/1smZXmsLexcUVWCkj2fV3h

## How to use this

Start with the Findings tab: it runs entirely on data the collector already gathers and needs no new IAM. The ideas below come from commercial and open-source tools (Wiz, Vantage, Kubecost, Cartography, Backstage, Security Command Center) and the gaps they cover beyond "what exists and how it connects".

Three themes run through the list: who owns it and what it costs, what is wrong with it, and which dependency edges are observed rather than inferred from names.

**Done:** Blast radius tab (2026-11-05). `src/footprint/graph.py` builds the dependency graph into the snapshot. The tab ranks resources by how much depends on them and shows certain vs possible impact.

## Top picks

These three give the most for the effort. Order: Findings tab, then cost, then observed edges.

| Idea | What it adds | Data source | Inspired by | Needs |
| --- | --- | --- | --- | --- |
| Findings tab (policy checks) | A daily list of things that are wrong, replacing the hand-written findings doc | The existing snapshot | Wiz, Prisma Cloud, Security Command Center | Nothing new |
| Cost per app and resource | $/month per domain on the By app view, plus cost deltas on the Changes tab | Billing export joined on project and labels; GKE cost allocation for namespaces on `prod-backend-us-east1` | Vantage, CloudHealth, Kubecost/OpenCost | Read access to the billing export for the job's service account. Reuse `gke-cost-analysis` |
| Observed edges | A third edge style, "observed", beside solid (config fact) and dashed (inferred from names). Would also turn "possible" blast radius into "certain" | Service mesh telemetry (ASM/Istio), VPC Flow Logs, Redis/SQL connection metrics in Cloud Monitoring | Wiz security graph, Network Intelligence Center topology | Monitoring/logging read; flow logs must be enabled on the subnets |

### Findings tab: first rules

- Stage resources in prod projects: `customer-stage` SQL, `promotions-stage` SQL, `customer-*-redis-stage`, promotions stage LBs
- Resources missing `app_team` or `app_name` labels (also feeds the open label-mapping task)
- Cloud SQL with a public IP
- Functions or Run services that allow unauthenticated invocation
- External LBs without a Cloud Armor policy
- Deprecated runtimes and versions: function Node/Python runtimes, GKE versions near end of support, Postgres and Redis major versions
- Unknown consumer: `fea-redis` and anything else in `diagram.unlinked_projects`

### Open questions

- Is GKE cost allocation turned on for the prod clusters?
- Are VPC Flow Logs enabled on the `shared-vpc` Shared VPC subnets, and at what sample rate?
- Does `fea-redis` show any connected clients over 30 days? If none, it is a decommission candidate.

## Worth doing next

| Idea | What it adds | How | Inspired by | Caveat |
| --- | --- | --- | --- | --- |
| Asset history from Google | "When did this appear?" without our own history store | Scheduled Cloud Asset Inventory export to BigQuery; `batchGetAssetsHistory` covers about 35 days | CAI's own features | Overlaps `data/history/`; pick one as the source of truth |
| Real-time updates | The repo is named *real-time* but runs daily | CAI feeds to Pub/Sub, then a small function rebuilds the diff | CAI feeds | Only worth it if someone needs fresher than daily |
| Recommender badges | Idle Cloud SQL, idle IPs/VMs, oversized machines, unused IAM roles shown on resources | Recommender API per project | Google Recommender, Active Assist | Needs `recommender.*.list` permissions |
| Terraform coverage | % of resources managed in Terraform, per domain | Compare to Terraform state, or the `goog-terraform-provisioned` label | driftctl (now unmaintained), Spacelift, env0 | Label-only parked 2026-11-05: `goog-terraform-provisioned` is on just 54 of ~1,300 resources and 27 of 165 projects (plus 12 with `managed-by: terraform`). The provider adds it only to resources created with v5+, so it badly undercounts. Real coverage needs Terraform state read access |

## Lower priority

| Idea | What it adds | When it matters |
| --- | --- | --- |
| Backstage `catalog-info.yaml` export | Domains map onto Backstage Systems and Components | Only if Backstage, Port, Cortex or OpsLevel is adopted |
| Daily Slack/Teams digest | Posts the Changes tab summary each morning | Cheap; gets people looking at the site |
| MCP server or JSON API over `latest.json` | Claude and other tools can answer "what does Loyalty run in prod?" | Once the site is hosted behind IAP |
| IAM view | Who can deploy to prod, per project, via Policy Analyzer | A different product with more sensitive data; keep out of scope for now |

## Skipped, and why

- **Replacing the collector with Steampipe or CloudQuery.** Both are good, but the collector is about 130 lines. The value is in `overrides.yaml` and the model, not in collecting.
- **Auto-layout diagram tools (Cloudcraft, Hava, Lucidscale).** The hand-designed architecture view is already clearer than what they generate.

## From the 2026-11-06 review (product, UX, cloud)

Fixed the same day: Topology inferred links now dashed; env filter no longer leaks from Topology; mobile overflow; contrast and colour-only drift marker; keyboard access to Topology rows and Shared headers; staleness and partial-data banners; renderer errors contained; gzip/ETag serving; degraded-snapshot gate; deterministic output; firewall deny/SA/auto-tag handling; Terraform first-apply gaps (APIs, IAP agent, viewer IAM, secret ordering, noncurrent-version cleanup, scheduler retry, failure alerts).

Done 2026-11-06: Overview / Findings page (src/footprint/findings.py).

Still open, in suggested order:

| Idea | Why | Needs |
| --- | --- | --- |
| Merge By app into Teams (group-by toggle); turn Inventory into a sortable table; fold Topology into Architecture as an env switch | 8 tabs overlap; By app and Teams are two pivots of the same data | Nothing new |
| Ownership provenance on projects ("inferred: N% of workloads" vs "override") and a "Wrong owner?" link that opens a prefilled overrides.yaml PR | The majority rule is invisible where it matters; corrections need a workflow | Hosted repo |
| Collect function/Run IAM invoker policy | "Ingress: all" (122) is alarming without knowing if unauthenticated invocation is allowed | `getIamPolicy` on functions/run |
| More asset types: HTTPS LB chain + Cloud Armor, Pub/Sub topics/subscriptions, GCS/BigQuery/AlloyDB/Valkey, hierarchical firewall policies | Biggest coverage gaps for "what is internet-facing / what shares what" | CAI types only (already have cloudasset.viewer) |
| Narrow the collector's org roles to a custom role | Org-wide viewer roles are broader than the code needs (note: functions.list still returns env vars) | Org admin |
| Self-host fonts; move inline scripts to files so CSP can drop 'unsafe-inline' | Third-party dependency and a tighter CSP | Nothing new |
| Pin the base image by digest and install from a hashed lock file; add pip-audit/Trivy/Checkov | Supply chain | CI |
