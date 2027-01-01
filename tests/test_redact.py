"""Audit S2: the published snapshot names no service-account emails or people. Secret names may show (2026-11-13)."""
import json

from footprint.diff import diff
from footprint.model import normalize
from footprint.redact import person, secret_ref, service_account

from test_pipeline import RULES, mini_raw


def test_service_accounts_become_kinds_or_stable_hashes():
    assert service_account("123456789-compute@developer.gserviceaccount.com") == "default compute SA"
    assert service_account("my-proj@appspot.gserviceaccount.com") == "App Engine default SA"
    a = service_account("orders-worker@acme-gcp-cust-services-prod.iam.gserviceaccount.com")
    assert a.startswith("custom SA #") and "orders-worker" not in a
    assert a == service_account("orders-worker@acme-gcp-cust-services-prod.iam.gserviceaccount.com")   # stable
    assert service_account(a) == a                                                                   # idempotent


def test_secret_refs_name_the_secret():
    assert secret_ref("p1", "EXAMPLE_DB_PASSWORD") == "p1/EXAMPLE_DB_PASSWORD" != secret_ref("p2", "EXAMPLE_DB_PASSWORD")


def test_person_labels_keep_one_letter():
    assert person("someone-example.com") == "s…" and person("") == ""


def test_snapshot_has_no_sa_emails():
    raw = mini_raw()
    s = normalize(raw, RULES, snapshot_date="2026-11-06")
    text = json.dumps(s)
    assert "gserviceaccount.com" not in text


def test_diff_does_not_flag_old_emails_against_new_labels():
    new = normalize(mini_raw(), RULES, snapshot_date="2026-11-06")
    old = json.loads(json.dumps(new))
    old["meta"]["snapshotDate"] = "2026-11-05"
    for p in old["projects"].values():
        for f in p["services"].get("fn", []):
            if f.get("serviceAccount", "").startswith("custom SA"):
                f["serviceAccount"] = "orders-worker@acme-gcp-cust-services-prod.iam.gserviceaccount.com"
    changed = [c for c in diff(old, new)["changes"] if "serviceAccount" in c.get("detail", "")]
    assert all("orders-worker" not in c["detail"] for c in changed)
