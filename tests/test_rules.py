import pytest

from footprint.rules import Rules


@pytest.fixture(scope="module")
def rules():
    return Rules.load("config/overrides.yaml")


@pytest.mark.parametrize("pid,env", [
    ("acme-gcp-catalog-prod", "prod"),
    ("acme-gcp-ecom-preprod", "preprod"),          # must not be read as "prod"
    ("acme-gcp-data-work-prod-prev", "prod-prev"),
    ("acme-gcp-catalog-development", "dev"),
    ("acme-gcp-catalog-qa", "qa"),
    ("acme-gcp-load01", "load"),
    ("acme-gcp-prod01", "prod"),
    ("acme-gcp-fleet-poc-prod", "sandbox"),        # POC in the name: never a real environment
    ("acme-gcp-fleet-poc-preprod", "sandbox"),
    ("acme-gcp-platform-sandbox", "sandbox"),
    ("monitoring-development", "sandbox"),
    ("acme-gcp-platform", "shared"),
])
def test_project_env(rules, pid, env):
    assert rules.project_env(pid) == env


@pytest.mark.parametrize("project,cluster,env", [
    ("acme-gcp-prod", "prod-backend-us-east1", "prod"),
    ("acme-gcp-preprod", "preprod-backend-us-east1", "non-prod"),
    ("acme-gcp-fleet-poc-prod", "prod-us-east1", "sandbox"),   # the cluster name says prod; the project is a POC
    ("monitoring-development", "agentic-poc", "sandbox"),
    ("acme-gcp-platform", "platform-tools-us-east1", "shared"),
    ("acme-gcp-data-work-prod-prev", "x-gke", "prod-prev"),
])
def test_cluster_env(rules, project, cluster, env):
    assert rules.cluster_env(project, cluster) == env


def test_namespace_env(rules):
    assert rules.namespace_env("catalog-qa-live", "non-prod") == "qa"
    assert rules.namespace_env("search-development", "non-prod") == "dev"
    assert rules.namespace_env("customer", "prod") == "prod"


def test_domains(rules):
    assert rules.namespace_domain("kube-system") is None
    assert rules.namespace_domain("customer") == "customer"
    assert rules.namespace_domain("online-returns") == "ecom"
    assert rules.namespace_domain("order-capture") == "ordercapture"     # its own team (2026-11-12)
    assert rules.namespace_domain("order-services") == "order"
    assert rules.namespace_domain("loyalty-stage") == "loyalty" and rules.namespace_domain("loyalty-load") == "loyalty"
    assert rules.namespace_domain("app-ecom-load") == "appecom" and rules.namespace_domain("ecom-reports") == "ecom"
    assert rules.project_domain("acme-gcp-storefront-prod") == "ecom"
    assert rules.project_domain("acme-gcp-prod01") == "legacy"            # not caught by the platform acme-gcp-prod rule
    assert rules.project_domain("acme-gcp-prod") == "platform" and rules.project_domain("acme-gcp-preprod") == "platform"
    assert rules.namespace_domain("tracing") == "platform"          # fallback
    assert rules.project_domain("acme-gcp-mktg-prod") == "coupon"
    assert rules.project_domain("acme-gcp-mktg-cust-comm-prod") == "custcomm"
    assert rules.project_domain("some-unknown-project") == "other"
    # labels win over names
    assert rules.project_domain("weird-name", {"app_name": "customer_services"}) == "customer"


def test_external_target(rules):
    atlas = next(x for x in rules.externals if x.id == "atlas")
    assert atlas.target_from("fwd-rule-atlas-order-services-prod-east1-19") == "order-services-prod"
    ct = next(x for x in rules.externals if x.id == "commercetools")
    assert ct.target_from("psc-commercetools") == "commercetools"
