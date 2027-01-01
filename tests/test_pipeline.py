"""End-to-end on a tiny synthetic inventory (always runs) and on the real fixture (if present)."""
import json
from pathlib import Path

import pytest

from footprint import arch
from footprint.collect import load_dir, save_dir
from footprint.diff import diff
from footprint.model import normalize
from footprint.pipeline import run
from footprint.rules import Rules
from footprint.store import LocalDest

RULES = Rules.load("config/overrides.yaml")
FIXTURE = Path("fixtures/2026-11-05")


def cai(asset_type, name, location="us-east1", **kw):
    return {"assetType": asset_type, "name": name, "location": location, **kw}


def mini_raw():
    c = "//container.googleapis.com/projects/acme-gcp-prod/locations/us-east1/clusters/prod-backend-us-east1"
    ns = lambda n: f"{c}/k8s/namespaces/{n}"
    return {
        "projects": [
            {"assetType": "cloudresourcemanager.googleapis.com/Folder", "name": "//cloudresourcemanager.googleapis.com/folders/1", "displayName": "Customer Technologies"},
            {"assetType": "cloudresourcemanager.googleapis.com/Project", "name": "//cloudresourcemanager.googleapis.com/projects/acme-gcp-prod", "project": "projects/111", "folders": ["folders/1"]},
            {"assetType": "cloudresourcemanager.googleapis.com/Project", "name": "//cloudresourcemanager.googleapis.com/projects/acme-gcp-cust-services-prod", "project": "projects/222", "folders": ["folders/1"]},
        ],
        "core": [
            cai("container.googleapis.com/Cluster", c, state="RUNNING"),
            cai("container.googleapis.com/NodePool", f"{c}/nodePools/pool-1"),
            cai("cloudfunctions.googleapis.com/Function", "//cloudfunctions.googleapis.com/projects/acme-gcp-cust-services-prod/locations/us-east1/functions/f1", additionalAttributes={"environment": "GEN_2"}),
            cai("run.googleapis.com/Service", "//run.googleapis.com/projects/acme-gcp-cust-services-prod/locations/us-east1/services/f1"),
            cai("redis.googleapis.com/Instance", "//redis.googleapis.com/projects/acme-gcp-cust-services-prod/locations/us-east1/instances/customer-redis"),
            cai("sqladmin.googleapis.com/Instance", "//cloudsql.googleapis.com/projects/acme-gcp-cust-services-prod/instances/customer-prod"),
            cai("compute.googleapis.com/ForwardingRule", "//compute.googleapis.com/projects/acme-gcp-prod/regions/us-east1/forwardingRules/k8s2-x",
                additionalAttributes={"IPAddress": "34.1.2.3"}, description='{"networking.gke.io/service-name":"istio-system/istio-ingressgateway"}'),
            cai("compute.googleapis.com/ForwardingRule", "//compute.googleapis.com/projects/acme-gcp-vpc-host/regions/us-east1/forwardingRules/fwd-rule-atlas-order-services-prod-east1-0",
                additionalAttributes={"IPAddress": "10.0.0.1"}),
        ],
        "k8s": [
            {"assetType": "k8s.io/Namespace", "name": ns("customer")},
            {"assetType": "apps.k8s.io/Deployment", "name": ns("customer") + "/apps/deployments/api"},
            {"assetType": "apps.k8s.io/Deployment", "name": ns("kube-system") + "/apps/deployments/dns"},
            {"assetType": "k8s.io/Namespace", "name": ns("istio-system")},
        ],
        "details": {
            "functions": {"acme-gcp-cust-services-prod": [{
                "name": "projects/x/locations/us-east1/functions/f1", "state": "ACTIVE",
                "updateTime": "2026-10-30T12:00:00Z", "labels": {"team": "customer"},
                "buildConfig": {"runtime": "nodejs22"},
                "serviceConfig": {
                    "vpcConnector": "projects/h/locations/us-east1/connectors/east1-serverless-prod",
                    "vpcConnectorEgressSettings": "PRIVATE_RANGES_ONLY", "ingressSettings": "ALLOW_ALL",
                    "serviceAccountEmail": "f1@acme-gcp-cust-services-prod.iam.gserviceaccount.com",
                    "maxInstanceCount": 1, "availableMemory": "512M",
                    "environmentVariables": {"OUT_TOPIC": "projects/acme-gcp-cust-services-prod/topics/customer-updates",
                                             "API": "https://api.example.com"},
                    "secretEnvironmentVariables": [
                        {"key": "K", "projectId": "acme-gcp-cust-services-prod", "secret": "api-key", "version": "latest"},
                        {"key": "K2", "projectId": "acme-gcp-cust-services-prod", "secret": "api-key", "version": "1"}],
                }}]},
            "redis": {"acme-gcp-cust-services-prod": [{"name": "projects/x/locations/us-east1/instances/customer-redis", "tier": "BASIC", "memorySizeGb": 2, "redisVersion": "REDIS_7_2"}]},
            "sql": {"acme-gcp-cust-services-prod": [{"name": "customer-prod", "databaseVersion": "MYSQL_8_4", "region": "us-east1",
                                                    "settings": {"tier": "db-n1-standard-16", "availabilityType": "REGIONAL"}}]},
        },
    }


def test_normalize_mini():
    s = normalize(mini_raw(), RULES, source="test", snapshot_date="2026-01-01")
    cs = s["projects"]["acme-gcp-cust-services-prod"]
    assert cs["env"] == "prod" and cs["domain"] == "customer"
    assert [f["name"] for f in cs["services"]["fn"]] == ["f1"]
    assert "run" not in cs["services"]                       # Gen2 backing service de-duplicated
    assert cs["services"]["fn"][0]["trigger"] == "http"
    assert cs["services"]["fn"][0]["vpcConnector"] == "east1-serverless-prod"
    f1 = cs["services"]["fn"][0]
    assert {k: f1[k] for k in ("state", "ingress", "egress", "maxInstances", "memory", "updated", "team", "runtime")} == {
        "state": "ACTIVE", "ingress": "all", "egress": "private", "maxInstances": 1, "memory": "512M",
        "updated": "2026-10-30", "team": "customer", "runtime": "nodejs22"}
    assert f1["secrets"] == ["acme-gcp-cust-services-prod/api-key"]   # two versions of one secret -> one ref
    assert f1["publishes"] == ["acme-gcp-cust-services-prod/customer-updates"]  # the URL env var is not a topic
    assert cs["services"]["sql"][0] == {"name": "customer-prod", "location": "us-east1", "region": "us-east1", "version": "MySQL 8.4",
                                         "tier": "db-n1-standard-16", "vcpu": 16, "ha": True}
    assert cs["services"]["redis"][0]["version"] == "7.2"
    cl = s["clusters"][0]
    assert cl["env"] == "prod" and cl["nodePools"] == 1
    assert cl["namespaces"]["customer"] == {"deploy": 1, "sts": 0, "system": False, "env": "prod", "domain": "customer",
                                         "workloads": [{"k": "deploy", "name": "api"}]}
    assert cl["namespaces"]["kube-system"]["system"] is True
    assert s["network"]["psc"][0]["target"] == "order-services-prod"
    assert s["network"]["connectors"] == {"east1-serverless-prod": 1}
    assert s["projects"]["acme-gcp-prod"]["lbs"]["k8s"][0]["external"] is True


def test_graph_edges_keep_config_and_inferred_apart():
    s = normalize(mini_raw(), RULES, snapshot_date="2026-01-01")
    N, E = s["graph"]["nodes"], {(a, b): k for a, b, k, _ in s["graph"]["edges"]}
    fn, redis, sql = "fn:acme-gcp-cust-services-prod/f1", "redis:acme-gcp-cust-services-prod/customer-redis", "sql:acme-gcp-cust-services-prod/customer-prod"
    ns = "ns:acme-gcp-prod/prod-backend-us-east1/customer"
    assert E[(fn, "connector:east1-serverless-prod")] == "cfg"          # from the function's vpcConnector
    assert E[(fn, "project:acme-gcp-cust-services-prod")] == "in"
    assert E[(fn, "secret:acme-gcp-cust-services-prod/api-key")] == "cfg"   # config, not inferred
    assert E[(fn, "topic:acme-gcp-cust-services-prod/customer-updates")] == "cfg"
    sec = N["secret:acme-gcp-cust-services-prod/api-key"]
    assert sec["env"] == "prod" and sec["n"] == "api-key"
    assert E[(ns, "cluster:acme-gcp-prod/prod-backend-us-east1")] == "in"
    assert E[(ns, redis)] == "inf" and E[(ns, sql)] == "inf"          # by app/env name only: must stay inferred
    assert (ns, "psc:atlas/order-services-prod") not in E                # Atlas is used by order, not customer
    assert "ns:acme-gcp-prod/prod-backend-us-east1/kube-system" not in N    # system namespaces left out
    assert not any(k.startswith("lb:") for k in N)                      # istio LB fronts a system namespace


def test_diff_detects_changes():
    a = normalize(mini_raw(), RULES, snapshot_date="2026-01-01")
    raw = mini_raw()
    raw["core"] = [r for r in raw["core"] if "redis" not in r["assetType"]]
    raw["details"]["sql"]["acme-gcp-cust-services-prod"][0]["settings"]["tier"] = "db-n1-standard-32"
    f = raw["details"]["functions"]["acme-gcp-cust-services-prod"][0]
    f["serviceConfig"]["ingressSettings"] = "ALLOW_INTERNAL_ONLY"
    f["updateTime"] = "2026-11-01T00:00:00Z"                               # a redeploy alone is not a change
    b = normalize(raw, RULES, snapshot_date="2026-01-02")
    d = diff(a, b)
    kinds = {(c["change"], c["category"], c["name"]) for c in d["changes"]}
    assert ("removed", "redis", "customer-redis") in kinds
    assert ("changed", "sql", "customer-prod") in kinds
    fn = [c for c in d["changes"] if c["category"] == "fn"]
    assert [c["detail"] for c in fn] == ["ingress: all → internal"]
    assert diff(None, b)["note"]


def test_raw_roundtrip_and_site(tmp_path):
    save_dir(mini_raw(), tmp_path / "raw")
    assert load_dir(tmp_path / "raw")["details"]["sql"]
    res = run(RULES, LocalDest(tmp_path / "site"), from_dir=str(tmp_path / "raw"), png=False, snapshot_date="2026-01-01")
    for f in ("index.html", "architecture.html", "architecture.svg", "architecture-light.svg", "data/latest.json", "data/diff.json"):
        assert (tmp_path / "site" / f).exists(), f
    assert res["snapshot"]["meta"]["snapshotDate"] == "2026-01-01"


def test_svg_modes_are_self_consistent():
    s = normalize(mini_raw(), RULES, snapshot_date="2026-01-01")
    web, light = arch.build_svg(s, "web"), arch.build_svg(s, "standalone")
    assert "var(--" in web and "var(--" not in light
    assert web.startswith("<svg") and light.endswith("</svg>")


@pytest.mark.skipif(not FIXTURE.exists(), reason="real fixture not present (gitignored)")
def test_real_fixture_numbers():
    s = normalize(load_dir(FIXTURE), RULES, snapshot_date="2026-11-05")
    assert len(s["clusters"]) == 26
    fn = sum(len(p["services"].get("fn", [])) for p in s["projects"].values())
    assert fn == 579
    prod_fn = sum(len(p["services"].get("fn", [])) for p in s["projects"].values() if p["env"] == "prod")
    assert prod_fn == 143
    fleet = next(c for c in s["clusters"] if c["name"] == "prod-us-east1")
    assert fleet["env"] == "sandbox"
    assert s["network"]["connectors"]["east1-serverless-prod"] == 60
    conn = [a for a, b, k, _ in s["graph"]["edges"] if b == "connector:east1-serverless-prod" and k == "cfg"]
    assert len(conn) == 60
    prod_fns = [f for p in s["projects"].values() if p["env"] == "prod" for f in p["services"].get("fn", [])]
    assert sum(f.get("ingress") == "all" for f in prod_fns) == 122
    assert sum(f.get("state") not in (None, "ACTIVE") for f in prod_fns) == 2
    assert sum(1 for *_, w in s["graph"]["edges"] if w == "reads secret") == 102
    assert json.dumps(s)  # serializable
