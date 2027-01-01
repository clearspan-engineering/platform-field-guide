"""Findings: rule checks over a normalized snapshot (Overview tab, team Findings panel, Changes).

The *checks* live here. The *policy* lives in overrides.yaml under `findings:`:
  rules:   per rule, `enabled` and `severity` (one level, or {prod: .., other: ..}); unset = the default in code
  ignore:  accepted findings: {id, reason, owner, until?}. Accepted findings stay in the snapshot with an
           `accepted` block (shown separately, never silently dropped); past `until` they come back as normal.
  eol_versions / deprecated_runtimes: hand-kept facts the rules use.

Each finding has a stable `id`, so the diff can report new / resolved / accepted day to day.
Judgement lives here, not in the browser, like env and domain decisions.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date

SEV_RANK = {"high": 0, "medium": 1, "low": 2}
# Every rule id the code can emit. overrides.yaml `findings.rules` may only name these.
RULE_IDS = ("open-internet", "deprecated-tool", "version-drift", "no-owner", "not-meshed", "fn-ingress-all",
            "fn-not-active", "deprecated-runtime", "stage-in-prod", "no-ha", "eol-version", "unknown-consumer")


def check_config(cfg: dict | None) -> None:
    """Fail the run on policy mistakes instead of silently ignoring them."""
    cfg = cfg or {}
    for rid, pol in (cfg.get("rules") or {}).items():
        if rid not in RULE_IDS:
            raise ValueError(f"findings.rules: unknown rule '{rid}' (known: {', '.join(RULE_IDS)})")
        sev = (pol or {}).get("severity")
        levels = [sev] if isinstance(sev, str) else list((sev or {}).values())
        if isinstance(sev, dict) and set(sev) - {"prod", "other"}:
            raise ValueError(f"findings.rules.{rid}.severity: keys must be 'prod' and/or 'other'")
        for lv in levels:
            if lv not in SEV_RANK:
                raise ValueError(f"findings.rules.{rid}.severity: '{lv}' is not one of high, medium, low")
    for i, e in enumerate(cfg.get("ignore") or []):
        if not isinstance(e, dict) or not e.get("id") or not e.get("reason") or not e.get("owner"):
            raise ValueError(f"findings.ignore[{i}]: needs id, reason and owner (and optionally until: YYYY-MM-DD)")
        if e.get("until"):
            date.fromisoformat(str(e["until"]))


def _severity(pol: dict, env: str | None, default: str) -> str:
    sev = (pol or {}).get("severity")
    if isinstance(sev, str):
        return sev
    if isinstance(sev, dict):
        return sev.get("prod" if env == "prod" else "other", default)
    return default
SHOWN_ENVS = {"prod", "prod-prev", "non-prod", "shared"}    # clusters the Shared tab shows (no sandbox)


def _modal_versions(clusters: list[dict]) -> dict[str, str]:
    """Most common version string per shared tool, over the clusters the Shared tab shows (ties: lowest string)."""
    by: dict = defaultdict(Counter)
    for c in clusters:
        if "composer" in c["name"] or c["env"] not in SHOWN_ENVS:
            continue
        for tid, x in (c.get("tools") or {}).items():
            if x.get("versions"):
                by[tid][", ".join(x["versions"])] += 1
    return {t: min(cnt.items(), key=lambda kv: (-kv[1], kv[0]))[0] for t, cnt in by.items()}


def build(S: dict, cfg: dict | None = None) -> list[dict]:
    cfg = cfg or {}
    P, clusters = S["projects"], S["clusters"]
    tool_name = {t["id"]: t["name"] for t in S.get("sharedTools", [])}
    dname = {d["id"]: d["name"] for d in S["domains"]}
    eol = [(re.compile(e["match"]), e.get("note", "")) for e in cfg.get("eol_versions", [])]
    old_rt = [re.compile(x) for x in cfg.get("deprecated_runtimes", [])]
    policy = cfg.get("rules") or {}
    today = S["meta"].get("snapshotDate") or date.today().isoformat()   # snapshot date keeps output deterministic
    accepts = {e["id"]: e for e in cfg.get("ignore") or []}
    used: set = set()
    out: list[dict] = []

    def add(fid, rule, sev, title, detail, *, team=None, project=None, cluster=None, env=None, link=None):
        pol = policy.get(rule) or {}
        if pol.get("enabled") is False:
            return
        f = {"id": fid, "rule": rule, "sev": _severity(pol, env, sev), "title": title, "detail": detail}
        for k, v in (("team", team), ("project", project), ("cluster", cluster), ("env", env), ("link", link)):
            if v:
                f[k] = v
        a = accepts.get(fid)
        if a:
            used.add(fid)
            until = str(a["until"]) if a.get("until") else None
            if until and until < today:
                f["acceptExpired"] = until          # acceptance lapsed: it's a normal finding again
            else:
                f["accepted"] = {"reason": a["reason"], "owner": a["owner"], **({"until": until} if until else {})}
        out.append(f)

    cl_team = lambda c: P.get(c["project"], {}).get("team")
    team_ids = {t["id"] for t in S.get("teams", [])}

    def ns_team(v: dict) -> str | None:   # owner group, else the app's "no owner" entry (as on the Teams tab)
        return v.get("team") or (f"domain:{v['domain']}" if f"domain:{v.get('domain')}" in team_ids else None)

    # ---------------------------------------------------------------- internet exposure (config facts)
    for c in clusters:
        for rule_name in (c.get("ingressFrom") or {}).get("open", []):
            add(f"open-internet:{c['project']}/{c['name']}/{rule_name}", "open-internet", "high",
                f"{c['name']} accepts 443 from the whole internet",
                f"VPC firewall rule {rule_name} admits 0.0.0.0/0 (or a public block that wide) to this cluster's nodes, "
                "bypassing configured edge providers.", team=cl_team(c), project=c["project"], cluster=c["name"], env=c["env"],
                link="#architecture")

    # ---------------------------------------------------------------- shared tools
    modal = _modal_versions(clusters)
    drift: dict = defaultdict(list)
    seen_versions: dict = defaultdict(set)
    for c in clusters:
        if "composer" in c["name"] or c["env"] not in SHOWN_ENVS:
            continue
        tools = c.get("tools") or {}
        for tid, x in tools.items():
            v = ", ".join(x.get("versions") or [])
            if v:
                seen_versions[tid].add(v)
            if v and tid in modal and v != modal[tid]:
                drift[tid].append(f"{c['name']} {v}")
        ls = tools.get("log-shippers", {}).get("versions") or []
        if any(v.startswith("promtail") for v in ls):
            add(f"promtail:{c['project']}/{c['name']}", "deprecated-tool", "medium" if c["env"] == "prod" else "low",
                f"{c['name']} ships logs with Promtail",
                f"{', '.join(ls)}. Grafana has deprecated Promtail in favour of Alloy, which every other cluster runs.",
                team=cl_team(c), project=c["project"], cluster=c["name"], env=c["env"], link="#shared/log-shippers")
    for tid, outliers in sorted(drift.items()):
        add(f"drift:{tid}", "version-drift", "low", f"{tool_name.get(tid, tid)}: {len(seen_versions[tid])} versions in use",
            f"Most clusters run {modal[tid]}; differs on " + "; ".join(sorted(outliers)) + ".",
            team="platform-team", env="shared", link=f"#shared/{tid}")

    # ---------------------------------------------------------------- ownership
    for t in S.get("teams", []):
        if t.get("unowned"):
            d = t["domains"][0]
            add(f"no-owner:{d}", "no-owner", "medium", f"{dname.get(d, d)} has no owner group",
                f"{len(t['projects'])} projects and {len(t['namespaces'])} namespaces, but no namespace carries an `owner` "
                "label naming a team group. Add owner labels, or map the app in teams.domains.",
                team=t["id"], env="shared", link=f"#teams/{t['id']}")
        elif not t.get("groups"):
            # owned only through overrides.yaml (teams.domains / teams.namespaces): no group anyone can be paged through
            add(f"no-group:{t['id']}", "no-owner", "low", f"{t['name']} has no owner group",
                "Ownership is set in overrides.yaml, not by an `owner` label, so there is no Google group to contact. "
                "Label its namespaces with the team's group" + (" (it has no namespaces: record the group in overrides.yaml)."
                                                                 if not t["namespaces"] else "."),
                team=t["id"], env="shared", link=f"#teams/{t['id']}")
    for c in clusters:
        for ns, v in c["namespaces"].items():
            if v.get("ownerLabel"):
                add(f"owner-person:{c['project']}/{c['name']}/{ns}", "no-owner", "low",
                    f"{ns} is owned by a person, not a group",
                    f"owner label is `{v['ownerLabel']}` on {c['name']}. Use the team's Google group so ownership survives people moving.",
                    team=ns_team(v), project=c["project"], cluster=c["name"], env=v["env"],
                    link=f"#blast/ns:{c['project']}/{c['name']}/{ns}")

    # ---------------------------------------------------------------- mesh membership
    for c in clusters:
        if "istio" not in (c.get("tools") or {}):
            continue
        # app namespaces, plus any namespace an app team owns even if its name doesn't match an app (loyalty-stage)
        cand = set(c.get("tenants", [])) | {n for n, v in c["namespaces"].items()
                                            if not v["system"] and v.get("team") and v["team"] != "platform-team"}
        for ns in sorted(cand):
            v = c["namespaces"][ns]
            if not v.get("mesh"):
                add(f"not-meshed:{c['project']}/{c['name']}/{ns}", "not-meshed", "low", f"{ns} is outside the mesh on {c['name']}",
                    "The cluster runs Istio but this namespace has no sidecar-injection label, so it gets no mTLS or mesh "
                    "telemetry. Fine if intended.", team=ns_team(v), project=c["project"], cluster=c["name"], env=v["env"],
                    link=f"#blast/ns:{c['project']}/{c['name']}/{ns}")

    # ---------------------------------------------------------------- per project
    for pid, Pj in sorted(P.items()):
        env, team, s = Pj["env"], Pj.get("team"), Pj["services"]
        prod = env == "prod"
        fns = s.get("fn", [])
        open_fns = [f["name"] for f in fns if f.get("ingress") == "all"]
        if open_fns:
            add(f"fn-ingress-all:{pid}", "fn-ingress-all", "medium" if prod else "low",
                f"{len(open_fns)} function{'s' if len(open_fns) > 1 else ''} in {pid} accept traffic from anywhere",
                "Ingress setting is 'all'. Whether they also allow unauthenticated calls depends on their IAM invoker "
                "policy, which isn't collected yet. Examples: " + ", ".join(sorted(open_fns)[:5]) + ("…" if len(open_fns) > 5 else ""),
                team=team, project=pid, env=env, link=f"#teams/{team}" if team else "#inventory")
        for f in fns:
            if f.get("state") and f["state"] != "ACTIVE":
                add(f"fn-state:{pid}/{f['name']}", "fn-not-active", "medium" if prod else "low",
                    f"{f['name']} is {f['state']}", f"Cloud Function in {pid} is not ACTIVE; it may be failing to deploy or serve.",
                    team=team, project=pid, env=env, link=f"#blast/fn:{pid}/{f['name']}")
            rt = f.get("runtime") or ""
            if rt and any(r.search(rt) for r in old_rt):
                add(f"runtime:{pid}/{f['name']}", "deprecated-runtime", "medium" if prod else "low",
                    f"{f['name']} runs {rt}", "This runtime is end of life or close to it (findings.deprecated_runtimes).",
                    team=team, project=pid, env=env, link=f"#blast/fn:{pid}/{f['name']}")
        stage = [i["name"] for k in ("sql", "redis") for i in s.get(k, []) if "stage" in i["name"]]
        stage_lbs = [l["service"] for l in Pj["lbs"].get("k8s", []) if "stage" in l["service"]]
        if prod and (stage or stage_lbs):
            parts = ([", ".join(stage)] if stage else []) + ([f"{len(stage_lbs)} stage load balancers"] if stage_lbs else [])
            add(f"stage-in-prod:{pid}", "stage-in-prod", "low", f"Stage resources in prod project {pid}",
                "; ".join(parts) + ". Mixes environments in prod IAM, quotas and billing.", team=team, project=pid, env=env,
                link=f"#teams/{team}" if team else "#inventory")
        for i in s.get("sql", []):
            if prod and i.get("ha") is False and not i.get("replicaOf") and "stage" not in i["name"]:
                add(f"sql-zonal:{pid}/{i['name']}", "no-ha", "medium", f"Prod Cloud SQL {i['name']} has no HA",
                    f"{i.get('version', '')} zonal instance: a zone outage takes it down until failover by hand.",
                    team=team, project=pid, env=env, link=f"#blast/sql:{pid}/{i['name']}")
            for rx, note in eol:
                if i.get("version") and rx.search(i["version"]):
                    add(f"eol:{pid}/{i['name']}", "eol-version", "medium" if prod else "low",
                        f"{i['name']} runs {i['version']}", note, team=team, project=pid, env=env,
                        link=f"#blast/sql:{pid}/{i['name']}")
        basic = [i["name"] for i in s.get("redis", []) if i.get("tier") == "BASIC" and "stage" not in i["name"]]
        if prod and basic:
            add(f"redis-basic:{pid}", "no-ha", "low", f"{len(basic)} prod Redis on the Basic tier in {pid}",
                "Basic has no replica: maintenance or a node failure flushes the cache and drops connections. "
                + ", ".join(basic), team=team, project=pid, env=env, link=f"#teams/{team}" if team else "#inventory")

    # ---------------------------------------------------------------- hand-kept
    for pid in S["meta"].get("diagram", {}).get("unlinkedProjects", []):
        if pid in P:
            add(f"unknown-consumer:{pid}", "unknown-consumer", "low", f"No known consumer for {pid}",
                (P[pid].get("note") or "Nothing in the inventory links to it.") + " A decommission candidate if nothing connects.",
                team=P[pid].get("team"), project=pid, env=P[pid]["env"], link=f"#blast/project:{pid}")

    out.sort(key=lambda f: (SEV_RANK[f["sev"]], f["rule"], f["id"]))
    # accepted ids that matched nothing (fixed, renamed, or a typo): shown on the Overview so the list stays clean
    S["meta"]["findingsUnusedAccepts"] = sorted(set(accepts) - used)
    return out


# ---------------------------------------------------------------- partial runs
# Rules whose input comes from a per-project detail lookup, by finding-id prefix. When that lookup fails, the fields
# the rule checks (SQL version/HA, Redis tier, function ingress/state/runtime, cluster ingress) are simply missing,
# so the rule stays silent. Without carry_over() the diff would call every such finding "resolved" and the next good
# run would call it "new" again.
DETAIL_DEPENDENT = {"eol": "sql", "sql-zonal": "sql", "redis-basic": "redis",
                    "fn-ingress-all": "functions", "fn-state": "functions", "runtime": "functions",
                    "open-internet": "clusters"}


def carry_over(prev: dict | None, snap: dict) -> int:
    """Copy findings from prev that this run could not re-check (their lookup failed) into snap, marked "stale".
    Returns how many were carried. A finding carried twice keeps the date it was last actually seen."""
    failed = snap["meta"].get("failedLookups") or []
    if not prev or not failed or prev.get("findings") is None or snap.get("findings") is None:
        return 0
    bad = {tuple(x.split("/", 1)) for x in failed}
    firewalls_failed = any(kind == "firewalls" for kind, _ in bad)   # every cluster's ingress check needs them
    have = {x["id"] for x in snap["findings"]}
    seen = prev["meta"].get("snapshotDate")
    carried = []
    for x in prev["findings"]:
        prefix, _, rest = x["id"].partition(":")
        kind = DETAIL_DEPENDENT.get(prefix)
        if x["id"] in have or not kind:
            continue
        project = rest.split("/", 1)[0]
        if (kind, project) in bad or (kind == "clusters" and firewalls_failed):
            y = dict(x)
            y["stale"] = x.get("stale") or {"lastSeen": seen, "reason": f"{kind} lookup failed"}
            carried.append(y)
    snap["findings"] = snap["findings"] + sorted(carried, key=lambda y: y["id"])
    return len(carried)


OLD_DAYS = 30   # "open a long time" on the Overview (tile, scorecard, trend)


def first_seen(prev: dict | None, snap: dict) -> None:
    """Stamp every finding with firstSeen (snapshot date it first appeared) and ageDays, carried forward from prev.

    A finding prev had without firstSeen (prev predates this field) gets prev's date: it was open at least since then.
    meta.firstSeenFrom is the date tracking effectively starts, so the page can say ages before it are a floor."""
    today = snap["meta"]["snapshotDate"]
    pdate = prev["meta"].get("snapshotDate") if prev else None
    before = {f["id"]: f for f in (prev or {}).get("findings") or []}
    snap["meta"]["firstSeenFrom"] = (prev or {}).get("meta", {}).get("firstSeenFrom") or pdate or today
    for f in snap.get("findings") or []:
        p = before.get(f["id"])
        fs = (p.get("firstSeen") or pdate) if p else today
        f["firstSeen"] = min(fs, today)      # a backfill can sit before prev's stamp
        f["ageDays"] = (date.fromisoformat(today) - date.fromisoformat(f["firstSeen"])).days


# ---------------------------------------------------------------- posture (Overview meters, trend)
def posture(S: dict) -> list[dict]:
    """Prod health ratios for the Overview: [{id, label, ok, total}], fixed order, entries with total 0 left out.
    Each one counts the same population its findings rule looks at, so a meter and its findings agree."""
    P, clusters, F = S["projects"], S["clusters"], S.get("findings") or []
    out: list[dict] = []

    def put(id_, label, ok, total):
        if total:
            out.append({"id": id_, "label": label, "ok": ok, "total": total})

    app_ns = [v for c in clusters for v in c["namespaces"].values() if not v["system"] and v["env"] == "prod"]
    # an owner from overrides.yaml or a `team` label (teamFrom set) isn't a group on the namespace, so it doesn't count here
    put("owner", "Prod app namespaces with an owner group",
        sum(1 for v in app_ns if v.get("team") and not v.get("teamFrom")), len(app_ns))

    meshable = []
    for c in clusters:
        if "istio" not in (c.get("tools") or {}):
            continue
        cand = set(c.get("tenants", [])) | {n for n, v in c["namespaces"].items()
                                            if not v["system"] and v.get("team") and v["team"] != "platform-team"}
        meshable += [c["namespaces"][n] for n in cand if c["namespaces"][n]["env"] == "prod"]
    put("mesh", "Prod tenant namespaces in the mesh", sum(1 for v in meshable if v.get("mesh")), len(meshable))

    prod = {pid: p for pid, p in P.items() if p["env"] == "prod"}
    sql = [(pid, i) for pid, p in sorted(prod.items()) for i in p["services"].get("sql", [])
           if i.get("ha") is not None and not i.get("replicaOf") and "stage" not in i["name"]]
    put("sql-ha", "Prod Cloud SQL with high availability", sum(1 for _, i in sql if i["ha"]), len(sql))
    eol = {x["id"] for x in F if x["rule"] == "eol-version"}
    sqlv = [(pid, i) for pid, p in sorted(prod.items()) for i in p["services"].get("sql", []) if i.get("version")]
    put("sql-supported", "Prod Cloud SQL on a supported version",
        sum(1 for pid, i in sqlv if f"eol:{pid}/{i['name']}" not in eol), len(sqlv))
    redis = [i for p in prod.values() for i in p["services"].get("redis", []) if i.get("tier") and "stage" not in i["name"]]
    put("redis-ha", "Prod Redis on the Standard (HA) tier", sum(1 for i in redis if i["tier"] != "BASIC"), len(redis))
    fns = [x for p in prod.values() for x in p["services"].get("fn", []) if x.get("state")]
    put("fn-active", "Prod Cloud Functions active", sum(1 for x in fns if x["state"] == "ACTIVE"), len(fns))
    return out
