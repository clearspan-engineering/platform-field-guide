"""Teams tab: owner groups -> teams, projects by majority of workloads, unowned apps."""
from footprint.model import normalize

from test_pipeline import RULES, mini_raw

C = "//container.googleapis.com/projects/acme-gcp-prod/locations/us-east1/clusters/prod-backend-us-east1"
NS = lambda n: f"{C}/k8s/namespaces/{n}"


def test_owner_team_parsing():
    t = RULES.owner_team
    assert t("acme-google-loyalty-admins_at_example.com") == "loyalty"
    assert t("acme-google-order-services-developers_at_example.com") == "order-services"
    assert t("acme-google-marketing-omni-admin-prod_at_example.com") == "marketing-omni"
    assert t("acme-google-platform-team_at_example.com") == "platform-team"
    assert t("jdoe-example.com") is None          # a person, not a team group
    assert t(None) is None


def raw_teams():
    raw = mini_raw()
    raw["k8s"] = [r for r in raw["k8s"] if not r["name"].endswith("/namespaces/customer")]
    own = lambda g: {"owner": f"acme-google-{g}_at_example.com"}
    raw["k8s"] += [
        {"assetType": "k8s.io/Namespace", "name": NS("customer"), "labels": own("customer-services-admin")},
        {"assetType": "k8s.io/Namespace", "name": NS("customer-batch"), "labels": own("cust-batch-developers")},
        {"assetType": "k8s.io/Namespace", "name": NS("search-production"), "labels": {"owner": "someone-example.com"}},
        {"assetType": "apps.k8s.io/Deployment", "name": NS("search-production") + "/apps/deployments/f"},
    ]
    raw["k8s"] += [{"assetType": "apps.k8s.io/Deployment", "name": NS("customer") + f"/apps/deployments/d{i}"} for i in range(3)]
    raw["k8s"] += [{"assetType": "apps.k8s.io/Deployment", "name": NS("customer-batch") + "/apps/deployments/b"}]
    return raw


def test_teams_from_owner_groups():
    s = normalize(raw_teams(), RULES, snapshot_date="2026-11-06")
    T = {t["id"]: t for t in s["teams"]}
    cs = T["customer-services"]
    assert cs["groups"] == ["acme-google-customer-services-admin@example.com"]
    assert cs["namespaces"] == ["acme-gcp-prod/prod-backend-us-east1/customer"]
    # each team gets the projects of the domain whose workloads it owns most of
    assert cs["domains"] == ["customer"] and cs["projects"] == ["acme-gcp-cust-services-prod"]
    assert s["projects"]["acme-gcp-cust-services-prod"]["team"] == "customer-services"
    # customer-batch matches no app's namespace rule, so it's platform tooling; its team is the only platform owner here
    assert T["cust-batch"]["domains"] == ["platform"] and T["cust-batch"]["projects"] == ["acme-gcp-prod", "acme-gcp-vpc-host"]
    # a person as owner label: recorded as a gap (redacted, audit S2); the team comes from teams.namespaces instead
    ns = next(c for c in s["clusters"] if c["name"] == "prod-backend-us-east1")["namespaces"]["search-production"]
    assert ns["ownerLabel"] == "s…" and ns["team"] == "findability" and ns["teamFrom"] == "config"
    f = T["findability"]
    assert not f.get("unowned") and f["groups"] == [] and f["namespaces"] == ["acme-gcp-prod/prod-backend-us-east1/search-production"]
    ids = {x["id"] for x in s["findings"]}
    assert "no-group:findability" in ids and "no-owner:findability" not in ids
    assert "owner-person:acme-gcp-prod/prod-backend-us-east1/search-production" in ids


def test_team_domain_override():
    RULES.team_domains["customer"] = "cust-batch"
    try:
        s = normalize(raw_teams(), RULES, snapshot_date="2026-11-06")
    finally:
        RULES.team_domains.pop("customer")
    T = {t["id"]: t for t in s["teams"]}
    assert "acme-gcp-cust-services-prod" in T["cust-batch"]["projects"] and T["customer-services"]["projects"] == []


def test_config_owner_never_beats_a_label_and_is_not_counted_as_labelled():
    raw = raw_teams()
    raw["k8s"] += [{"assetType": "k8s.io/Namespace", "name": NS("tracing"), "labels": {"owner": "acme-google-loyalty-admins_at_example.com"}},
                   {"assetType": "apps.k8s.io/Deployment", "name": NS("tracing") + "/apps/deployments/t"},
                   {"assetType": "k8s.io/Namespace", "name": NS("security-agent")},
                   {"assetType": "apps.k8s.io/Deployment", "name": NS("security-agent") + "/apps/deployments/o"}]
    s = normalize(raw, RULES, snapshot_date="2026-11-06")
    ns = next(c for c in s["clusters"] if c["name"] == "prod-backend-us-east1")["namespaces"]
    assert ns["tracing"]["team"] == "loyalty" and "teamFrom" not in ns["tracing"]        # the label wins
    assert ns["security-agent"]["team"] == "platform-team" and ns["security-agent"]["teamFrom"] == "config"
    own = next(p for p in s["posture"] if p["id"] == "owner")
    app = [v for v in ns.values() if not v["system"] and v["env"] == "prod"]
    assert own["ok"] == sum(1 for v in app if v.get("team") and v.get("teamFrom") != "config") < sum(1 for v in app if v.get("team"))


def test_contacts_attach_to_teams_and_edge():
    import copy
    from footprint.rules import Rules
    cfg = copy.deepcopy(RULES.cfg)
    cfg["contacts"] = {"source": {"title": "Page", "url": "https://example.invalid/page", "checked": "2026-11-12"},
                       "entries": [{"area": "CCOM", "email": "team-a@example.com", "teams": ["customer-services"]},
                                   {"area": "API", "email": "api@example.com", "edge": ["apigee"]},
                                   {"area": "No address", "teams": ["customer-services"]},
                                   {"area": "Typo", "email": "x@example.com", "teams": ["no-such-team"]}]}
    s = normalize(raw_teams(), Rules(cfg), snapshot_date="2026-11-06")
    T = {t["id"]: t for t in s["teams"]}
    assert T["customer-services"]["contacts"] == [{"area": "CCOM", "email": "team-a@example.com"}, {"area": "No address"}]
    assert "contacts" not in T["cust-batch"]
    assert [e.get("contacts") for e in s["network"]["edge"] if e["id"] == "apigee"] == [[{"area": "API", "email": "api@example.com"}]]
    assert s["contacts"]["source"]["url"] == "https://example.invalid/page"
    assert [e["area"] for e in s["contacts"]["entries"] if e.get("unmatched")] == ["Typo"]


def test_contacts_config_mistakes_fail_the_run():
    import pytest
    from footprint.rules import check_contacts
    with pytest.raises(ValueError, match="not an email"):
        check_contacts({"entries": [{"area": "A", "email": "nope"}]})
    with pytest.raises(ValueError, match="unknown keys"):
        check_contacts({"entries": [{"area": "A", "lead": "Some Person"}]})
    with pytest.raises(ValueError, match="needs an area"):
        check_contacts({"entries": [{"email": "a@example.com"}]})
    assert check_contacts(None) == {}


def test_real_contacts_config_loads():
    """The checked-in overrides.yaml parses, and every entry with a team names a team id format we use."""
    es = RULES.contacts["entries"]
    assert es and all(t == t.lower() and " " not in t for e in es for t in e["teams"])


def _rules(**teams_cfg):
    import copy
    from footprint.rules import Rules
    cfg = copy.deepcopy(RULES.cfg)
    cfg["teams"] = {**cfg["teams"], **teams_cfg}
    return Rules(cfg)


def test_team_label_is_a_fallback_and_not_a_group():
    raw = raw_teams()
    raw["k8s"] += [{"assetType": "k8s.io/Namespace", "name": NS("tooling"), "labels": {"team": "Platform-Team"}},
                   {"assetType": "apps.k8s.io/Deployment", "name": NS("tooling") + "/apps/deployments/t"}]
    # an owner group beats the team label
    for r in raw["k8s"]:
        if r["name"] == NS("customer"):
            r["labels"]["team"] = "someone-else"
    s = normalize(raw, _rules(team_label="team"), snapshot_date="2026-11-06")
    nss = s["clusters"][0]["namespaces"]
    assert (nss["tooling"]["team"], nss["tooling"]["teamFrom"]) == ("platform-team", "team-label")
    assert nss["customer"]["team"] == "customer-services" and "teamFrom" not in nss["customer"]
    assert nss["customer"]["ownerGroup"] == "acme-google-customer-services-admin@example.com"
    T = {t["id"]: t for t in s["teams"]}
    assert "acme-gcp-prod/prod-backend-us-east1/tooling" in T["platform-team"]["namespaces"]
    assert T["platform-team"]["groups"] == []          # a team label is not a group anyone can be mailed through


def test_departments_and_department_lists():
    import copy
    from footprint.rules import Rules
    import pytest
    cfg = copy.deepcopy(RULES.cfg)
    cfg["teams"]["departments"] = {"mkt": {"name": "IS Marketing", "teams": ["customer-services", "nope"]}}
    cfg["contacts"] = {"entries": [{"area": "CDP", "email": "cdp@example.com", "department": "mkt"},
                                   {"area": "CCOM", "email": "ccom@example.com", "department": "mkt", "teams": ["customer-services"]}]}
    s = normalize(raw_teams(), Rules(cfg), snapshot_date="2026-11-06")
    assert s["departments"] == [{"id": "mkt", "name": "IS Marketing", "teams": ["customer-services"],
                                 "contacts": [{"area": "CDP", "email": "cdp@example.com"}]}]
    assert {t["id"]: t.get("department") for t in s["teams"]}["customer-services"] == "mkt"
    cfg["contacts"]["entries"][0]["department"] = "typo"
    with pytest.raises(ValueError, match="unknown department"):
        Rules(cfg)
    cfg["contacts"]["entries"][0]["department"] = "mkt"
    cfg["teams"]["departments"]["other"] = {"name": "Other", "teams": ["customer-services"]}
    with pytest.raises(ValueError, match="in both"):
        Rules(cfg)


def test_ownership_report_lists_fixes():
    from footprint.ownership import render
    raw = raw_teams()
    s = normalize(raw, RULES, snapshot_date="2026-11-06")
    md = render(s)
    assert md.startswith("# Namespace ownership")
    assert "search-production" in md and "Owner label names a person" in md   # person label -> a fix
    assert "someone" not in md                                                  # person names stay redacted
    assert "| Customer Services |" in md or "**Customer Services**" in md


def test_team_change_shows_in_diff():
    from footprint.diff import diff
    a = normalize(raw_teams(), RULES, snapshot_date="2026-11-05")
    b = normalize(raw_teams(), RULES, snapshot_date="2026-11-06")
    b["clusters"][0]["namespaces"]["customer"]["team"] = "loyalty"
    ch = [c for c in diff(a, b)["changes"] if c["category"] == "namespace"]
    assert any("team: customer-services → loyalty" in (c.get("detail") or "") for c in ch)


def test_ownership_fixes_suggest_label_values():
    from footprint.ownership import _label_group, label_value
    g = ["acme-google-x-admin@example.com", "acme-google-x-developers@example.com"]
    assert _label_group(g, "prod") == "acme-google-x-admin@example.com"
    assert _label_group(g, "qa") == "acme-google-x-developers@example.com"
    assert _label_group(["acme-google-p-admin-dev@example.com", "acme-google-p-admin-prod@example.com"], "prod").endswith("-prod@example.com")
    assert _label_group(["only@example.com"], "dev") == "only@example.com" and _label_group([], "prod") is None
    assert label_value("acme-google-x-admin@example.com") == "acme-google-x-admin_at_example.com"   # k8s label values can't hold @
    s = normalize(raw_teams(), RULES, snapshot_date="2026-11-06")
    F = s["ownershipFixes"]
    assert set(F) == {"noOwnerLabel", "person", "mixedGroups", "noTeam", "noDepartment"}
    assert [x["ns"] for x in F["person"]] == ["search-production"]


def test_site_publishes_ownership_markdown(tmp_path):
    from footprint.pipeline import write_site
    from footprint.store import open_dest
    s = normalize(raw_teams(), RULES, snapshot_date="2026-11-06")
    write_site(s, {"from": None, "to": "2026-11-06", "changes": []}, open_dest(str(tmp_path)), png=False)
    md = (tmp_path / "data" / "ownership.md").read_text()
    assert md.startswith("# Namespace ownership") and "search-production" in md
