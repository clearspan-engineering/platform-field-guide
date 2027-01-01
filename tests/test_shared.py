"""Shared tab: per-cluster shared tools, mesh tenancy, the Istio graph edge and tool diffs."""
import copy

from footprint.diff import diff
from footprint.model import normalize

from test_pipeline import RULES, mini_raw

C = "//container.googleapis.com/projects/acme-gcp-prod/locations/us-east1/clusters/prod-backend-us-east1"
NS = lambda n: f"{C}/k8s/namespaces/{n}"
CLUSTER = "acme-gcp-prod/prod-backend-us-east1"


def raw_with_tools(promtail=True, loki="3.7.8"):
    raw = mini_raw()
    raw["k8s"] = [r for r in raw["k8s"] if not r["name"].endswith("/namespaces/customer")]
    raw["k8s"] += [
        {"assetType": "k8s.io/Namespace", "name": NS("customer"), "labels": {"istio.io/rev": "default"}},
        {"assetType": "k8s.io/Namespace", "name": NS("mktg-coupon"), "labels": {"istio.io/rev": ""}},
        {"assetType": "apps.k8s.io/Deployment", "name": NS("mktg-coupon") + "/apps/deployments/coupon"},
        {"assetType": "k8s.io/Namespace", "name": NS("tracing")},
        {"assetType": "apps.k8s.io/Deployment", "name": NS("istio-system") + "/apps/deployments/istiod-1-31-0",
         "displayName": "istiod-1-31-0", "labels": {"app.kubernetes.io/version": "1.0.0"}},
        {"assetType": "apps.k8s.io/StatefulSet", "name": NS("logging") + "/apps/statefulsets/loki-distributor",
         "displayName": "loki-distributor", "labels": {"app.kubernetes.io/version": loki}},
        {"assetType": "apps.k8s.io/DaemonSet", "name": NS("logging") + "/apps/daemonsets/x",
         "displayName": "promtail" if promtail else "alloy-logging",
         "labels": {"app.kubernetes.io/version": "3.5.1" if promtail else "v1.20.0"}},
        {"assetType": "apps.k8s.io/DaemonSet", "name": NS("kube-system") + "/apps/daemonsets/fluentbit-gke",
         "displayName": "fluentbit-gke"},
    ]
    return raw


def cluster(s):
    return next(c for c in s["clusters"] if c["name"] == "prod-backend-us-east1")


def test_tools_versions_and_tenants():
    s = normalize(raw_with_tools(), RULES, snapshot_date="2026-11-06")
    c = cluster(s)
    assert c["tools"]["istio"]["versions"] == ["1.31.0"]           # from the istiod name, not the useless 1.0.0 label
    assert c["tools"]["loki"]["versions"] == ["3.7.8"]
    assert c["tools"]["log-shippers"]["versions"] == ["promtail 3.5.1"]
    assert "cloud-logging" in c["tools"] and "versions" not in c["tools"]["cloud-logging"]
    assert "tempo" not in c["tools"]                                # tracing namespace exists but has no workloads
    # tenants: app namespaces only; platform namespaces (tracing) and system namespaces are not tenants
    assert c["tenants"] == ["customer", "mktg-coupon"]
    assert c["namespaces"]["customer"].get("mesh") is True
    assert "mesh" not in c["namespaces"]["mktg-coupon"]             # istio.io/rev="" means not injected
    # DaemonSets are matched to tools but don't change app workload counts
    assert c["namespaces"]["logging"] == {**c["namespaces"]["logging"], "deploy": 0, "sts": 1}
    assert s["meta"]["daemonSets"] is True
    assert {t["id"] for t in s["sharedTools"]} >= {"istio", "loki", "prometheus"}


def test_istio_graph_edge_only_for_meshed_namespaces():
    s = normalize(raw_with_tools(), RULES, snapshot_date="2026-11-06")
    tid = f"tool:{CLUSTER}/istio"
    edges = {(a, b, k) for a, b, k, _ in s["graph"]["edges"]}
    assert (f"ns:{CLUSTER}/customer", tid, "cfg") in edges
    assert not any(a == f"ns:{CLUSTER}/mktg-coupon" and b == tid for a, b, _ in edges)


def test_connector_users_by_domain():
    s = normalize(raw_with_tools(), RULES, snapshot_date="2026-11-06")
    assert s["network"]["connectorUsers"] == {"east1-serverless-prod": {"customer": 1}}


def test_diff_reports_tool_version_changes():
    a = normalize(raw_with_tools(promtail=True, loki="3.7.8"), RULES, snapshot_date="2026-11-06")
    b = normalize(raw_with_tools(promtail=False, loki="3.7.9"), RULES, snapshot_date="2026-11-07")
    got = {(c["name"], c["detail"]) for c in diff(a, b)["changes"] if c["category"] == "shared"}
    assert got == {("prod-backend-us-east1 › loki", "version: 3.7.8 → 3.7.9"),
                   ("prod-backend-us-east1 › log-shippers", "version: promtail 3.5.1 → alloy 1.20.0")}


def test_diff_skips_tools_when_daemonset_collection_differs():
    old = normalize(mini_raw(), RULES, snapshot_date="2026-11-05")     # no DaemonSets collected
    new = normalize(raw_with_tools(), RULES, snapshot_date="2026-11-06")
    assert not [c for c in diff(old, new)["changes"] if c["category"] == "shared"]
    # snapshots from before this feature have no "tools" key at all
    older = copy.deepcopy(old)
    for c in older["clusters"]:
        c.pop("tools")
    assert not [c for c in diff(older, new)["changes"] if c["category"] == "shared"]


# ---------------------------------------------------------------- internet edge (firewall rules x node tags)
from footprint.model import ingress_access  # noqa: E402

FW = [
    {"name": "akamai--gke-nodes--https", "network": "x/shared-vpc", "direction": "INGRESS", "sourceRanges": ["1.2.3.0/24"] * 20,
     "allowed": [{"IPProtocol": "tcp", "ports": ["443"]}], "targetTags": ["gke-backend"]},
    {"name": "apigee--gke-nodes--https", "network": "x/shared-vpc", "direction": "INGRESS", "sourceRanges": ["5.6.7.0/24"],
     "allowed": [{"IPProtocol": "tcp", "ports": ["443"]}], "targetTags": ["gke-backend", "gke-findability"]},
    {"name": "corp-ssh", "network": "x/shared-vpc", "direction": "INGRESS", "sourceRanges": ["0.0.0.0/0"],
     "allowed": [{"IPProtocol": "tcp", "ports": ["22"]}]},                       # not 443: ignored
    {"name": "old-open", "network": "x/other", "direction": "INGRESS", "sourceRanges": ["0.0.0.0/0"],
     "allowed": [{"IPProtocol": "all"}]},                                         # other network: ignored
]


def test_ingress_access_from_tags():
    got = ingress_access(FW, "shared-vpc", {"gke-backend"}, RULES.edge)
    assert got == {"edges": {"akamai": ["akamai--gke-nodes--https"], "apigee": ["apigee--gke-nodes--https"]}, "open": []}
    assert ingress_access(FW, "shared-vpc", {"gke-findability"}, RULES.edge)["edges"] == {"apigee": ["apigee--gke-nodes--https"]}


def test_ingress_access_flags_untagged_open_rule():
    fw = FW + [{"name": "allow-443-all", "network": "x/shared-vpc", "direction": "INGRESS", "sourceRanges": ["0.0.0.0/0"],
                "allowed": [{"IPProtocol": "tcp", "ports": ["80-8443"]}]}]       # no target tags = every node
    assert ingress_access(fw, "shared-vpc", {"gke-platform"}, RULES.edge) == {"edges": {}, "open": ["allow-443-all"]}


def test_edge_in_snapshot_and_diagram():
    from footprint import arch
    raw = raw_with_tools()
    raw["details"]["firewalls"] = {"acme-gcp-vpc-host": FW}
    raw["details"]["clusters"] = {"acme-gcp-prod": [{"name": "prod-backend-us-east1", "network": "shared-vpc",
                                                    "nodePools": [{"config": {"tags": ["gke-backend"]}}]}]}
    s = normalize(raw, RULES, snapshot_date="2026-11-06")
    assert cluster(s)["ingressFrom"]["edges"].keys() == {"akamai", "apigee"}
    assert s["network"]["firewallRead"] is True
    assert s["network"]["edge"][0]["rules"] == [{"name": "akamai--gke-nodes--https", "ranges": 20}]
    svg = arch.build_svg(s, "standalone")
    assert "Edge CDN + Apigee" in svg and "Internet" in svg
