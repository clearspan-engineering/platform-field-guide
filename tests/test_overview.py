"""Overview dashboard data (2026-11-12): posture ratios and data/trend.json."""
import json
from pathlib import Path

from footprint.collect import save_dir
from footprint.findings import posture
from footprint.model import normalize
from footprint.pipeline import KEEP_DAYS, run, trend_row, update_trend
from footprint.store import LocalDest

from test_pipeline import RULES, mini_raw

FIX = Path("fixtures/2026-11-06")


def _run(tmp_path, raw, date, **kw):
    d = tmp_path / f"raw-{date}"
    save_dir(raw, d)
    return run(RULES, LocalDest(tmp_path / "site"), from_dir=str(d), png=False, snapshot_date=date, **kw)


def test_posture_counts_prod_populations_and_skips_empty_ones():
    s = normalize(mini_raw(), RULES, snapshot_date="2026-11-06")
    p = {x["id"]: x for x in s["posture"]}
    assert all(0 <= x["ok"] <= x["total"] for x in s["posture"])
    assert all(x["total"] > 0 for x in s["posture"])                 # nothing to measure -> no meter
    app_prod = [v for c in s["clusters"] for v in c["namespaces"].values() if not v["system"] and v["env"] == "prod"]
    if app_prod:
        assert p["owner"]["total"] == len(app_prod)


def test_posture_sql_supported_agrees_with_eol_findings():
    s = {"projects": {"p": {"env": "prod", "services": {"sql": [
            {"name": "a", "version": "MYSQL_8_0", "ha": True}, {"name": "b", "version": "MYSQL_8_4", "ha": False},
            {"name": "a-replica", "version": "MYSQL_8_4", "ha": False, "replicaOf": "a"}]}},
         "q": {"env": "dev", "services": {"sql": [{"name": "c", "version": "MYSQL_5_7", "ha": False}]}}},
         "clusters": [], "findings": [{"id": "eol:p/a", "rule": "eol-version", "sev": "medium"}]}
    p = {x["id"]: (x["ok"], x["total"]) for x in posture(s)}
    assert p["sql-supported"] == (2, 3)          # prod only; replicas count for version
    assert p["sql-ha"] == (1, 2)                 # replicas don't need their own HA
    assert "redis-ha" not in p                   # no prod Redis: no meter


def test_trend_upserts_days_and_survives_reruns_and_backfills(tmp_path):
    _run(tmp_path, mini_raw(), "2026-11-05")
    _run(tmp_path, mini_raw(), "2026-11-06")
    _run(tmp_path, mini_raw(), "2026-11-06")           # same-day re-run replaces its row
    _run(tmp_path, mini_raw(), "2026-11-01")           # backfill inserts in date order
    t = json.loads((tmp_path / "site/data/trend.json").read_text())
    assert [r["date"] for r in t["days"]] == ["2026-11-01", "2026-11-05", "2026-11-06"]
    r = t["days"][-1]
    assert set(r) == {"date", "open", "openProd", "openOld", "accepted", "counts", "posture"}
    assert set(r["open"]) == {"high", "medium", "low"}


def test_trend_row_excludes_accepted_and_trend_is_pruned(tmp_path):
    snap = {"meta": {"snapshotDate": "2026-11-06"}, "projects": {}, "clusters": [], "posture": [],
            "findings": [{"id": "a", "sev": "high", "env": "prod"}, {"id": "b", "sev": "low", "accepted": {"reason": "x"}}]}
    r = trend_row(snap)
    assert r["open"] == {"high": 1, "medium": 0, "low": 0} and r["openProd"] == 1 and r["accepted"] == 1
    dest = LocalDest(tmp_path)
    old = dict(snap, meta={"snapshotDate": "2025-01-01"})
    update_trend(dest, old)
    update_trend(dest, snap)
    assert KEEP_DAYS == 400
    assert [d["date"] for d in json.loads((tmp_path / "data/trend.json").read_text())["days"]] == ["2026-11-06"]


# ---------------------------------------------------------------- finding age (manager view, 2026-11-12)
def _snap(date, ids, prev_meta=None):
    return {"meta": {"snapshotDate": date, **(prev_meta or {})},
            "findings": [{"id": i, "rule": "no-ha", "sev": "high", "title": i, "detail": "", "team": "t1"} for i in ids]}


def test_first_seen_carries_forward_and_counts_age():
    from footprint.findings import first_seen
    a = _snap("2026-11-01", ["x", "y"])
    first_seen(None, a)
    assert [f["firstSeen"] for f in a["findings"]] == ["2026-11-01"] * 2 and a["meta"]["firstSeenFrom"] == "2026-11-01"
    b = _snap("2026-12-05", ["x", "z"])
    first_seen(a, b)
    by = {f["id"]: f for f in b["findings"]}
    assert by["x"]["firstSeen"] == "2026-11-01" and by["x"]["ageDays"] == 34
    assert by["z"]["firstSeen"] == "2026-12-05" and by["z"]["ageDays"] == 0
    assert b["meta"]["firstSeenFrom"] == "2026-11-01"


def test_first_seen_from_a_snapshot_without_the_field_uses_its_date():
    from footprint.findings import first_seen
    old = _snap("2026-11-01", ["x"])                      # written before firstSeen existed
    new = _snap("2026-11-03", ["x"])
    first_seen(old, new)
    assert new["findings"][0]["firstSeen"] == "2026-11-01" and new["meta"]["firstSeenFrom"] == "2026-11-01"


def test_diff_tags_finding_changes_with_team_and_time_to_resolve():
    from footprint.diff import diff
    from footprint.findings import first_seen
    a = _snap("2026-11-01", ["x", "y"]); first_seen(None, a)
    b = _snap("2026-11-11", ["y", "n"]); first_seen(a, b)
    d = diff(a, b)
    by = {(c["change"], c["name"]): c for c in d["changes"] if c["category"] == "finding"}
    assert by[("removed", "x")]["daysOpen"] == 10 and by[("removed", "x")]["team"] == "t1"
    assert by[("added", "n")]["sev"] == "high" and "daysOpen" not in by[("added", "n")]
    assert d["findingStats"] == {"new": 1, "resolved": 1, "medianDaysToResolve": 10, "resolvedWithAge": 1}


def test_runs_stamp_ages_and_trend_counts_old_ones(tmp_path):
    _run(tmp_path, mini_raw(), "2026-10-01")
    _run(tmp_path, mini_raw(), "2026-11-05")
    snap = json.loads((tmp_path / "site/data/latest.json").read_text())
    assert snap["findings"] and all(f["firstSeen"] == "2026-10-01" and f["ageDays"] == 35 for f in snap["findings"])
    t = json.loads((tmp_path / "site/data/trend.json").read_text())["days"]
    assert t[0]["openOld"] == 0 and t[-1]["openOld"] == sum(t[-1]["open"].values())
