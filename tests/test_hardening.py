"""Review fixes (2026-11-06): partial failures, degraded-snapshot gate, backfills, determinism, firewall semantics."""
import copy
import json
import random
from datetime import datetime, timezone
from pathlib import Path

import pytest

from footprint.collect import load_dir, save_dir
from footprint.model import ingress_access, normalize
from footprint.pipeline import DegradedSnapshot, run
from footprint.store import LocalDest

from test_pipeline import RULES, mini_raw

FIX = Path("fixtures/2026-11-06")
T0 = datetime(2026, 11, 6, tzinfo=timezone.utc)


# ---------------------------------------------------------------- partial failures
def test_failed_lookups_become_warnings_and_disable_edge_claims():
    raw = mini_raw()
    raw["details"]["firewalls"] = {"acme-gcp-vpc-host": []}
    raw["details"]["failed"] = ["clusters/acme-gcp-prod", "functions/acme-gcp-ecom-prod"]
    s = normalize(raw, RULES, snapshot_date="2026-11-06")
    assert s["meta"]["warnings"] == ["clusters/acme-gcp-prod lookup failed", "functions/acme-gcp-ecom-prod lookup failed"]
    assert s["network"]["firewallRead"] is False      # diagram must not claim "no direct path" on partial data


def test_failed_list_survives_save_and_load(tmp_path):
    raw = mini_raw()
    raw["details"]["failed"] = ["redis/x"]
    save_dir(raw, tmp_path)
    assert load_dir(tmp_path)["details"]["failed"] == ["redis/x"]


# ---------------------------------------------------------------- degraded-snapshot gate and backfills
def _run(tmp_path, raw, date, **kw):
    d = tmp_path / f"raw-{date}"
    save_dir(raw, d)
    return run(RULES, LocalDest(tmp_path / "site"), from_dir=str(d), png=False, snapshot_date=date, **kw)


def test_big_drop_is_rejected_and_latest_kept(tmp_path):
    _run(tmp_path, mini_raw(), "2026-11-05")
    shrunk = mini_raw()
    shrunk["core"] = [r for r in shrunk["core"] if "cust-services" not in r["name"]]   # whole project vanishes
    with pytest.raises(DegradedSnapshot):
        _run(tmp_path, shrunk, "2026-11-06")
    site = tmp_path / "site"
    assert json.loads((site / "data/latest.json").read_text())["meta"]["snapshotDate"] == "2026-11-05"
    assert (site / "data/rejected/2026-11-06.json").exists()
    # an explicit override publishes it
    _run(tmp_path, shrunk, "2026-11-06", allow_drop=True)
    assert json.loads((site / "data/latest.json").read_text())["meta"]["snapshotDate"] == "2026-11-06"


def test_backfill_does_not_replace_latest(tmp_path):
    _run(tmp_path, mini_raw(), "2026-11-06")
    _run(tmp_path, mini_raw(), "2026-11-01")
    site = tmp_path / "site"
    assert json.loads((site / "data/latest.json").read_text())["meta"]["snapshotDate"] == "2026-11-06"
    assert (site / "data/history/2026-11-01.json").exists()


# ---------------------------------------------------------------- model fixes
def test_gen2_backing_service_skipped_by_label():
    raw = mini_raw()
    raw["core"].append({"assetType": "run.googleapis.com/Service", "location": "us-east1",
                        "name": "//run.googleapis.com/projects/acme-gcp-cust-services-prod/locations/us-east1/services/f-2",
                        "labels": {"goog-managed-by": "cloudfunctions"}})
    s = normalize(raw, RULES, snapshot_date="2026-11-06")
    assert "run" not in s["projects"]["acme-gcp-cust-services-prod"]["services"]


def test_app_engine_region_independent_of_order():
    gae = [{"assetType": "appengine.googleapis.com/Application", "location": "us-central",
            "name": "//appengine.googleapis.com/apps/acme-gcp-prod01", "project": "projects/999"},
           {"assetType": "appengine.googleapis.com/Application", "location": "us-central1",
            "name": "//appengine.googleapis.com/projects/acme-gcp-prod01/locations/us-central1/applications/acme-gcp-prod01"}]
    regions = set()
    for order in (gae, gae[::-1]):
        raw = mini_raw()
        raw["projects"].append({"assetType": "cloudresourcemanager.googleapis.com/Project",
                                "name": "//cloudresourcemanager.googleapis.com/projects/acme-gcp-prod01", "project": "projects/999"})
        raw["core"] += copy.deepcopy(order)
        s = normalize(raw, RULES, snapshot_date="2026-11-06")
        regions.add(s["projects"]["acme-gcp-prod01"]["services"]["gae"][0]["region"])
    assert regions == {"us-central1"}


def test_owner_pattern_strips_env_suffixes():
    assert RULES.owner_team("acme-google-foo-admins-prod_at_example.com") == "foo"
    assert RULES.owner_team("acme-google-foo-developers-qa@example.com") == "foo"


# ---------------------------------------------------------------- firewall semantics
def _fw(name, src, tags=None, sas=None, prio=1000, deny=False, proto="tcp"):
    r = {"name": name, "network": "x/shared-vpc", "direction": "INGRESS", "sourceRanges": src, "priority": prio,
         ("denied" if deny else "allowed"): [{"IPProtocol": proto, "ports": ["443"]}]}
    if tags:
        r["targetTags"] = tags
    if sas:
        r["targetServiceAccounts"] = sas
    return r


def test_open_rule_on_auto_tag_or_service_account_is_found():
    fw = [_fw("k8s-fw-abc", ["0.0.0.0/0"], tags=["gke-prod-backend-us-east1-403cbf88-node"]),
          _fw("sa-open", ["::/0"], sas=["nodes@p.iam.gserviceaccount.com"], proto="6")]
    got = ingress_access(fw, "shared-vpc", {"gke-prod-backend-us-east1-403cbf88-node"}, RULES.edge,
                         {"nodes@p.iam.gserviceaccount.com"})
    assert got["open"] == ["k8s-fw-abc", "sa-open"]


def test_higher_priority_deny_cancels_open_and_edges():
    fw = [_fw("open", ["0.0.0.0/0"], prio=1000), _fw("akamai--gke-nodes--https", ["1.2.3.0/24"], prio=1000),
          _fw("deny-all", ["0.0.0.0/0"], prio=100, deny=True)]
    assert ingress_access(fw, "shared-vpc", {"t"}, RULES.edge) == {"edges": {}, "open": []}
    fw[2]["priority"] = 65534                       # GCP's implied-deny priority: doesn't shadow anything
    got = ingress_access(fw, "shared-vpc", {"t"}, RULES.edge)
    assert got["open"] == ["open"] and "akamai" in got["edges"]


# ---------------------------------------------------------------- determinism on the real fixture
@pytest.mark.skipif(not FIX.exists(), reason="real fixture not present")
def test_snapshot_is_independent_of_cai_order():
    raw = load_dir(FIX)
    want = json.dumps(normalize(raw, RULES, generated_at=T0))
    for seed in range(2):
        r2 = copy.deepcopy(raw)
        rnd = random.Random(seed)
        for k in ("core", "k8s", "projects"):
            rnd.shuffle(r2[k])
        assert json.dumps(normalize(r2, RULES, generated_at=T0)) == want


# ---------------------------------------------------------------- stored diffs (Changes tab picker)
def _idx(tmp_path):
    return json.loads((tmp_path / "site/data/diffs/index.json").read_text())


def test_each_run_keeps_its_diff_and_windows_reach_back(tmp_path):
    grown = mini_raw()
    grown["core"].append({"assetType": "run.googleapis.com/Service", "location": "us-east1",
                          "name": "//run.googleapis.com/projects/acme-gcp-cust-services-prod/locations/us-east1/services/new-svc"})
    _run(tmp_path, mini_raw(), "2026-11-01")          # baseline: nothing to diff against, so no daily file
    assert _idx(tmp_path)["daily"] == [] and not (tmp_path / "site/data/diffs/2026-11-01.json").exists()
    _run(tmp_path, grown, "2026-11-05")
    _run(tmp_path, grown, "2026-11-09")
    idx = _idx(tmp_path)
    assert [(d["to"], d["from"]) for d in idx["daily"]] == [("2026-11-09", "2026-11-05"), ("2026-11-05", "2026-11-01")]
    assert json.loads((tmp_path / "site/data/diffs/2026-11-05.json").read_text())["summary"] == {"added": 1}
    # 7 days back from 11-09 is 11-02, so the window starts at 11-01 and still sees new-svc; the daily diff doesn't
    assert [(w["id"], w["from"], w["summary"]) for w in idx["windows"]] == [("7d", "2026-11-01", {"added": 1})]
    assert json.loads((tmp_path / "site/data/diff.json").read_text())["summary"] == {}


def test_same_day_rerun_replaces_its_diff_and_backfill_writes_none(tmp_path):
    _run(tmp_path, mini_raw(), "2026-11-05")
    _run(tmp_path, mini_raw(), "2026-11-06")
    _run(tmp_path, mini_raw(), "2026-11-06")
    assert [d["to"] for d in _idx(tmp_path)["daily"]] == ["2026-11-06"]
    assert _idx(tmp_path)["daily"][0]["from"] == "2026-11-05"      # still vs the previous day, not the morning run
    _run(tmp_path, mini_raw(), "2026-11-02")                       # backfill
    assert [d["to"] for d in _idx(tmp_path)["daily"]] == ["2026-11-06"]
    assert not (tmp_path / "site/data/diffs/2026-11-02.json").exists()


# ---------------------------------------------------------------- audit fixes (2026-11-12)
def test_first_day_rerun_is_a_baseline_not_a_diff_against_itself(tmp_path):
    _run(tmp_path, mini_raw(), "2026-11-06")
    _run(tmp_path, mini_raw(), "2026-11-06")
    d = json.loads((tmp_path / "site/data/diff.json").read_text())
    assert d["from"] is None and "baseline" in d["note"]
    assert _idx(tmp_path)["daily"] == []


def test_backfill_is_gated_against_older_history_not_a_bigger_newer_org(tmp_path):
    small, big = mini_raw(), mini_raw()
    for i in range(10):                       # 3 -> 13 projects (a project only counts once it has a resource)
        pid = f"acme-gcp-new{i}-prod"
        big["projects"].append({"assetType": "cloudresourcemanager.googleapis.com/Project",
                                "name": f"//cloudresourcemanager.googleapis.com/projects/{pid}", "project": f"projects/9{i}"})
        big["core"].append({"assetType": "run.googleapis.com/Service", "location": "us-east1",
                            "name": f"//run.googleapis.com/projects/{pid}/locations/us-east1/services/svc"})
    _run(tmp_path, small, "2026-11-01")
    _run(tmp_path, big, "2026-11-10")
    _run(tmp_path, small, "2026-11-05")       # same size as 11-01; used to be compared with 11-10 and rejected
    site = tmp_path / "site"
    assert (site / "data/history/2026-11-05.json").exists()
    assert json.loads((site / "data/latest.json").read_text())["meta"]["snapshotDate"] == "2026-11-10"


def test_snapshot_date_is_new_york_not_utc():
    late_evening_et = datetime(2026, 11, 7, 1, 30, tzinfo=timezone.utc)    # 20:30 ET on 11-06
    s = normalize(mini_raw(), RULES, generated_at=late_evening_et)
    assert s["meta"]["snapshotDate"] == "2026-11-06"


def test_history_index_drops_dates_the_lifecycle_deleted(tmp_path):
    from footprint.pipeline import KEEP_DAYS, update_history_index
    dest = LocalDest(tmp_path)
    for d in ("2025-01-01", "2026-11-01", "2026-11-12"):
        update_history_index(dest, d)
    assert KEEP_DAYS == 400
    assert json.loads((tmp_path / "data/history/index.json").read_text()) == ["2026-11-01", "2026-11-12"]


def test_google_calls_are_bounded_and_retried():
    from unittest import mock
    import google.auth
    import google.auth.credentials
    from google.api_core import exceptions as gx
    from footprint import collect

    class Creds(google.auth.credentials.Credentials):
        def refresh(self, request):
            self.token = "t"

    with mock.patch.object(google.auth, "default", return_value=(Creds(), "p")):
        svc = collect._discovery("compute", "v1")
    assert svc._http.http.timeout == collect.HTTP_TIMEOUT
    retry = collect._grpc_retry()
    assert retry._predicate(gx.ResourceExhausted("quota")) and retry._predicate(gx.ServiceUnavailable("x"))
    assert not retry._predicate(gx.PermissionDenied("no"))         # permission gaps fail fast -> details.failed

    class Req:
        def __init__(self):
            self.retries = None

        def execute(self, num_retries=0):
            self.retries = num_retries
            return {"items": [1]}

    r = Req()
    coll = mock.Mock(list=mock.Mock(return_value=r), list_next=mock.Mock(return_value=None))
    assert collect._paged(coll, "list") == [1] and r.retries == collect.REST_RETRIES


# ---------------------------------------------------------------- B1: failed lookups must not "resolve" findings
def _snap(date, findings, failed=()):
    return {"meta": {"snapshotDate": date, "failedLookups": list(failed)}, "findings": findings}


def test_carry_over_keeps_findings_whose_lookup_failed():
    from footprint.findings import carry_over
    prev = _snap("2026-11-05", [
        {"id": "eol:p1/db", "rule": "eol-version", "sev": "medium", "title": "db runs MySQL 8.0", "detail": ""},
        {"id": "eol:p2/db", "rule": "eol-version", "sev": "medium", "title": "other", "detail": ""},
        {"id": "open-internet:p3/c1/fw", "rule": "open-internet", "sev": "high", "title": "x", "detail": ""},
        {"id": "no-owner:edp", "rule": "no-owner", "sev": "medium", "title": "y", "detail": ""}])
    snap = _snap("2026-11-06", [], failed=["sql/p1", "firewalls/acme-gcp-vpc-host"])
    assert carry_over(prev, snap) == 2
    ids = {f["id"]: f for f in snap["findings"]}
    assert set(ids) == {"eol:p1/db", "open-internet:p3/c1/fw"}     # p2's SQL was read fine: really resolved
    assert ids["eol:p1/db"]["stale"] == {"lastSeen": "2026-11-05", "reason": "sql lookup failed"}
    # a second failed day keeps the date it was last actually seen
    snap2 = _snap("2026-11-07", [], failed=["sql/p1"])
    carry_over(snap, snap2)
    assert snap2["findings"][0]["stale"]["lastSeen"] == "2026-11-05"
    # a good run drops the stale copy and uses what it found
    snap3 = _snap("2026-11-08", [{"id": "eol:p1/db", "rule": "eol-version", "sev": "medium", "title": "t", "detail": ""}])
    assert carry_over(snap2, snap3) == 0 and "stale" not in snap3["findings"][0]


@pytest.mark.skipif(not FIX.exists(), reason="real fixtures are gitignored")
def test_partial_run_on_real_data_resolves_nothing(tmp_path):
    raw = load_dir(FIX)
    _run(tmp_path, raw, "2026-11-05")
    broken = load_dir(FIX)
    lost = [f"{k}/{p}" for k in ("sql", "functions", "clusters") for p in broken["details"][k]]
    for k in ("sql", "functions", "clusters"):
        broken["details"][k] = {}
    broken["details"]["failed"] = lost
    _run(tmp_path, broken, "2026-11-06")
    d = json.loads((tmp_path / "site/data/diff.json").read_text())
    assert [c for c in d["changes"] if c["category"] == "finding" and c["change"] == "removed"] == []
    latest = json.loads((tmp_path / "site/data/latest.json").read_text())
    assert any(f.get("stale") for f in latest["findings"])


# ---------------------------------------------------------------- B3: latest.json is the commit point
def test_latest_json_is_written_last(tmp_path):
    from footprint import pipeline
    order = []

    class Recording(LocalDest):
        def write(self, path, data, content_type=None):
            order.append(path)
            super().write(path, data, content_type)

    d = tmp_path / "raw"
    save_dir(mini_raw(), d)
    pipeline.run(RULES, Recording(tmp_path / "site"), from_dir=str(d), png=False, snapshot_date="2026-11-06")
    assert order[-1] == "data/latest.json" and order.count("data/latest.json") == 1
    assert not list((tmp_path / "site").rglob("*.tmp-*"))          # LocalDest renames its temp files into place


def test_render_failure_leaves_the_published_site_alone(tmp_path, monkeypatch):
    from footprint import arch
    _run(tmp_path, mini_raw(), "2026-11-05")
    site = tmp_path / "site"
    before = {p: p.read_bytes() for p in site.rglob("*") if p.is_file()}

    def boom(*a, **k):
        raise RuntimeError("svg failed")

    monkeypatch.setattr(arch, "build_svg", boom)
    with pytest.raises(RuntimeError):
        _run(tmp_path, mini_raw(), "2026-11-06")
    after = {p: p.read_bytes() for p in site.rglob("*") if p.is_file()}
    assert after == before
