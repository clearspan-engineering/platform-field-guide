"""What changed between two snapshots."""
from __future__ import annotations

import statistics
from datetime import date

from . import redact

SIZE_FIELDS = {"sql": ("version", "tier", "ha"), "redis": ("tier", "sizeGb", "version"),
               # updateTime is left out on purpose: every redeploy would show up as a change
               "fn": ("state", "ingress", "serviceAccount", "runtime", "maxInstances", "memory")}


def _norm(kind: str, field: str, value):
    """Compare like with like: snapshots from before 2026-11-12 carry SA emails, newer ones the redacted label."""
    if kind == "fn" and field == "serviceAccount" and isinstance(value, str):
        return redact.service_account(value)
    return value


def _c(kind, category, project, name, detail="", env=""):
    return {"change": kind, "category": category, "project": project, "name": name, "detail": detail, "env": env}


def _workload_names(a: dict, b: dict, cap: int = 5) -> str:
    """' (+x, −y)' for app workloads (Deployments/StatefulSets) added/removed in a namespace.

    Empty when either side has no workload list (snapshots before 2026-11-13) or nothing changed by name.
    DaemonSets are left out, as in the counts."""
    if "workloads" not in a or "workloads" not in b:
        return ""
    names = lambda v: {w["name"] for w in v["workloads"] if w["k"] != "ds"}
    na, nb = names(a), names(b)
    fmt = lambda sign, xs: [f"{sign}{x}" for x in sorted(xs)[:cap]] + ([f"{sign}{len(xs) - cap} more"] if len(xs) > cap else [])
    parts = fmt("+", nb - na) + fmt("−", na - nb)
    return f" ({', '.join(parts)})" if parts else ""


def diff(old: dict | None, new: dict) -> dict:
    out = {"from": (old or {}).get("meta", {}).get("snapshotDate"), "to": new["meta"]["snapshotDate"], "changes": []}
    if not old:
        out["note"] = "No previous snapshot; this is the baseline."
        out["summary"] = {}
        return out
    ch = out["changes"]
    op, np_ = old.get("projects", {}), new.get("projects", {})

    for p in sorted(set(np_) - set(op)):
        ch.append(_c("added", "project", p, p, env=np_[p]["env"]))
    for p in sorted(set(op) - set(np_)):
        ch.append(_c("removed", "project", p, p, env=op[p]["env"]))

    for p in sorted(set(op) | set(np_)):
        env = (np_.get(p) or op.get(p))["env"]
        os_, ns_ = (op.get(p) or {}).get("services", {}), (np_.get(p) or {}).get("services", {})
        for kind in sorted(set(os_) | set(ns_)):
            a = {x["name"]: x for x in os_.get(kind, [])}
            b = {x["name"]: x for x in ns_.get(kind, [])}
            for n in sorted(set(b) - set(a)):
                ch.append(_c("added", kind, p, n, env=env))
            for n in sorted(set(a) - set(b)):
                ch.append(_c("removed", kind, p, n, env=env))
            for n in sorted(set(a) & set(b)):
                diffs = [f"{f}: {_norm(kind, f, a[n].get(f))} → {_norm(kind, f, b[n].get(f))}" for f in SIZE_FIELDS.get(kind, ())
                         if a[n].get(f) is not None and b[n].get(f) is not None
                         and _norm(kind, f, a[n].get(f)) != _norm(kind, f, b[n].get(f))]
                if diffs:
                    ch.append(_c("changed", kind, p, n, "; ".join(diffs), env=env))

    # Tools found via DaemonSets only show up once both snapshots collected DaemonSets
    same_kinds = old.get("meta", {}).get("daemonSets") == new.get("meta", {}).get("daemonSets")
    oc = {(c["project"], c["name"]): c for c in old.get("clusters", [])}
    nc = {(c["project"], c["name"]): c for c in new.get("clusters", [])}
    for k in sorted(set(nc) - set(oc)):
        ch.append(_c("added", "cluster", k[0], k[1], env=nc[k]["env"]))
    for k in sorted(set(oc) - set(nc)):
        ch.append(_c("removed", "cluster", k[0], k[1], env=oc[k]["env"]))
    for k in sorted(set(oc) & set(nc)):
        a, b = oc[k], nc[k]
        if a.get("nodePools") != b.get("nodePools"):
            ch.append(_c("changed", "cluster", k[0], k[1], f"node pools: {a.get('nodePools')} → {b.get('nodePools')}", b["env"]))
        ai, bi = a.get("ingressFrom"), b.get("ingressFrom")
        if ai is not None and bi is not None:
            ea, eb = sorted(ai["edges"]), sorted(bi["edges"])
            if ea != eb:
                ch.append(_c("changed", "cluster", k[0], k[1], f"reachable via: {', '.join(ea) or 'none'} → {', '.join(eb) or 'none'}", b["env"]))
            if ai["open"] != bi["open"]:
                ch.append(_c("changed", "cluster", k[0], k[1],
                             f"open to 0.0.0.0/0 on 443: {', '.join(ai['open']) or 'no'} → {', '.join(bi['open']) or 'no'}", b["env"]))
        at, bt = a.get("tools"), b.get("tools")
        if at is not None and bt is not None and same_kinds:  # older snapshots have no tools; don't report them all as added
            for t in sorted(set(bt) - set(at)):
                ch.append(_c("added", "shared", k[0], f"{k[1]} › {t}", ", ".join(bt[t].get("versions", [])), b["env"]))
            for t in sorted(set(at) - set(bt)):
                ch.append(_c("removed", "shared", k[0], f"{k[1]} › {t}", "", b["env"]))
            for t in sorted(set(at) & set(bt)):
                va, vb = at[t].get("versions"), bt[t].get("versions")
                if va and vb and va != vb:
                    ch.append(_c("changed", "shared", k[0], f"{k[1]} › {t}", f"version: {', '.join(va)} → {', '.join(vb)}", b["env"]))
        an = {n: v for n, v in a["namespaces"].items() if not v.get("system")}
        bn = {n: v for n, v in b["namespaces"].items() if not v.get("system")}
        for n in sorted(set(bn) - set(an)):
            ch.append(_c("added", "namespace", k[0], f"{k[1]} › {n}", env=bn[n]["env"]))
        for n in sorted(set(an) - set(bn)):
            ch.append(_c("removed", "namespace", k[0], f"{k[1]} › {n}", env=an[n]["env"]))
        for n in sorted(set(an) & set(bn)):
            wa, wb = an[n]["deploy"] + an[n]["sts"], bn[n]["deploy"] + bn[n]["sts"]
            names = _workload_names(an[n], bn[n])
            if wa != wb or names:
                ch.append(_c("changed", "namespace", k[0], f"{k[1]} › {n}", f"workloads: {wa} → {wb}{names}", bn[n]["env"]))
            ta, tb = an[n].get("team"), bn[n].get("team")
            if ta != tb:      # owner label changed, or overrides.yaml now assigns it
                ch.append(_c("changed", "namespace", k[0], f"{k[1]} › {n}", f"team: {ta or 'none'} → {tb or 'none'}", bn[n]["env"]))

    # findings: new ones are "added", ones that went away are "removed" (resolved). Only when both snapshots have them.
    of, nf = old.get("findings"), new.get("findings")
    if of is not None and nf is not None:
        a, b = {f["id"]: f for f in of}, {f["id"]: f for f in nf}
        to = date.fromisoformat(out["to"])

        def tag(c, f, **extra):   # team and severity let the Overview count new/resolved per team without guessing
            c.update({"team": f.get("team") or "", "sev": f["sev"], **extra})
            return c
        for k in sorted(set(b) - set(a)):
            ch.append(tag(_c("added", "finding", b[k].get("project", ""), b[k]["title"], f"{b[k]['sev']} · {b[k]['rule']}", b[k].get("env", "")), b[k]))
        days = []
        for k in sorted(set(a) - set(b)):
            fs = a[k].get("firstSeen")
            extra = {}
            if fs and not a[k].get("accepted"):
                extra["daysOpen"] = (to - date.fromisoformat(fs)).days
                days.append(extra["daysOpen"])
            ch.append(tag(_c("removed", "finding", a[k].get("project", ""), a[k]["title"], f"resolved · {a[k]['rule']}", a[k].get("env", "")), a[k], **extra))
        out["findingStats"] = {"new": len(set(b) - set(a)), "resolved": len(set(a) - set(b)),
                               "medianDaysToResolve": statistics.median(days) if days else None, "resolvedWithAge": len(days)}
        for k in sorted(set(a) & set(b)):
            was, now = a[k].get("accepted"), b[k].get("accepted")
            if bool(was) != bool(now):
                d = f"accepted by {now['owner']}: {now['reason']}" if now else "acceptance removed or expired"
                ch.append(_c("changed", "finding", b[k].get("project", ""), b[k]["title"], d, b[k].get("env", "")))
            elif a[k]["sev"] != b[k]["sev"]:
                ch.append(_c("changed", "finding", b[k].get("project", ""), b[k]["title"], f"severity: {a[k]['sev']} → {b[k]['sev']}", b[k].get("env", "")))

    summary: dict = {}
    for c in ch:
        summary.setdefault(c["change"], 0)
        summary[c["change"]] += 1
    out["summary"] = summary
    return out
