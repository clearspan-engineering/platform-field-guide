"""Dependency graph for the Blast radius view, built from a normalized snapshot.

Edges point from the dependent to what it depends on ("src needs dst"). Three kinds:
  in   containment: a resource lives in a project, a namespace runs on a cluster
  cfg  a fact from resource config: meshed namespace -> the cluster's Istio, function -> VPC connector / Pub/Sub topic (trigger or a topic path in
       an env var) / Secret Manager secret, SQL replica -> primary,
       Kubernetes load balancer -> namespace
  inf  inferred from names (same app domain + environment), drawn dashed like the other views

Env/domain decisions stay here, not in the browser.
"""
from __future__ import annotations

DATA_KINDS = ("sql", "redis", "spanner")
SERVICE_KINDS = ("fn", "run", "sql", "redis", "spanner", "composer", "gae")
NONPROD_EXCLUDE = {"prod", "prod-prev", "shared", "sandbox"}


def build(S: dict) -> dict:
    projects, clusters = S["projects"], S["clusters"]
    shared_doms = {d["id"] for d in S["domains"] if d.get("shared")}
    unlinked = set(S["meta"].get("diagram", {}).get("unlinkedProjects", []))
    nodes: dict[str, dict] = {}
    edges: set[tuple[str, str, str, str]] = set()

    def node(nid, kind, name, project=None, env=None, domain=None, sub=None):
        if nid not in nodes:
            n = {"k": kind, "n": name}
            for key, v in (("p", project), ("env", env), ("dom", domain), ("sub", sub)):
                if v not in (None, ""):
                    n[key] = v
            nodes[nid] = n
        return nid

    def edge(src, dst, kind, why):
        if src != dst:
            edges.add((src, dst, kind, why))

    # ---------------------------------------------------------------- projects and their services
    for pid, P in projects.items():
        pn = node(f"project:{pid}", "project", pid, env=P["env"], domain=P["domain"])
        for k in SERVICE_KINDS:
            for it in P["services"].get(k, []):
                sub = it.get("region", "")
                if k == "sql" and it.get("version"):
                    sub = f"{it['version']} · {sub}"
                elif k == "redis" and it.get("tier"):
                    sub = f"{it['tier']} {it.get('sizeGb') or ''} GB · {sub}"
                elif k == "fn" and it.get("trigger"):
                    sub = f"{it['trigger']} · {sub}"
                rid = node(f"{k}:{pid}/{it['name']}", k, it["name"], pid, P["env"], P["domain"], sub)
                edge(rid, pn, "in", "runs in project")

    sql_by_name: dict[str, list[str]] = {}
    for nid, n in nodes.items():
        if n["k"] == "sql":
            sql_by_name.setdefault(n["n"], []).append(nid)

    for pid, P in projects.items():
        for it in P["services"].get("fn", []):
            fid = f"fn:{pid}/{it['name']}"
            if it.get("vpcConnector"):
                c = node(f"connector:{it['vpcConnector']}", "connector", it["vpcConnector"], sub="Serverless VPC Access")
                edge(fid, c, "cfg", "egress via VPC connector")
            if it.get("topic"):
                t = node(f"topic:{pid}/{it['topic']}", "topic", it["topic"], pid, P["env"], P["domain"], "Pub/Sub topic")
                edge(fid, t, "cfg", "triggered by topic")
            # Topic and secret paths come straight from the function's config, so these are cfg edges too
            for ref in it.get("publishes", []):
                tp, tn = ref.split("/", 1)
                TP = projects.get(tp, {})
                t = node(f"topic:{tp}/{tn}", "topic", tn, tp, TP.get("env"), TP.get("domain"), "Pub/Sub topic")
                edge(fid, t, "cfg", "publishes to topic (env var)")
            for ref in it.get("secrets", []):
                sp, sn = ref.split("/", 1)
                SP = projects.get(sp, {})
                label = f"secret {sn}" if sn.startswith("#") else sn      # '#<hash>' in snapshots before 2026-11-13
                s = node(f"secret:{sp}/{sn}", "secret", label, sp or None, SP.get("env"), SP.get("domain"), "Secret Manager")
                edge(fid, s, "cfg", "reads secret")
        for it in P["services"].get("sql", []):
            m = it.get("replicaOf")
            if m:
                cands = sql_by_name.get(m, [])
                tgt = next((c for c in cands if c.startswith(f"sql:{pid}/")), cands[0] if cands else None)
                if tgt:
                    edge(f"sql:{pid}/{it['name']}", tgt, "cfg", "read replica of")

    # ---------------------------------------------------------------- clusters and namespaces
    ns_by_project: dict[tuple[str, str], list[str]] = {}
    for c in clusters:
        cid = node(f"cluster:{c['project']}/{c['name']}", "cluster", c["name"], c["project"], c["env"],
                   sub=f"{c['location']} · {c['nodePools']} node pools")
        if f"project:{c['project']}" in nodes:
            edge(cid, f"project:{c['project']}", "in", "runs in project")
        for ns, v in c["namespaces"].items():
            if v["system"]:
                continue
            nid = node(f"ns:{c['project']}/{c['name']}/{ns}", "ns", ns, c["project"], v["env"], v["domain"],
                       f"{c['name']} · {v['deploy'] + v['sts']} workloads")
            edge(nid, cid, "in", "runs on cluster")
            ns_by_project.setdefault((c["project"], ns), []).append(nid)
            # Sidecar injection label is a config fact: the namespace's traffic goes through this cluster's mesh
            if v.get("mesh") and "istio" in c.get("tools", {}):
                vers = c["tools"]["istio"].get("versions") or []
                tid = node(f"tool:{c['project']}/{c['name']}/istio", "tool", f"Istio · {c['name']}", c["project"], c["env"],
                           sub="istiod " + ", ".join(vers) if vers else "Istio mesh")
                edge(tid, cid, "in", "runs on cluster")
                edge(nid, tid, "cfg", "sidecar injection (namespace label)")

    # Kubernetes Service load balancers front a namespace (forwarding-rule description names the service)
    for pid, P in projects.items():
        for lb in P["lbs"].get("k8s", []):
            ns = lb["service"].split("/")[0]
            targets = ns_by_project.get((pid, ns))
            if not targets:
                continue  # system namespace (istio, nginx) or not in the inventory
            lid = node(f"lb:{pid}/{lb['service']}", "lb", lb["service"], pid, projects[pid]["env"],
                       sub=("external" if lb["external"] else "internal") + f" L4 LB · {lb['region']}")
            edge(lid, f"project:{pid}", "in", "runs in project")
            for t in targets:
                edge(lid, t, "cfg", "load balancer for service")

    # ---------------------------------------------------------------- inferred: namespace -> team project
    def candidates(ns_env: str, cluster_env: str, dom: str) -> list[str]:
        same = [p for p, P in projects.items() if P["domain"] == dom and p not in unlinked
                and any(P["services"].get(k) for k in SERVICE_KINDS)]
        if cluster_env == "prod":
            return [p for p in same if projects[p]["env"] == "prod"]
        if cluster_env == "non-prod":
            np_ = [p for p in same if projects[p]["env"] not in NONPROD_EXCLUDE]
            return [p for p in np_ if projects[p]["env"] == ns_env] or np_
        return []

    for c in clusters:
        for ns, v in c["namespaces"].items():
            dom = v.get("domain")
            if v["system"] or not dom or dom in shared_doms or dom == "platform":
                continue
            nid = f"ns:{c['project']}/{c['name']}/{ns}"
            for p in candidates(v["env"], c["env"], dom):
                stores = [f"{k}:{p}/{it['name']}" for k in DATA_KINDS for it in projects[p]["services"].get(k, [])]
                for s in stores:
                    edge(nid, s, "inf", "same app and environment (by name)")
                if not stores:
                    edge(nid, f"project:{p}", "inf", "same app and environment (by name)")

    # inferred: namespace -> external SaaS over PSC (overrides externals[].used_by, prod)
    net = S.get("network", {})
    for x in net.get("psc", []):
        pid = f"psc:{x['external']}/{x['target']}"
        if pid in nodes:
            nodes[pid]["count"] += x["count"]
            continue
        node(pid, "psc", f"{x['name']} · {x['target']}", net.get("vpcHost"), x["env"], sub="PSC endpoints")
        nodes[pid]["count"] = x["count"]
        if f"project:{net.get('vpcHost')}" in nodes:
            edge(pid, f"project:{net['vpcHost']}", "in", "endpoints in Shared VPC host")
    # used_by names the prod target (ecom -> ecom-prod); the same app's other envs are <base>-<env> (ecom-qa, ecom-load)
    for xid, usage in net.get("externalUsage", {}).items():
        for dom, target in usage.items():
            base = target[:-len("-prod")] if target.endswith("-prod") else target
            by_env: dict[str, list[str]] = {}
            for x in net.get("psc", []):
                if x["external"] == xid and (x["target"] == target or x["target"].startswith(base + "-")):
                    by_env.setdefault(x["env"], [])
                    if f"psc:{xid}/{x['target']}" not in by_env[x["env"]]:
                        by_env[x["env"]].append(f"psc:{xid}/{x['target']}")
            nonprod = [p for e, ps in by_env.items() if e not in NONPROD_EXCLUDE for p in ps]
            for c in clusters:
                for ns, v in c["namespaces"].items():
                    if v["system"] or v.get("domain") != dom:
                        continue
                    if c["env"] == "prod":
                        tgts = by_env.get("prod", [])
                    elif c["env"] == "non-prod":
                        tgts = by_env.get(v["env"]) or nonprod
                    else:
                        tgts = []
                    if not tgts and c["env"] in ("prod", "non-prod"):
                        tgts = by_env.get("shared", [])   # one endpoint for every environment (commercetools)
                    for t in tgts:
                        edge(f"ns:{c['project']}/{c['name']}/{ns}", t, "inf", "app uses this SaaS (overrides.yaml)")
    for n in nodes.values():
        if n["k"] == "psc":
            n["sub"] = f"{n.pop('count')} PSC endpoints"

    return {"nodes": nodes, "edges": [list(e) for e in sorted(edges)]}
