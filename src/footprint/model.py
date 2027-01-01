"""Normalize raw inventory into the snapshot the site renders (schema documented in docs/snapshot-schema.md)."""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from . import findings, graph, ownership, redact
from .rules import Rules

SCHEMA_VERSION = 1
SNAPSHOT_TZ = "America/New_York"   # same zone as the CronJob schedule (deploy/k8s/base/cronjob.yaml)
KINDS = {
    "cloudfunctions.googleapis.com/Function": "fn",
    "cloudfunctions.googleapis.com/CloudFunction": "fn",
    "run.googleapis.com/Service": "run",
    "sqladmin.googleapis.com/Instance": "sql",
    "redis.googleapis.com/Instance": "redis",
    "spanner.googleapis.com/Instance": "spanner",
    "composer.googleapis.com/Environment": "composer",
    "appengine.googleapis.com/Application": "gae",
}
SERVICE_KINDS = ["fn", "run", "sql", "redis", "spanner", "composer", "gae"]
CLUSTER = "container.googleapis.com/Cluster"
NODEPOOL = "container.googleapis.com/NodePool"
FWD = "compute.googleapis.com/ForwardingRule"
DEPLOY = "apps.k8s.io/Deployment"
STS = "apps.k8s.io/StatefulSet"
DS = "apps.k8s.io/DaemonSet"
NAMESPACE = "k8s.io/Namespace"
_PRIVATE = re.compile(r"^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)")
_VPN = re.compile(r"^(?:[a-z]+-[a-z]+\d+--)?(.+?)--(esp|udp500|udp4500)$")


def region_of(loc: str | None) -> str:
    if not loc:
        return "global"
    m = re.match(r"^([a-z]+-[a-z]+\d+)", loc)
    return m.group(1) if m else loc


def _last(name: str) -> str:
    return name.rstrip("/").split("/")[-1]


WL_KIND = {DEPLOY: "deploy", STS: "sts", DS: "ds"}
WL_ORDER = {"deploy": 0, "sts": 1, "ds": 2}


def _workload(kind: str, name: str, r: dict) -> dict:
    """One namespace workload as published: name, kind, and the few labels worth showing.

    CAI search results carry no replicas, images or status, only name, labels and createTime. Only the version and
    Helm chart labels are kept: other labels can name people or carry arbitrary values (redact.py applies)."""
    L = r.get("labels") or {}
    w = {"k": kind, "name": name}
    ver = L.get("app.kubernetes.io/version") or L.get("version")
    if ver:
        w["version"] = str(ver)
    if L.get("helm.sh/chart"):
        w["chart"] = str(L["helm.sh/chart"])
    if r.get("createTime"):
        w["created"] = str(r["createTime"])[:10]
    return w


def _k8s_service(desc: str | None) -> str | None:
    if not desc or not desc.startswith("{"):
        return None
    try:
        d = json.loads(desc)
    except ValueError:
        return None
    return d.get("networking.gke.io/service-name") or d.get("kubernetes.io/service-name")


def _trigger(event_type: str) -> str:
    if not event_type:
        return "http"
    e = event_type.lower()
    if "pubsub" in e or "messagepublished" in e:
        return "pubsub"
    if "audit.log" in e:
        return "eventarc"
    if "storage" in e or "finalized" in e:
        return "gcs"
    if "firestore" in e:
        return "firestore"
    return "event"


_INGRESS = {"ALLOW_ALL": "all", "ALLOW_INTERNAL_ONLY": "internal", "ALLOW_INTERNAL_AND_GCLB": "internal+lb"}
_EGRESS = {"PRIVATE_RANGES_ONLY": "private", "ALL_TRAFFIC": "all"}
_TOPIC_REF = re.compile(r"projects/([a-z][a-z0-9-]{4,28}[a-z0-9])/topics/([A-Za-z][\w.~+%-]{2,254})")


def _fn_config(f: dict, sc: dict) -> dict:
    """Security/capacity facts from a Functions v2 record. Keys are left out when the API omits them,
    so the diff never reports a change from 'unknown'."""
    out: dict = {}
    if f.get("state"):
        out["state"] = f["state"]
    if sc.get("ingressSettings"):
        out["ingress"] = _INGRESS.get(sc["ingressSettings"], sc["ingressSettings"].lower())
    if sc.get("vpcConnectorEgressSettings"):
        out["egress"] = _EGRESS.get(sc["vpcConnectorEgressSettings"], sc["vpcConnectorEgressSettings"].lower())
    if sc.get("serviceAccountEmail"):
        out["serviceAccount"] = redact.service_account(sc["serviceAccountEmail"])   # kind or hash, not the email
    for src, dst in (("maxInstanceCount", "maxInstances"), ("minInstanceCount", "minInstances"),
                     ("timeoutSeconds", "timeoutSec"), ("maxInstanceRequestConcurrency", "concurrency")):
        if sc.get(src) is not None:
            out[dst] = sc[src]
    if sc.get("availableMemory"):
        out["memory"] = sc["availableMemory"]
    if f.get("updateTime"):
        out["updated"] = f["updateTime"][:10]
    team = (f.get("labels") or {}).get("team")
    if team:
        out["team"] = team
    # Secret Manager references (env-var secrets and mounted volumes): config facts, published as '<project>/<name>'.
    # Names only: the API returns no secret values and none are fetched.
    refs = [s for s in (sc.get("secretEnvironmentVariables") or []) + (sc.get("secretVolumes") or []) if s.get("secret")]
    secrets = {redact.secret_ref(s.get("projectId", ""), s["secret"]) for s in refs}
    if secrets:
        out["secrets"] = sorted(secrets)
    # Full topic paths in env vars: what the function publishes to (config text, not a guess from names)
    pubs = {f"{m.group(1)}/{m.group(2)}" for v in (sc.get("environmentVariables") or {}).values()
            for m in _TOPIC_REF.finditer(str(v))}
    if pubs:
        out["publishes"] = sorted(pubs)
    return out


def _allows_https(rule: dict) -> bool:
    for a in rule.get("allowed") or []:
        proto = str(a.get("IPProtocol", "")).lower()
        if proto == "all":
            return True
        if proto in ("tcp", "6"):
            ports = a.get("ports")
            if not ports:
                return True
            for pr in ports:
                lo, _, hi = pr.partition("-")
                if int(lo) <= 443 <= int(hi or lo):
                    return True
    return False


def _is_internet(cidr: str) -> bool:
    """A source range that is effectively 'the internet': 0.0.0.0/0, ::/0, or any public block of /8 or wider."""
    import ipaddress
    try:
        n = ipaddress.ip_network(cidr, strict=False)
    except ValueError:
        return False
    return n.prefixlen <= (8 if n.version == 4 else 16) and not n.is_private


def _targets(rule: dict, network: str, tags: set[str], sas: set[str]) -> bool:
    if _last(rule.get("network", "")) != network:
        return False
    tt, ts = rule.get("targetTags") or [], rule.get("targetServiceAccounts") or []
    if not tt and not ts:
        return True                                   # applies to every instance on the network
    return bool(set(tt) & tags) or bool(set(ts) & sas)


def ingress_access(firewalls: list[dict], network: str, tags: set[str], edge, sas: set[str] | None = None) -> dict:
    """Which outside sources VPC firewall rules let reach these nodes on tcp/443.

    Targets match on network tags (custom + GKE's automatic gke-<cluster>-<id8>-node tag) or node service accounts.
    An allow only counts if no deny rule of higher or equal priority (lower number) covers 443 from those sources.
    Hierarchical / network firewall policies are not read.
    """
    sas = sas or set()
    rules = [r for r in firewalls if r.get("direction", "INGRESS") == "INGRESS" and not r.get("disabled")
             and _targets(r, network, tags, sas)]
    denies = [r for r in rules if r.get("denied") and _allows_https({"allowed": r["denied"]})]

    def shadowed(r: dict, internet_only: bool) -> bool:
        pr = r.get("priority", 1000)
        for d in denies:
            if d.get("priority", 1000) > pr:
                continue
            src = d.get("sourceRanges") or []
            if any(_is_internet(c) and c.endswith("/0") for c in src):
                return True                           # denies everyone
            if not internet_only and set(r.get("sourceRanges") or []) <= set(src):
                return True
        return False

    out: dict = {"edges": {}, "open": []}
    for r in rules:
        if not r.get("allowed") or not _allows_https(r):
            continue
        for e in edge:
            if e.firewall.search(r["name"]) and not shadowed(r, False):
                out["edges"].setdefault(e.id, []).append(r["name"])
        if any(_is_internet(c) for c in r.get("sourceRanges") or []) and not shadowed(r, True):
            out["open"].append(r["name"])
    out["edges"] = {k: sorted(v) for k, v in sorted(out["edges"].items())}
    out["open"].sort()
    return out


def build_teams(snap: dict, rules, owners: dict) -> list[dict]:
    """Teams from namespace owner groups. A team owns the namespaces labelled with its groups, plus the projects
    of every app domain where it owns the most workloads (rules.team_domains overrides per domain).
    Domains with projects but no owning team are listed as unowned entries (id "domain:<id>")."""
    groups: dict = defaultdict(set)
    ns_of: dict = defaultdict(list)
    weight: dict = defaultdict(Counter)    # domain -> team -> workloads
    for c in snap["clusters"]:
        key = (c["project"], c["name"])
        for ns, v in c["namespaces"].items():
            t = v.get("team")
            if not t:
                continue
            if not v.get("teamFrom"):                # only an owner label that names a team group gives a group
                groups[t].add(owners[(key, ns)].replace("_at_", "@"))
            ns_of[t].append(f"{c['project']}/{c['name']}/{ns}")
            if v.get("domain"):
                weight[v["domain"]][t] += max(1, v["deploy"] + v["sts"])
    dom_team = {d: max(w.items(), key=lambda kv: (kv[1], kv[0]))[0] for d, w in weight.items()}
    dom_team.update(rules.team_domains)
    projs: dict = defaultdict(list)
    for pid, P in snap["projects"].items():
        t = dom_team.get(P["domain"]) or f"domain:{P['domain']}"
        P["team"] = t
        projs[t].append(pid)
    dname = {d["id"]: d["name"] for d in snap["domains"]}
    out = []
    for t in sorted(set(ns_of) | {t for t in projs if not t.startswith("domain:")}, key=lambda t: rules.team_name(t)):
        out.append({"id": t, "name": rules.team_name(t), **({"department": rules.team_department(t)} if rules.team_department(t) else {}),
                    "groups": sorted(groups[t]),
                    "domains": sorted(d for d, tt in dom_team.items() if tt == t),
                    "namespaces": sorted(ns_of[t]), "projects": sorted(projs[t])})
    # apps with no owning team: their projects plus namespaces that carry no team owner label
    loose: dict = defaultdict(list)
    for c in snap["clusters"]:
        for ns, v in c["namespaces"].items():
            if not v["system"] and not v.get("team") and v.get("domain") and v["domain"] not in dom_team:
                loose[f"domain:{v['domain']}"].append(f"{c['project']}/{c['name']}/{ns}")
    cluster_projects = {c["project"] for c in snap["clusters"]}
    shared = {x["id"] for x in snap["domains"] if x.get("shared")}
    for t in sorted({t for t in projs if t.startswith("domain:")} | set(loose)):
        d = t.split(":", 1)[1]
        if d in shared:
            continue
        ps = sorted(projs.get(t, []))
        if loose.get(t) or any(snap["projects"][p]["services"] or p in cluster_projects for p in ps):
            out.append({"id": t, "name": dname.get(d, d), "unowned": True, "groups": [], "domains": [d],
                        "namespaces": sorted(loose.get(t, [])), "projects": ps})
    return out


def attach_contacts(snap: dict, contacts: dict) -> None:
    """Team contact addresses from overrides.yaml `contacts:` (hand-copied from the Platform Services communication
    page). Each team and edge provider gets `contacts: [{area, email?}]`; entries naming a team or edge id that isn't
    in the snapshot are marked `unmatched` so the Contacts view shows them instead of dropping them."""
    if not contacts:
        return
    teams = {t["id"]: t for t in snap["teams"]}
    edges = {e["id"]: e for e in snap["network"]["edge"]}
    depts = {d["id"]: d for d in snap.get("departments", [])}
    entries = []
    for e in contacts["entries"]:
        short = {k: e[k] for k in ("area", "email") if k in e}
        if e.get("department") in depts and not e["teams"]:   # a department list not tied to one team
            depts[e["department"]].setdefault("contacts", []).append(short)
        for tid in e["teams"]:
            if tid in teams:
                teams[tid].setdefault("contacts", []).append(short)
        for eid in e["edge"]:
            if eid in edges:
                edges[eid].setdefault("contacts", []).append(short)
        missing = [t for t in e["teams"] if t not in teams] + [x for x in e["edge"] if x not in edges]
        entries.append({**e, **({"unmatched": missing} if missing else {})})
    snap["contacts"] = {"source": contacts["source"], "entries": entries}


def _sql_version(v: str) -> str:
    if not v:
        return ""
    parts = v.split("_")
    eng = {"MYSQL": "MySQL", "POSTGRES": "Postgres", "SQLSERVER": "SQL Server"}.get(parts[0], parts[0].title())
    return f"{eng} {'.'.join(parts[1:3])}".strip()


def _vcpu(tier: str) -> int | None:
    m = re.search(r"(?:custom|standard|highmem|highcpu)-(\d+)", tier or "")
    return int(m.group(1)) if m else None


def normalize(raw: dict, rules: Rules, source: str = "unknown",
              generated_at: datetime | None = None, snapshot_date: str | None = None) -> dict:
    now = generated_at or datetime.now(timezone.utc)

    # ---------------------------------------------------------------- projects & folders
    folders, plabels, pfolders, num2id = {}, {}, {}, {}
    for r in raw.get("projects", []):
        if r.get("assetType", "").endswith("/Folder"):
            folders[_last(r["name"])] = r.get("displayName") or _last(r["name"])
    for r in raw.get("projects", []):
        if r.get("assetType", "").endswith("/Project"):
            pid = _last(r["name"])
            if r.get("project"):
                num2id[_last(r["project"])] = pid
            plabels[pid] = r.get("labels") or {}
            pfolders[pid] = [_last(f) for f in r.get("folders", [])]

    def proj(r: dict) -> str:
        m = re.search(r"/projects/([^/]+)", r.get("name", ""))
        if m:
            p = m.group(1)
            return num2id.get(p, p) if p.isdigit() else p
        num = _last(r.get("project") or "unknown")
        return num2id.get(num, num)

    projects: dict = defaultdict(lambda: {"services": defaultdict(list),
                                          "lbs": {"k8s": [], "globalExternal": 0, "regionalExternal": 0, "internal": 0}})
    clusters: dict = {}
    label_values: dict = defaultdict(Counter)
    core = raw.get("core", [])

    fn_names = defaultdict(set)
    for r in core:
        if KINDS.get(r.get("assetType")) == "fn":
            fn_names[proj(r)].add(_last(r["name"]))

    fwd = []
    # App Engine: CAI has a /projects/.../applications/X record and an //appengine.../apps/X record (short location
    # like "us-central"). Prefer the /projects/ form so the region doesn't depend on result order.
    gae_pick: dict = {}
    for r in core:
        if KINDS.get(r.get("assetType")) == "gae":
            p = proj(r)
            if p not in gae_pick or ("/projects/" in r.get("name", "") and "/projects/" not in gae_pick[p].get("name", "")):
                gae_pick[p] = r
    for r in core:
        t, p, name, loc = r.get("assetType"), proj(r), _last(r.get("name", "")), r.get("location", "")
        for k in ("app_name", "app_team"):
            v = (r.get("labels") or {}).get(k)
            if v:
                label_values[k][v] += 1
        if t == CLUSTER:
            clusters[(p, name)] = {"project": p, "name": name, "location": loc, "region": region_of(loc),
                                   "state": r.get("state", ""), "nodePools": 0, "namespaces": {}}
        elif t == FWD:
            fwd.append((p, r))
        elif t in KINDS:
            k = KINDS[t]
            if k == "run" and (name in fn_names[p] or (r.get("labels") or {}).get("goog-managed-by") == "cloudfunctions"):
                continue  # backs a Gen2 function; counted there
            if k == "gae" and gae_pick.get(p) is not r:
                continue  # CAI returns two records per app; use the one picked above
            item = {"name": name, "location": loc, "region": region_of(loc)}
            if (r.get("labels") or {}).get("app_team"):
                item["appTeam"] = r["labels"]["app_team"]
            if k == "fn":
                item["gen"] = (r.get("additionalAttributes") or {}).get("environment", "")
            projects[p]["services"][k].append(item)
    for r in core:
        if r.get("assetType") == NODEPOOL:
            m = re.search(r"/projects/([^/]+)/locations/[^/]+/clusters/([^/]+)/", r["name"])
            if m and (m.group(1), m.group(2)) in clusters:
                clusters[(m.group(1), m.group(2))]["nodePools"] += 1

    # ---------------------------------------------------------------- kubernetes
    workloads: dict = defaultdict(list)   # cluster key -> [(ns, name, labels)], for shared-tool matching
    lists: dict = defaultdict(dict)       # cluster key -> ns -> [workload], published per namespace (search, panel)
    meshed: set = set()                   # (cluster key, ns) labelled for Istio sidecar injection
    owners: dict = {}                     # (cluster key, ns) -> raw `owner` label
    team_labels: dict = {}                # (cluster key, ns) -> `team` label value (teams.team_label)
    for r in raw.get("k8s", []):
        m = re.search(r"/projects/([^/]+)/locations/[^/]+/clusters/([^/]+)/k8s/namespaces/([^/]+)", r.get("name", ""))
        if not m or (m.group(1), m.group(2)) not in clusters:
            continue
        key, ns, t = (m.group(1), m.group(2)), m.group(3), r.get("assetType")
        if t in (DEPLOY, STS, DS):
            wname = r.get("displayName") or _last(r["name"])
            workloads[key].append((ns, wname, r.get("labels") or {}))
            lists[key].setdefault(ns, []).append(_workload(WL_KIND[t], wname, r))
        if t == DS:
            continue  # node agents: matched to shared tools, not counted as app workloads
        e = clusters[key]["namespaces"].setdefault(ns, {"deploy": 0, "sts": 0})
        if t == DEPLOY:
            e["deploy"] += 1
        elif t == STS:
            e["sts"] += 1
        elif t == NAMESPACE and r.get("name", "").endswith(f"/namespaces/{ns}"):
            L = r.get("labels") or {}
            if L.get("istio.io/rev") or L.get("istio-injection") == "enabled":
                meshed.add((key, ns))
            if L.get("owner"):
                owners[(key, ns)] = L["owner"]
            if rules.team_label and L.get(rules.team_label):
                team_labels[(key, ns)] = str(L[rules.team_label]).strip().lower()
    shared_doms = {d.id for d in rules.domains if d.shared}
    for key, c in clusters.items():
        for ns, ws in lists[key].items():   # never adds a namespace: counts and the drop gate stay as they were
            if ns in c["namespaces"]:
                c["namespaces"][ns]["workloads"] = sorted(ws, key=lambda w: (WL_ORDER[w["k"]], w["name"]))
        c["namespaces"] = dict(sorted(c["namespaces"].items()))   # stable output regardless of CAI order
        c["env"] = rules.cluster_env(c["project"], c["name"])
        # app = clusters teams deploy to; composer = GKE that Cloud Composer creates and manages; sandbox = POC
        c["kind"] = "composer" if "composer" in c["name"] else ("sandbox" if c["env"] == "sandbox" else "app")
        for ns, v in c["namespaces"].items():
            v["system"] = rules.is_system_namespace(ns)
            v["env"] = rules.namespace_env(ns, c["env"])
            v["domain"] = rules.namespace_domain(ns)
            if (key, ns) in meshed:
                v["mesh"] = True
            own = owners.get((key, ns))
            if own and not v["system"]:
                team = rules.owner_team(own)
                if team:
                    v["team"], v["ownerGroup"] = team, own.replace("_at_", "@")   # team groups are fine to show
                else:
                    v["ownerLabel"] = redact.person(own)   # not a team group (a person): shown as a gap, name redacted
            if not v["system"] and not v.get("team") and team_labels.get((key, ns)):
                v["team"], v["teamFrom"] = team_labels[(key, ns)], "team-label"   # a label, but not a group to contact
            if not v["system"] and not v.get("team"):
                team = rules.namespace_team(ns) or (rules.sandbox_team if c["env"] == "sandbox" else None)
                if team:                                  # hand-kept (teams.namespaces / teams.sandbox): no label to back it
                    v["team"], v["teamFrom"] = team, "config"
        # app namespaces: everything that isn't cluster plumbing or platform tooling
        c["tenants"] = sorted(ns for ns, v in c["namespaces"].items() if not v["system"] and v["domain"] not in shared_doms)
        tools: dict = {}
        for t in rules.shared_tools:
            hits = [(ns, w, L) for ns, w, L in workloads[key] if t.matches(ns, w)]
            if not hits:
                continue
            vers = sorted({v for ns, w, L in hits if (v := t.version_of(w, L))})
            tools[t.id] = {"workloads": len(hits), **({"versions": vers} if vers else {})}
        c["tools"] = tools

    # ---------------------------------------------------------------- forwarding rules / network
    psc: Counter = Counter()
    vpn: set = set()
    for p, r in fwd:
        name = _last(r["name"])
        ip = (r.get("additionalAttributes") or {}).get("IPAddress", "")
        loc = r.get("location") or "global"
        ext = bool(ip) and not _PRIVATE.match(ip)
        svc = _k8s_service(r.get("description"))
        L = projects[p]["lbs"]
        if svc:
            L["k8s"].append({"service": svc, "external": ext, "region": region_of(loc)})
        elif loc == "global" and ext:
            L["globalExternal"] += 1
        elif ext:
            L["regionalExternal"] += 1
        else:
            L["internal"] += 1
        if p == rules.vpc_host:
            m = _VPN.match(name)
            if m:
                vpn.add((region_of(loc), m.group(1)))
            for x in rules.externals:
                if name.startswith(x.psc_prefix):
                    psc[(x.id, x.target_from(name), region_of(loc))] += 1

    # ---------------------------------------------------------------- per-project details
    det = raw.get("details", {})
    for p, lst in det.get("functions", {}).items():
        by = {_last(f.get("name", "")): f for f in lst}
        for it in projects[p]["services"].get("fn", []):
            f = by.get(it["name"])
            if not f:
                continue
            et = f.get("eventTrigger") or {}
            it["trigger"] = _trigger(et.get("eventType", ""))
            if et.get("pubsubTopic"):
                it["topic"] = _last(et["pubsubTopic"])
            sc = f.get("serviceConfig") or {}
            vc = sc.get("vpcConnector") or f.get("vpcConnector")
            if vc:
                it["vpcConnector"] = _last(vc)
            rt = (f.get("buildConfig") or {}).get("runtime") or f.get("runtime")
            if rt:
                it["runtime"] = rt
            it.update(_fn_config(f, sc))
    for p, lst in det.get("redis", {}).items():
        by = {_last(i.get("name", "")): i for i in lst}
        for it in projects[p]["services"].get("redis", []):
            i = by.get(it["name"])
            if i:
                it.update({"tier": i.get("tier", ""), "sizeGb": i.get("memorySizeGb"),
                           "version": (i.get("redisVersion") or "").replace("REDIS_", "").replace("_", ".")})
    for p, lst in det.get("sql", {}).items():
        by = {i.get("name"): i for i in lst}
        for it in projects[p]["services"].get("sql", []):
            i = by.get(it["name"])
            if not i:
                continue
            s = i.get("settings") or {}
            it.update({"version": _sql_version(i.get("databaseVersion", "")), "tier": s.get("tier", ""),
                       "vcpu": _vcpu(s.get("tier", "")), "ha": s.get("availabilityType") == "REGIONAL"})
            if i.get("region"):
                it["region"] = i["region"]
            if i.get("instanceType") == "READ_REPLICA_INSTANCE" and i.get("masterInstanceName"):
                it["replicaOf"] = i["masterInstanceName"].split(":")[-1]

    # ---------------------------------------------------------------- internet edge: firewall rules x node tags
    warnings = [f"{f} lookup failed" for f in sorted(det.get("failed", []))]
    fw = det.get("firewalls", {}).get(rules.vpc_host)
    failed_clusters = {f.split("/", 1)[1] for f in det.get("failed", []) if f.startswith("clusters/")}
    edge_rules: dict = defaultdict(set)
    if fw is not None:
        for e in rules.edge:
            for r in fw:
                if e.firewall.search(r.get("name", "")) and not r.get("disabled"):
                    edge_rules[e.id].add((r["name"], len(r.get("sourceRanges") or [])))
        for p, lst in det.get("clusters", {}).items():
            for gc in lst:
                c = clusters.get((p, gc.get("name")))
                if not c:
                    continue
                tags = set((gc.get("nodeConfig") or {}).get("tags") or [])
                sas = {(gc.get("nodeConfig") or {}).get("serviceAccount")} - {None}
                for np_ in gc.get("nodePools") or []:
                    tags |= set((np_.get("config") or {}).get("tags") or [])
                    if (np_.get("config") or {}).get("serviceAccount"):
                        sas.add(np_["config"]["serviceAccount"])
                if gc.get("id"):
                    tags.add(f"gke-{gc['name']}-{gc['id'][:8]}-node")   # GKE's automatic node tag (k8s-fw-* rules use it)
                c["ingressFrom"] = ingress_access(fw, _last(gc.get("network") or "default"), tags, rules.edge, sas)

    # ---------------------------------------------------------------- assemble
    connectors: Counter = Counter()
    connector_users: dict = defaultdict(Counter)
    out_projects = {}
    cluster_projects = {c["project"] for c in clusters.values()}
    for pid in sorted(set(projects) | cluster_projects):
        P = projects[pid]
        services = {k: sorted(P["services"][k], key=lambda x: (x["name"], x.get("location", "")))
                    for k in SERVICE_KINDS if P["services"].get(k)}   # fixed kind order: output doesn't depend on CAI order
        if not services and pid not in cluster_projects and pid != rules.vpc_host:
            continue
        env = rules.project_env(pid)
        if env == "prod":
            connectors.update(f["vpcConnector"] for f in services.get("fn", []) if f.get("vpcConnector"))
        for f in services.get("fn", []):
            if f.get("vpcConnector"):
                dom = rules.project_domain(pid, plabels.get(pid))
                connector_users[f["vpcConnector"]][dom] += 1
        P["lbs"]["k8s"].sort(key=lambda l: (l["service"], l["region"], l["external"]))
        entry = {"folders": [folders.get(f, f) for f in pfolders.get(pid, [])][::-1], "env": env,
                 "domain": rules.project_domain(pid, plabels.get(pid)), "services": services, "lbs": P["lbs"]}
        if rules.notes.get(pid):
            entry["note"] = rules.notes[pid]
        app_labels = {k: v for k, v in plabels.get(pid, {}).items() if k.startswith("app_")}
        if app_labels:
            entry["labels"] = app_labels
        out_projects[pid] = entry

    ext_by_id = {x.id: x for x in rules.externals}
    snap = {
        "meta": {
            "schema": SCHEMA_VERSION,
            "generatedAt": now.isoformat(timespec="seconds"),
            # The day as the team sees it (the CronJob runs at 06:00 in this zone). A UTC date made a manual run
            # after ~19:00 ET land on "tomorrow", turning the next morning's scheduled run into a same-day re-run.
            "snapshotDate": snapshot_date or now.astimezone(ZoneInfo(SNAPSHOT_TZ)).date().isoformat(),
            "org": {"id": rules.org_id, "name": rules.org_name},
            "source": source,
            "regions": rules.region_names,
            "labelValues": {k: dict(sorted(v.items(), key=lambda kv: (-kv[1], kv[0]))[:100]) for k, v in sorted(label_values.items())},
            "diagram": {"unlinkedProjects": rules.unlinked_projects},
            "warnings": warnings,      # failed detail lookups: the site shows a "partial data" banner
            "failedLookups": sorted(det.get("failed", [])),   # "<kind>/<project>"; findings.carry_over uses them
            "counts": {"projects": len(out_projects), "clusters": len(clusters),
                       "namespaces": sum(1 for c in clusters.values() for v in c["namespaces"].values() if not v["system"])},
            # DaemonSets were added to collection on 2026-11-06; diff.py won't compare tools across that change
            "daemonSets": any(r.get("assetType") == DS for r in raw.get("k8s", [])),
        },
        "domains": [d.public() for d in rules.domains],
        "sharedTools": [t.public() for t in rules.shared_tools],
        "projects": out_projects,
        "clusters": sorted(clusters.values(), key=lambda c: (c["project"], c["name"])),
        "network": {
            "vpcHost": rules.vpc_host,
            "psc": [{"external": xid, "name": ext_by_id[xid].name, "target": tgt, "region": reg,
                     "env": rules.project_env(tgt), "count": n,
                     **({"description": ext_by_id[xid].description} if ext_by_id[xid].description else {})}
                    for (xid, tgt, reg), n in sorted(psc.items())],
            "vpn": [{"region": r, "name": n} for r, n in sorted(vpn)],
            "connectors": dict(sorted(connectors.items(), key=lambda kv: (-kv[1], kv[0]))),
            "connectorUsers": {k: dict(v.most_common()) for k, v in sorted(connector_users.items())},  # all envs with details
            "externalUsage": {x.id: x.used_by for x in rules.externals if x.used_by},
            # providers in front of GKE; "rules" only when the host firewall was read
            "edge": [{**e.public(), **({"rules": [{"name": n, "ranges": k} for n, k in sorted(edge_rules[e.id])]}
                                       if fw is not None else {})} for e in rules.edge],
            # false when the firewall or any cluster describe failed: the diagram then won't claim "no direct path"
            "firewallRead": fw is not None and not failed_clusters,
        },
    }
    snap["teams"] = build_teams(snap, rules, owners)
    have = {t["id"] for t in snap["teams"]}
    snap["departments"] = [{**d, "teams": [t for t in d["teams"] if t in have]} for d in rules.departments]
    attach_contacts(snap, rules.contacts)
    snap["ownershipFixes"] = ownership.fixes(snap)
    snap["findings"] = findings.build(snap, rules.findings)
    snap["posture"] = findings.posture(snap)
    snap["graph"] = graph.build(snap)
    return snap
