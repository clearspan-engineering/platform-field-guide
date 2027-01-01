"""Gather raw inventory, either live from GCP or from a saved directory.

Raw format (same shape as `gcloud ... --format=json`, camelCase keys):

    <dir>/core.json        Cloud Asset Inventory: clusters, node pools, functions, Run, SQL, Redis, ...
    <dir>/k8s.json         Cloud Asset Inventory: namespaces, Deployments, StatefulSets
    <dir>/projects.json    Cloud Asset Inventory: projects and folders
    <dir>/details/functions/<project>.json   Cloud Functions v2 list (prod projects)
    <dir>/details/redis/<project>.json       Memorystore Redis list
    <dir>/details/sql/<project>.json         Cloud SQL instances list
    <dir>/details/firewalls/<project>.json   VPC firewall rules (Shared VPC host): who may reach GKE nodes
    <dir>/details/clusters/<project>.json    GKE clusters list (node pool network tags, network)
"""
from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

log = logging.getLogger(__name__)

CORE_TYPES = [
    "container.googleapis.com/Cluster",
    "container.googleapis.com/NodePool",
    "cloudfunctions.googleapis.com/Function",
    "cloudfunctions.googleapis.com/CloudFunction",
    "run.googleapis.com/Service",
    "sqladmin.googleapis.com/Instance",
    "redis.googleapis.com/Instance",
    "spanner.googleapis.com/Instance",
    "composer.googleapis.com/Environment",
    "appengine.googleapis.com/Application",
    "compute.googleapis.com/ForwardingRule",
]
K8S_TYPES = ["k8s.io/Namespace", "apps.k8s.io/Deployment", "apps.k8s.io/StatefulSet", "apps.k8s.io/DaemonSet"]
PROJECT_TYPES = ["cloudresourcemanager.googleapis.com/Project", "cloudresourcemanager.googleapis.com/Folder"]
DETAIL_KINDS = ("functions", "redis", "sql", "firewalls", "clusters")

# Every Google call is bounded and retried, so one throttled or hung request can't lose a project's details (which
# would make its findings look resolved) or stall the run until the Job deadline kills it with nothing written.
HTTP_TIMEOUT = 60        # seconds per REST request (socket timeout; httplib2 has none by default)
REST_RETRIES = 3         # googleapiclient retries 429, 5xx and connection errors with exponential backoff
GRPC_PAGE_TIMEOUT = 120  # seconds per gRPC page request
GRPC_TOTAL = 300         # seconds of retrying per gRPC page before giving up


# ---------------------------------------------------------------------------- directory
def load_dir(path: str | Path) -> dict:
    p = Path(path)
    raw = {k: json.loads((p / f"{k}.json").read_text()) for k in ("core", "k8s", "projects")}
    raw["details"] = {}
    for kind in DETAIL_KINDS:
        d = p / "details" / kind
        raw["details"][kind] = {f.stem: json.loads(f.read_text()) for f in sorted(d.glob("*.json"))} if d.exists() else {}
    f = p / "details" / "failed.json"
    raw["details"]["failed"] = json.loads(f.read_text()) if f.exists() else []
    return raw


def save_dir(raw: dict, path: str | Path) -> None:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    for k in ("core", "k8s", "projects"):
        (p / f"{k}.json").write_text(json.dumps(raw[k]))
    for kind, per in raw.get("details", {}).items():
        if kind == "failed":
            (p / "details").mkdir(parents=True, exist_ok=True)
            (p / "details" / "failed.json").write_text(json.dumps(per))
            continue
        d = p / "details" / kind
        d.mkdir(parents=True, exist_ok=True)
        for proj, items in per.items():
            (d / f"{proj}.json").write_text(json.dumps(items))


# ---------------------------------------------------------------------------- live
def _grpc_retry():
    """Retry for the gRPC clients (CAI, Functions, Redis). Their defaults retry only UNAVAILABLE (CAI) or nothing;
    quota exhaustion (RESOURCE_EXHAUSTED) is the likely failure for an org-wide search."""
    from google.api_core import exceptions as gx
    from google.api_core.retry import Retry, if_exception_type
    return Retry(predicate=if_exception_type(gx.ServiceUnavailable, gx.ResourceExhausted, gx.DeadlineExceeded,
                                             gx.InternalServerError, gx.TooManyRequests),
                 initial=1.0, maximum=30.0, multiplier=2.0, timeout=GRPC_TOTAL)


def _discovery(api: str, version: str):
    """googleapiclient service whose HTTP transport has a socket timeout. Built per call: httplib2 isn't thread-safe."""
    import google.auth
    import google_auth_httplib2
    import httplib2
    from googleapiclient import discovery
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    http = google_auth_httplib2.AuthorizedHttp(creds, http=httplib2.Http(timeout=HTTP_TIMEOUT))
    return discovery.build(api, version, http=http, cache_discovery=False)


def _to_dict(msg) -> dict:
    """proto-plus message -> camelCase dict, matching gcloud's JSON output."""
    # enum names as strings (tier "STANDARD_HA", not 3), camelCase keys like gcloud.
    return json.loads(type(msg).to_json(msg, use_integers_for_enums=False, indent=0))


def search(org_id: str, asset_types: list[str]) -> list[dict]:
    from google.cloud import asset_v1

    client = asset_v1.AssetServiceClient()
    req = asset_v1.SearchAllResourcesRequest(scope=f"organizations/{org_id}", asset_types=asset_types, page_size=500)
    pages = client.search_all_resources(request=req, retry=_grpc_retry(), timeout=GRPC_PAGE_TIMEOUT)
    out = [_to_dict(r) for r in pages]
    log.info("asset search %s: %d results", ",".join(t.split("/")[-1] for t in asset_types), len(out))
    return out


def collect_live_inventory(org_id: str) -> dict:
    with ThreadPoolExecutor(max_workers=3) as ex:
        core, k8s, projects = ex.map(lambda ts: search(org_id, ts), [CORE_TYPES, K8S_TYPES, PROJECT_TYPES])
    return {"core": core, "k8s": k8s, "projects": projects, "details": {k: {} for k in DETAIL_KINDS}}


def _functions(project: str) -> list[dict]:
    from google.cloud import functions_v2
    c = functions_v2.FunctionServiceClient()
    return [_to_dict(f) for f in c.list_functions(parent=f"projects/{project}/locations/-",
                                                   retry=_grpc_retry(), timeout=GRPC_PAGE_TIMEOUT)]


def _redis(project: str) -> list[dict]:
    from google.cloud import redis_v1
    c = redis_v1.CloudRedisClient()
    return [_to_dict(i) for i in c.list_instances(parent=f"projects/{project}/locations/-",
                                                   retry=_grpc_retry(), timeout=GRPC_PAGE_TIMEOUT)]


def _sql(project: str) -> list[dict]:
    svc = _discovery("sqladmin", "v1beta4")
    items, req = [], svc.instances().list(project=project)
    while req is not None:
        resp = req.execute(num_retries=REST_RETRIES)
        items += resp.get("items", [])
        req = svc.instances().list_next(req, resp)
    return items


def _paged(coll, method: str, **kw) -> list[dict]:
    items, req = [], getattr(coll, method)(**kw)
    while req is not None:
        resp = req.execute(num_retries=REST_RETRIES)
        items += resp.get("items", resp.get("clusters", []))
        nxt = getattr(coll, method + "_next", None)
        req = nxt(req, resp) if nxt else None
    return items


def _firewalls(project: str) -> list[dict]:
    return _paged(_discovery("compute", "v1").firewalls(), "list", project=project)


def _clusters(project: str) -> list[dict]:
    c = _discovery("container", "v1").projects().locations().clusters()
    return _paged(c, "list", parent=f"projects/{project}/locations/-")


_FETCH = {"functions": _functions, "redis": _redis, "sql": _sql, "firewalls": _firewalls, "clusters": _clusters}


def collect_live_details(wanted: dict[str, list[str]]) -> dict:
    """wanted: {"functions": [project, ...], "redis": [...], "sql": [...]}"""
    jobs = [(k, p) for k, ps in wanted.items() for p in ps]
    out: dict = {k: {} for k in DETAIL_KINDS}
    failed: list[str] = []

    def run(job):
        kind, proj = job
        try:
            return kind, proj, _FETCH[kind](proj)
        except Exception as e:  # one project's permissions shouldn't sink the run
            log.warning("details %s/%s failed: %s", kind, proj, e)
            return kind, proj, None

    with ThreadPoolExecutor(max_workers=8) as ex:
        for kind, proj, items in ex.map(run, jobs):
            if items is not None:
                out[kind][proj] = items
            else:
                failed.append(f"{kind}/{proj}")
    log.info("details: %s", {k: len(v) for k, v in out.items() if k in DETAIL_KINDS})
    if failed:
        log.warning("details failed for %d lookups: %s", len(failed), ", ".join(sorted(failed)))
    out["failed"] = sorted(failed)   # model turns these into meta.warnings; save_dir/load_dir keep them
    return out
