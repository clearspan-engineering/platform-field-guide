"""Environment and domain classification, driven by config/overrides.yaml."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ENV_SUFFIXES = [  # checked in order; first match wins
    (re.compile(r"-prod-prev$"), "prod-prev"),
    (re.compile(r"-preprod$"), "preprod"),
    (re.compile(r"(-prod|prod01)$"), "prod"),
    (re.compile(r"(-dev|-development|devcluster)$"), "dev"),
    (re.compile(r"-qa$"), "qa"),
    (re.compile(r"(-load|load01)$"), "load"),
    (re.compile(r"-stage$"), "stage"),
]
NS_ENV = re.compile(r"-(dev|development|qa|load|stage|prod|production)(-|$)")
NS_ENV_MAP = {"development": "dev", "production": "prod"}


@dataclass
class Domain:
    id: str
    name: str
    namespaces: list[re.Pattern] = field(default_factory=list)
    projects: list[re.Pattern] = field(default_factory=list)
    labels: dict[str, list[str]] = field(default_factory=dict)
    flag: str | None = None
    shared: bool = False

    def public(self) -> dict:
        d = {"id": self.id, "name": self.name}
        if self.flag:
            d["flag"] = self.flag
        if self.shared:
            d["shared"] = True
        return d


@dataclass
class External:
    id: str
    name: str
    psc_prefix: str
    used_by: dict[str, str] = field(default_factory=dict)
    description: str | None = None

    def target_from(self, rule_name: str) -> str:
        rest = rule_name[len(self.psc_prefix):]
        rest = re.sub(r"-\d+$", "", rest)
        rest = re.sub(r"-(east|west|central|north|south|northeast|southeast)\d+$", "", rest)
        return rest.strip("-") or self.id


@dataclass
class EdgeProvider:
    """Something between the internet and the ingress gateways (config: edge)."""
    id: str
    name: str
    firewall: re.Pattern
    sub: str = ""
    badge: str = ""
    sources: list[str] = field(default_factory=lambda: ["internet"])

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "sub": self.sub, "badge": self.badge or self.name[:3], "from": self.sources}


@dataclass
class SharedTool:
    """A tool every app on a cluster shares (config: shared_tools)."""
    id: str
    name: str
    category: str
    match: list[tuple[re.Pattern, re.Pattern | None]]
    tenancy: str = "all"            # all | mesh
    load: str = ""
    version_workload: re.Pattern | None = None
    version_from_name: bool = False
    version_product: bool = False

    def matches(self, ns: str, workload: str) -> bool:
        return any(n.search(ns) and (w is None or w.search(workload)) for n, w in self.match)

    def version_of(self, workload: str, labels: dict) -> str | None:
        if not self.version_workload:
            return None
        m = self.version_workload.search(workload)
        if not m:
            return None
        if self.version_from_name:
            return ".".join(g for g in m.groups() if g) or None
        v = (labels or {}).get("app.kubernetes.io/version")
        if not v:
            return None
        v = v.lstrip("v")
        return f"{workload.split('-')[0]} {v}" if self.version_product else v

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "category": self.category, "tenancy": self.tenancy, "load": self.load}


def default_config_path() -> Path:
    env = os.environ.get("FOOTPRINT_CONFIG")
    if env:
        return Path(env)
    here = Path.cwd() / "config" / "overrides.yaml"
    if here.exists():
        return here
    return Path(__file__).resolve().parents[2] / "config" / "overrides.yaml"


_EMAIL = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_CONTACT_KEYS = {"area", "email", "teams", "edge", "covers", "department"}


def check_contacts(cfg: dict | None) -> dict:
    """overrides.yaml `contacts:` -> {"source": {...}, "entries": [...]}, in config order. Fails the run on mistakes
    (unknown keys, bad address) instead of silently dropping a contact. Team distribution lists only: people's names
    stay on the source page (the snapshot never names people, see redact.py)."""
    cfg = cfg or {}
    src = cfg.get("source") or {}
    if set(src) - {"title", "url", "checked"}:
        raise ValueError("contacts.source: keys are title, url, checked")
    entries = []
    for i, e in enumerate(cfg.get("entries") or []):
        if not isinstance(e, dict) or not e.get("area"):
            raise ValueError(f"contacts.entries[{i}]: needs an area")
        if set(e) - _CONTACT_KEYS:
            raise ValueError(f"contacts.entries[{i}]: unknown keys {sorted(set(e) - _CONTACT_KEYS)}")
        if e.get("email") and not _EMAIL.match(str(e["email"])):
            raise ValueError(f"contacts.entries[{i}].email: '{e['email']}' is not an email address")
        out = {"area": str(e["area"])}
        if e.get("email"):
            out["email"] = str(e["email"])
        if e.get("covers"):
            out["covers"] = str(e["covers"])
        if e.get("department"):
            out["department"] = str(e["department"])
        out["teams"] = [str(t) for t in e.get("teams") or []]
        out["edge"] = [str(t) for t in e.get("edge") or []]
        entries.append(out)
    return {"source": {k: str(v) for k, v in src.items()}, "entries": entries} if (src or entries) else {}


class Rules:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.org_id = str(cfg["org_id"])
        self.org_name = cfg.get("org_name", self.org_id)
        self.vpc_host = cfg.get("vpc_host_project", "")
        self.region_names: dict[str, str] = cfg.get("regions", {})
        envs = cfg.get("environments", {})
        self._sandbox = [re.compile(p) for p in envs.get("sandbox_patterns", [])]
        self._sandbox_projects = set(envs.get("sandbox_projects", []))
        self._system = re.compile(cfg.get("system_namespace_pattern", r"^(kube-|gke-|default$)"))
        self.domains: list[Domain] = []
        for d in cfg.get("domains", []):
            self.domains.append(Domain(
                id=d["id"], name=d["name"],
                namespaces=[re.compile(p) for p in d.get("namespaces", [])],
                projects=[re.compile(p) for p in d.get("projects", [])],
                labels={k: [str(v) for v in vs] for k, vs in (d.get("labels") or {}).items()},
                flag=d.get("flag"), shared=bool(d.get("shared")),
            ))
        self.fallback_ns = cfg.get("fallback_namespace_domain", "platform")
        self.fallback_project = cfg.get("fallback_project_domain", "other")
        if self.fallback_project not in {d.id for d in self.domains}:
            self.domains.append(Domain(id=self.fallback_project, name="Other"))
        self.externals = [External(id=x["id"], name=x["name"], psc_prefix=x["psc_prefix"],
                                   used_by=x.get("used_by") or {}, description=x.get("description"))
                          for x in cfg.get("externals", [])]
        self.notes: dict[str, str] = cfg.get("notes", {}) or {}
        self.edge = [EdgeProvider(id=e["id"], name=e["name"], firewall=re.compile(e["firewall"]), sub=e.get("sub", ""),
                                  badge=e.get("badge", ""), sources=list(e.get("from") or ["internet"]))
                     for e in cfg.get("edge", []) or []]
        tcfg = cfg.get("teams") or {}
        self._owner_rx = re.compile(tcfg.get("owner_pattern") or r"^(.+?)$")
        self.team_names: dict[str, str] = tcfg.get("names") or {}
        self.team_domains: dict[str, str] = tcfg.get("domains") or {}
        # team -> namespace regexes, for namespaces whose owner label doesn't name a team group (an owner label wins)
        self.team_namespaces = [(re.compile(rx), team) for team, rxs in (tcfg.get("namespaces") or {}).items() for rx in rxs]
        # a second label naming the team id directly (e.g. team=platform-team), used when `owner` names no team group
        self.team_label: str = tcfg.get("team_label") or ""
        # team for app namespaces on sandbox clusters that nothing else assigns
        self.sandbox_team: str = tcfg.get("sandbox") or ""
        # departments = the "Overview" groups on the Platform Services contacts page (Ecommerce, IS Marketing, ...)
        self.departments: list[dict] = []
        self._team_dept: dict[str, str] = {}
        for did, d in (tcfg.get("departments") or {}).items():
            for t in d.get("teams") or []:
                if t in self._team_dept:
                    raise ValueError(f"teams.departments: team '{t}' is in both '{self._team_dept[t]}' and '{did}'")
                self._team_dept[t] = did
            self.departments.append({"id": str(did), "name": str(d.get("name") or did), "teams": [str(t) for t in d.get("teams") or []]})
        self.contacts: dict = {}   # set after teams (department ids are checked against teams.departments)
        self.contacts = check_contacts(cfg.get("contacts"))
        bad = sorted({e["department"] for e in self.contacts.get("entries", []) if e.get("department")} - {d["id"] for d in self.departments})
        if bad:
            raise ValueError(f"contacts.entries: unknown department {bad} (define it in teams.departments)")
        self.findings: dict = cfg.get("findings") or {}
        from .findings import check_config
        check_config(self.findings)
        self.shared_tools: list[SharedTool] = []
        for t in cfg.get("shared_tools", []) or []:
            v = t.get("version") or {}
            self.shared_tools.append(SharedTool(
                id=t["id"], name=t["name"], category=t.get("category", "other"),
                match=[(re.compile(m["ns"]), re.compile(m["workload"]) if m.get("workload") else None) for m in t["match"]],
                tenancy=t.get("tenancy", "all"), load=" ".join((t.get("load") or "").split()),
                version_workload=re.compile(v["workload"]) if v.get("workload") else None,
                version_from_name=v.get("from") == "name",
                version_product=v.get("label") == "product",
            ))
        self.unlinked_projects: list[str] = list((cfg.get("diagram") or {}).get("unlinked_projects", []))

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Rules":
        p = Path(path) if path else default_config_path()
        with open(p) as f:
            return cls(yaml.safe_load(f))

    # ---------------------------------------------------------------- environments
    def is_sandbox_name(self, name: str) -> bool:
        return any(p.search(name) for p in self._sandbox)

    def project_env(self, pid: str) -> str:
        if pid in self._sandbox_projects or self.is_sandbox_name(pid):
            return "sandbox"
        for rx, env in ENV_SUFFIXES:
            if rx.search(pid):
                return env
        return "shared"

    def cluster_env(self, project: str, name: str) -> str:
        """prod | prod-prev | non-prod | sandbox | shared"""
        if self.is_sandbox_name(name):
            return "sandbox"
        pe = self.project_env(project)
        if pe in ("prod", "prod-prev", "sandbox", "shared"):
            return pe
        return "non-prod"

    def namespace_env(self, ns: str, cluster_env: str) -> str:
        m = NS_ENV.search(ns)
        if m:
            return NS_ENV_MAP.get(m.group(1), m.group(1))
        return cluster_env

    def is_system_namespace(self, ns: str) -> bool:
        return bool(self._system.match(ns))

    # ---------------------------------------------------------------- domains
    def namespace_domain(self, ns: str) -> str | None:
        if self.is_system_namespace(ns):
            return None
        for d in self.domains:
            if any(p.search(ns) for p in d.namespaces):
                return d.id
        return self.fallback_ns

    def project_domain(self, pid: str, labels: dict | None = None) -> str:
        labels = labels or {}
        for d in self.domains:
            if any(str(labels.get(k)) in vs for k, vs in d.labels.items() if k in labels):
                return d.id
        for d in self.domains:
            if any(p.search(pid) for p in d.projects):
                return d.id
        return self.fallback_project

    # ---------------------------------------------------------------- teams
    def owner_team(self, owner: str | None) -> str | None:
        """Namespace owner label -> team id, or None when it isn't a team group (missing, or a person)."""
        if not owner:
            return None
        m = self._owner_rx.match(owner)
        return m.group(1) if m else None

    def namespace_team(self, ns: str) -> str | None:
        """Team set in overrides.yaml teams.namespaces, for a namespace with no team owner label."""
        return next((t for rx, t in self.team_namespaces if rx.search(ns)), None)

    def team_department(self, tid: str) -> str | None:
        return self._team_dept.get(tid)

    def team_name(self, tid: str) -> str:
        return self.team_names.get(tid) or tid.replace("-", " ").title()

    def region_label(self, region: str) -> str:
        n = self.region_names.get(region)
        return f"{region} · {n}" if n else region
