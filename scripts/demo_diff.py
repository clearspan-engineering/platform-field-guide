"""Fake a "next day" snapshot from the site's latest.json so the Changes tab has content.

    python scripts/demo_diff.py out/site

Local testing only: it rewrites out/site/data with a made-up snapshot dated tomorrow.
Re-run `make run-fixtures` to go back to the real fixture data.
"""
import copy
import json
import sys
from datetime import date, timedelta
from pathlib import Path

from footprint import findings
from footprint.diff import diff
from footprint.pipeline import window_diffs, write_site
from footprint.store import LocalDest

site = Path(sys.argv[1] if len(sys.argv) > 1 else "out/site")
old = json.loads((site / "data" / "latest.json").read_text())
new = copy.deepcopy(old)
new["meta"]["snapshotDate"] = (date.fromisoformat(old["meta"]["snapshotDate"]) + timedelta(days=1)).isoformat()
new["meta"]["source"] = "demo"

P = new["projects"]
if "acme-gcp-catalog-prod" in P:  # a function removed and one added
    fns = P["acme-gcp-catalog-prod"]["services"]["fn"]
    fns.pop(0)
    fns.append({"name": "catalog-demo-new-function", "location": "us-east1", "region": "us-east1", "trigger": "http"})
if "acme-gcp-storefront-prod" in P:  # Redis resized
    for r in P["acme-gcp-storefront-prod"]["services"].get("redis", []):
        r["sizeGb"] = (r.get("sizeGb") or 1) * 2
for c in new["clusters"]:  # a namespace appears, another grows
    if c["name"] == "prod-backend-us-east1":
        c["namespaces"]["demo-new-app"] = {"deploy": 3, "sts": 0, "system": False, "env": "prod", "domain": "platform"}
        if "customer" in c["namespaces"]:
            c["namespaces"]["customer"]["deploy"] += 4

F = new.get("findings") or []
if F:  # three findings resolved, one new
    new["findings"] = F[3:] + [{"id": "demo:new-finding", "rule": "no-owner", "sev": "medium", "title": "Demo finding",
                                "detail": "made up by scripts/demo_diff.py", "team": F[0].get("team", ""), "env": "prod"}]
findings.first_seen(old, new)

dest = LocalDest(site)
write_site(new, diff(old, new), dest, png=False, windows=window_diffs(dest, new, old))
print(f"wrote demo snapshot {new['meta']['snapshotDate']} to {site}; open the Changes tab")
