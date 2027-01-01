"""GKE workload lists per namespace (search, details panel) and the named workload changes in the diff."""
import copy

from footprint.diff import diff
from footprint.model import normalize

from test_pipeline import RULES
from test_shared import NS, cluster, raw_with_tools


def test_namespace_lists_its_workloads():
    raw = raw_with_tools()
    raw["k8s"].append({"assetType": "apps.k8s.io/Deployment", "name": NS("mktg-coupon") + "/apps/deployments/coupon-api",
                       "displayName": "coupon-api", "createTime": "2026-10-30T16:58:10Z",
                       "labels": {"app.kubernetes.io/version": "2.1", "helm.sh/chart": "coupon-api-0.4.0",
                                  "owner": "someone_at_example.com"}})
    c = cluster(normalize(raw, RULES, snapshot_date="2026-11-13"))
    ws = c["namespaces"]["mktg-coupon"]["workloads"]
    assert [w["name"] for w in ws] == ["coupon", "coupon-api"]
    # only version, chart and created date are kept from the labels (others can name people)
    assert ws[1] == {"k": "deploy", "name": "coupon-api", "version": "2.1", "chart": "coupon-api-0.4.0", "created": "2026-10-30"}
    # DaemonSets are listed, after the app workloads, but still not counted
    log = c["namespaces"]["logging"]
    assert [(w["k"], w["name"]) for w in log["workloads"]] == [("sts", "loki-distributor"), ("ds", "promtail")]
    assert (log["deploy"], log["sts"]) == (0, 1)


def test_workload_lists_dont_add_namespaces():
    raw = raw_with_tools()
    raw["k8s"].append({"assetType": "apps.k8s.io/DaemonSet", "name": NS("ghost") + "/apps/daemonsets/agent", "displayName": "agent"})
    assert "ghost" not in cluster(normalize(raw, RULES, snapshot_date="2026-11-13"))["namespaces"]


def test_workload_lists_are_deterministic():
    raw = raw_with_tools()
    a = normalize(raw, RULES, snapshot_date="2026-11-13")
    rev = copy.deepcopy(raw)
    rev["k8s"].reverse()
    assert cluster(a)["namespaces"] == cluster(normalize(rev, RULES, snapshot_date="2026-11-13"))["namespaces"]


def _ns_changes(d):
    return [c["detail"] for c in d["changes"] if c["category"] == "namespace" and c["name"].endswith("mktg-coupon")]


def test_diff_names_added_and_removed_workloads():
    old = normalize(raw_with_tools(), RULES, snapshot_date="2026-11-13")
    raw = raw_with_tools()
    raw["k8s"] = [r for r in raw["k8s"] if not r["name"].endswith("/deployments/coupon")]
    raw["k8s"] += [{"assetType": "apps.k8s.io/Deployment", "name": NS("mktg-coupon") + f"/apps/deployments/{n}", "displayName": n}
                   for n in ("coupon-v2", "coupon-worker")]
    new = normalize(raw, RULES, snapshot_date="2026-11-14")
    assert _ns_changes(diff(old, new)) == ["workloads: 1 → 2 (+coupon-v2, +coupon-worker, −coupon)"]
    # a rename with the same count is still a change
    raw["k8s"] = [r for r in raw["k8s"] if not r["name"].endswith("/coupon-worker")]
    assert _ns_changes(diff(old, normalize(raw, RULES, snapshot_date="2026-11-14"))) == ["workloads: 1 → 1 (+coupon-v2, −coupon)"]


def test_diff_against_snapshot_without_workload_lists():
    old = normalize(raw_with_tools(), RULES, snapshot_date="2026-11-12")
    for c in old["clusters"]:
        for v in c["namespaces"].values():
            v.pop("workloads", None)
    assert _ns_changes(diff(old, normalize(raw_with_tools(), RULES, snapshot_date="2026-11-13"))) == []
