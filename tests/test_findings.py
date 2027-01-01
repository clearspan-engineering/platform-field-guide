"""Findings: rule checks, stable ids, ignore list, and new/resolved in the diff."""
import copy

import pytest

from footprint import findings
from footprint.diff import diff
from footprint.model import normalize

from test_pipeline import RULES, mini_raw


def snap():
    raw = mini_raw()
    s = normalize(raw, RULES, snapshot_date="2026-11-06")
    return s


def ids(s):
    return {f["id"]: f for f in s["findings"]}


def test_rules_fire_on_mini_snapshot():
    F = ids(snap())
    # customer-prod is HA in the fixture, f1 has ingress ALLOW_ALL in a prod project
    assert "fn-ingress-all:acme-gcp-cust-services-prod" in F
    assert F["fn-ingress-all:acme-gcp-cust-services-prod"]["sev"] == "medium"
    assert F["fn-ingress-all:acme-gcp-cust-services-prod"]["team"] == snap()["projects"]["acme-gcp-cust-services-prod"]["team"]
    assert not any(k.startswith("sql-zonal:") for k in F)
    # Basic-tier prod Redis is flagged per project
    assert "redis-basic:acme-gcp-cust-services-prod" in F


def test_eol_zonal_promtail_drift_open_internet():
    s = snap()
    P = s["projects"]["acme-gcp-cust-services-prod"]["services"]
    P["sql"][0].update({"version": "MySQL 8.0", "ha": False})
    c = next(c for c in s["clusters"] if c["name"] == "prod-backend-us-east1")
    c["tools"] = {"log-shippers": {"workloads": 1, "versions": ["promtail 3.5.1"]}}
    c["ingressFrom"] = {"edges": {}, "open": ["allow-all-443"]}
    other = copy.deepcopy(c)
    other.update(name="prod-frontend-us-east1", tools={"log-shippers": {"workloads": 1, "versions": ["alloy 1.20.0"]}})
    third = copy.deepcopy(other)
    third["name"] = "prod-pci-us-east1"
    s["clusters"] += [other, third]
    F = ids({"findings": findings.build(s, RULES.findings)})
    assert F["eol:acme-gcp-cust-services-prod/customer-prod"]["sev"] == "medium"
    assert F["sql-zonal:acme-gcp-cust-services-prod/customer-prod"]["rule"] == "no-ha"
    assert F["promtail:acme-gcp-prod/prod-backend-us-east1"]["sev"] == "medium"
    assert F["drift:log-shippers"]["title"].endswith("2 versions in use")
    assert F["open-internet:acme-gcp-prod/prod-backend-us-east1/allow-all-443"]["sev"] == "high"
    # worst first
    assert next(iter(F.values()))["sev"] == "high"


FID = "fn-ingress-all:acme-gcp-cust-services-prod"


def test_accepted_findings_are_kept_and_marked_not_dropped():
    s = snap()
    cfg = dict(RULES.findings, ignore=[{"id": FID, "reason": "auth required", "owner": "group:x@example.com", "until": "2027-01-31"},
                                       {"id": "typo:nothing", "reason": "r", "owner": "o"}])
    F = ids({"findings": findings.build(s, cfg)})
    assert F[FID]["accepted"] == {"reason": "auth required", "owner": "group:x@example.com", "until": "2027-01-31"}
    assert s["meta"]["findingsUnusedAccepts"] == ["typo:nothing"]


def test_acceptance_expires_on_snapshot_date():
    s = snap()
    s["meta"]["snapshotDate"] = "2027-02-01"
    cfg = dict(RULES.findings, ignore=[{"id": FID, "reason": "r", "owner": "o", "until": "2027-01-31"}])
    f = ids({"findings": findings.build(s, cfg)})[FID]
    assert "accepted" not in f and f["acceptExpired"] == "2027-01-31"


def test_rule_policy_severity_and_enabled():
    s = snap()
    F = ids({"findings": findings.build(s, dict(RULES.findings, rules={"fn-ingress-all": {"severity": "high"}}))})
    assert F[FID]["sev"] == "high"
    F = ids({"findings": findings.build(s, dict(RULES.findings, rules={"fn-ingress-all": {"severity": {"prod": "low", "other": "high"}}}))})
    assert F[FID]["sev"] == "low"                       # the project is prod
    F = ids({"findings": findings.build(s, dict(RULES.findings, rules={"fn-ingress-all": {"enabled": False}}))})
    assert FID not in F


@pytest.mark.parametrize("bad", [
    {"rules": {"no-such-rule": {"severity": "low"}}},
    {"rules": {"no-ha": {"severity": "critical"}}},
    {"rules": {"no-ha": {"severity": {"preprod": "low"}}}},
    {"ignore": ["just-an-id"]},
    {"ignore": [{"id": "x", "owner": "o"}]},                       # no reason
    {"ignore": [{"id": "x", "reason": "r", "owner": "o", "until": "next march"}]},
])
def test_bad_policy_fails_loudly(bad):
    with pytest.raises(ValueError):
        findings.check_config(bad)


def test_diff_reports_new_and_resolved_findings():
    a, b = snap(), snap()
    b["meta"]["snapshotDate"] = "2026-11-07"
    b["findings"] = [f for f in b["findings"] if not f["id"].startswith("redis-basic:")] + [
        {"id": "x:new", "rule": "no-ha", "sev": "medium", "title": "new thing", "detail": "", "env": "prod"}]
    ch = [c for c in diff(a, b)["changes"] if c["category"] == "finding"]
    assert {(c["change"], c["name"]) for c in ch} == {("added", "new thing"),
                                                     ("removed", "1 prod Redis on the Basic tier in acme-gcp-cust-services-prod")}
    # accepting a finding is reported as a change, not as resolved
    c = copy.deepcopy(b)
    c["findings"][0]["accepted"] = {"reason": "known", "owner": "o"}
    acc = [x for x in diff(b, c)["changes"] if x["category"] == "finding"]
    assert len(acc) == 1 and acc[0]["change"] == "changed" and acc[0]["detail"].startswith("accepted by o")
    old = snap()
    old.pop("findings")                               # snapshots from before findings existed: no flood of "added"
    assert not [c for c in diff(old, b)["changes"] if c["category"] == "finding"]
