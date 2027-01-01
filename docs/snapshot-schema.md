# Snapshot schema (v1)

`data/latest.json` and `data/history/<date>.json`. Produced by `footprint.model.normalize`. The web pages only read this file. Environment and domain decisions are made in Python, not in the browser.

```jsonc
{
  "meta": {
    "schema": 1,
    "generatedAt": "2026-11-05T14:44:10+00:00",
    "snapshotDate": "2026-11-05",
    "org": {"id": "123456789012", "name": "example.com"},
    "source": "live | dir:<path>",
    "regions": {"us-east1": "South Carolina", "us-central1": "Iowa"},
    "labelValues": {"app_name": {"customer_services": 7}, "app_team": {}},
    "diagram": {"unlinkedProjects": ["acme-gcp-storefront-prod"]},
    "failedLookups": ["sql/<project>"],         // detail lookups that failed this run (also in warnings)
    "findingsUnusedAccepts": ["<id>"],   // findings.ignore ids that matched nothing (fixed, renamed, typo)
    "daemonSets": true,           // DaemonSets were collected (from 2026-11-06); diff compares tools only when both agree
    "firstSeenFrom": "2026-11-12" // first date finding ages were tracked (findings.first_seen)
  },
  "sharedTools": [{"id": "istio", "name": "Istio mesh", "category": "traffic", "tenancy": "all|mesh", "load": "how app changes load it"}],  // overrides.shared_tools, display order
  "domains": [{"id": "customer", "name": "Customer Services", "flag": "...", "shared": false}],   // display order
  "teams": [{"id": "loyalty", "name": "Loyalty", "groups": ["acme-google-loyalty-admins@example.com"],
             "domains": ["loyalty"],                          // apps whose projects this team gets (most workloads, or teams.domains)
             "namespaces": ["<project>/<cluster>/<ns>"], "projects": ["acme-gcp-loyalty-prod"],
             "contacts": [{"area": "Loyalty", "email": "team@example.com"}],   // overrides contacts:; email absent = on the page without one
             "department": "is-marketing"},                               // teams.departments
            {"id": "domain:edp", "name": "EDP data platform", "unowned": true, ...}],   // app with projects but no owner group
  "departments": [{"id": "ecommerce", "name": "Ecommerce", "teams": ["ecom-services", "..."],   // teams.departments
                   "contacts": [{"area", "email"}]}],          // department-wide lists (contacts entries with no teams)
  "ownershipFixes": {"noOwnerLabel": [{"team", "ns", "src": "config | team-label", "clusters": [], "suggest": "<group>"}],
                     "person": [{"team", "ns", "cluster", "project", "env", "suggest"}], "mixedGroups": [{"team", "groups"}],
                     "noTeam": [{"ns", "cluster", "project", "env"}], "noDepartment": ["<team id>"]},   // ownership.fixes
  "contacts": {"source": {"title", "url", "checked"},          // overrides contacts: (team distribution lists; never people)
               "entries": [{"area", "email", "covers", "teams": [], "edge": [], "unmatched": ["id not in this snapshot"]}]},
  "findings": [{"id": "sql-zonal:acme-gcp-mktg-prod/coupon-db-prod",   // stable: diff reports new/resolved; findings.ignore takes ids
                "rule": "no-ha", "sev": "high | medium | low", "title", "detail",
                "team", "project", "cluster", "env", "link": "#blast/sql:...",
                "accepted": {"reason", "owner", "until"},   // from findings.ignore; still listed, shown under "Accepted"
                "stale": {"lastSeen", "reason"},            // its detail lookup failed this run: carried over, not re-checked
                "acceptExpired": "2026-10-01",             // acceptance lapsed (until < snapshotDate): a normal finding again
                "firstSeen": "2026-11-12", "ageDays": 0}], // findings.first_seen: carried from the previous snapshot;
                                                           // before meta.firstSeenFrom nothing was tracked (age is a floor)
                                                           // optional keys omitted; sorted worst first
  "posture": [{"id": "owner", "label": "Prod app namespaces with an owner group", "ok": 29, "total": 39}],
                // findings.posture: prod ratios for the Overview meters (owner, mesh, sql-ha, sql-supported,
                // redis-ha, fn-active); a ratio with nothing to count is left out
  "projects": {
    "acme-gcp-cust-services-prod": {
      "team": "customer-services",          // owning team id (or "domain:<id>" when unowned)
      "folders": ["Customer Technologies", "Customer Marketing"],
      "env": "prod",              // prod | prod-prev | preprod | qa | dev | load | stage | sandbox | shared
      "domain": "customer",
      "note": "optional, from overrides.notes",
      "labels": {"app_name": "..."},      // app_* project labels only
      "services": {                         // any item may carry "appTeam" (its app_team label)
        "fn":      [{"name", "location", "region", "gen", "trigger": "http|pubsub|gcs|eventarc|...", "topic", "vpcConnector", "runtime",
                     // below: only where Functions v2 details were fetched (prod + shared); keys omitted when the API omits them
                     "state": "ACTIVE|UNKNOWN|...", "ingress": "all|internal|internal+lb", "egress": "private|all",
                     "serviceAccount", "maxInstances", "minInstances", "timeoutSec", "concurrency", "memory": "512M",
                     "updated": "2026-10-30", "team",            // labels.team
                     "secrets": ["<project>/<secret name>"],     // Secret Manager refs (env + volumes) -> graph cfg edges;
                                                                 // names only, never values ('#<hash>' before 2026-11-13)
                     // serviceAccount: "default compute SA" | "App Engine default SA" | "custom SA #<hash>", never the email
                     "publishes": ["<project>/<topic>"]}],       // full topic paths found in env vars -> graph cfg edges
        "run":     [{"name", "location", "region"}],          // excludes Gen2 function backing services
        "sql":     [{"name", "location", "region", "version": "MySQL 8.4", "tier", "vcpu", "ha", "replicaOf"}],
        "redis":   [{"name", "location", "region", "tier", "sizeGb", "version": "7.2"}],
        "spanner": [{"name", "location", "region"}],
        "composer":[{"name", "location", "region"}],
        "gae":     [{"name", "location", "region"}]
      },
      "lbs": {"k8s": [{"service": "ns/name", "external": true, "region"}], "globalExternal": 0, "regionalExternal": 0, "internal": 0}
    }
  },
  "clusters": [{
    "project", "name", "location", "region", "state", "nodePools",
    "env": "prod | prod-prev | non-prod | sandbox | shared",
    "kind": "app | composer | sandbox",   // composer = GKE created by Cloud Composer; app = clusters teams deploy to
    "namespaces": {"customer": {"deploy": 53, "sts": 0, "system": false, "env": "prod", "domain": "customer",
                                "mesh": true,          // only when labelled istio.io/rev=<rev> or istio-injection=enabled
                                "team": "customer-services",   // from the `owner` label (teams.owner_pattern), else teams.namespaces
                                "ownerGroup": "acme-google-customer-services-admin@example.com",  // the owner label, when it names a team group
                                "teamFrom": "config | team-label",  // only when the team didn't come from an owner group:
                                                               // overrides.yaml teams.namespaces / teams.sandbox, or the `team` label
                                "ownerLabel": "j…",    // only when the owner label isn't a team group (a person): first letter only
                                "workloads": [{"k": "deploy | sts | ds", "name": "customer-api",   // from 2026-11-13; sorted by kind, name
                                               "version": "1.4.2",          // app.kubernetes.io/version or version label
                                               "chart": "customer-api-0.3.1",   // helm.sh/chart label
                                               "created": "2026-10-30"}]}},     // CAI createTime (date). No replicas, images or pods:
                                                                               // CAI search doesn't return them. DaemonSets listed, not counted
    "tenants": ["customer", "..."],                          // app namespaces: not system, not a shared (platform) domain
    "ingressFrom": {"edges": {"akamai": ["akamai--gke-nodes--https"]}, "open": []},  // VPC firewall rules (host project) that admit
                                                       // tcp/443 to this cluster's node tags; "open" = 0.0.0.0/0. Absent if not read
    "tools": {"istio": {"workloads": 3, "versions": ["1.31.0"]}, "log-shippers": {"workloads": 1, "versions": ["promtail 3.5.1"]}}
  }],
  "network": {
    "vpcHost": "acme-gcp-vpc-host",
    "psc": [{"external": "atlas", "name": "MongoDB Atlas", "target": "order-services-prod", "region", "env", "count": 50}],
    "vpn": [{"region": "us-east1", "name": "fw-blue"}],
    "connectors": {"east1-serverless-prod": 60},               // prod functions per connector
    "edge": [{"id": "akamai", "name": "Akamai", "sub", "badge", "from": ["internet"], "rules": [{"name", "ranges": 20}], "contacts": [{"area", "email"}]}],  // overrides.edge (+ contacts:)
    "firewallRead": true,
    "connectorUsers": {"east1-serverless-prod": {"catalog": 51}}, // functions per domain, all projects with details
    "externalUsage": {"atlas": {"order": "order-services-prod", "ecom": "ecom-prod"}}
  },
  "graph": {                       // footprint.graph.build; feeds the Blast radius view
    "nodes": {"fn:acme-gcp-catalog-prod/catalog-x": {"k": "fn", "n": "catalog-x", "p": "acme-gcp-catalog-prod", "env": "prod", "dom": "catalog", "sub": "http · us-east1"}},
    // kinds: project cluster ns tool lb connector psc topic secret fn run sql redis spanner composer gae (tool = a cluster's Istio)
    "edges": [["fn:acme-gcp-catalog-prod/catalog-x", "connector:east1-serverless-prod", "cfg", "egress via VPC connector"]]
    // [dependent, dependency, kind, why]. kind: in (containment) | cfg (resource config) | inf (inferred from names)
  }
}
```

`data/diff.json`: `{"from", "to", "changes": [{"change": "added|removed|changed", "category": "finding|project|cluster|namespace|shared|fn|run|sql|redis|...", "project", "name", "detail", "env"}], "summary"}`. The first run writes `"note"` instead. Finding changes also carry `"team"` and `"sev"`, and a resolved one `"daysOpen"` (when its firstSeen was known and it wasn't accepted); the diff then has `"findingStats": {"new", "resolved", "medianDaysToResolve", "resolvedWithAge"}`. The same shape is used for `data/diffs/<date>.json` and the window diffs.

## data/trend.json

`{"days": [{"date", "open": {"high", "medium", "low"}, "openProd", "openOld" (open ≥ 30 days; rows from 2026-11-12), "accepted",
            "counts": {"projects", "clusters", "namespaces", "workloads"}, "posture": {"<id>": [ok, total]}}]}`

One row per snapshot date, upserted by `pipeline.update_trend` (a same-day re-run or backfill replaces its day), kept for
400 days. `open` excludes accepted findings. The Overview's tiles, sparklines and trend chart read it, so the page
never fetches history files.
