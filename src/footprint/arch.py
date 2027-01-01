"""Prod architecture diagram (Google Cloud diagram style) generated from a snapshot.

mode="web"        colours are CSS variables, so the page's light/dark theme applies (inline it in HTML).
mode="standalone" literal light colours, for architecture-light.svg / architecture.png (docs, slides).

In web mode every card, box, namespace row and link is wrapped in <g data-ref="...">, which the page's detail panel
(web/panel.js) looks up. Refs are graph node ids (graph.py: project:, cluster:, fn:, sql:, ...) or diagram-only ones:
  group:<kind>:<project>:<region>   a card that stands for several resources ("12 functions")
  nsgroup:<project>/<cluster>/<domain>, ingress:<project>/<cluster>, topics:<project>, glb:<project>
  ext:<external>, edgep:<edge id>, vpn:<name>, psa, internet, corp
  rel:<type>|<from ref>|<to ref>    a drawn link; type says why it exists (inf, conn, fw, open, unverified,
                                    internet, behind, ipsec, replica)
Standalone output carries none of this, so the PNG and the light SVG are unchanged.
"""
from __future__ import annotations

import html
from collections import Counter, defaultdict
from contextlib import contextmanager

from .model import region_of

LIGHT = {
    "ink": "#1f2933", "muted": "#5f6b76", "canvas": "#ffffff", "gcp-line": "#9aa5b1", "region": "#f4f7fb",
    "region-line": "#7b93b3", "proj": "#eef2f6", "proj-line": "#c3ccd6", "host": "#eaf4ee", "host-line": "#9cc4ab",
    "extbox": "#fbf6ec", "ext-line": "#c9a463", "card": "#ffffff", "card-line": "#d4dbe2", "gkebox": "#eef4ff",
    "gke-line": "#5b8def", "nsr": "#ffffff", "edge": "#3d4a57", "edge-inf": "#7c8a97", "lbl": "#ffffff",
    "k-gke": "#2f6fe0", "k-fn": "#d38a0c", "k-run": "#0f8f80", "k-sql": "#6b4bc7", "k-redis": "#cc3b31",
    "k-spanner": "#b23d87", "k-composer": "#3f8a2a", "k-net": "#2b8a5c", "k-pubsub": "#c25f12", "k-ext": "#7a6a52",
}
UI = "Roboto, 'Helvetica Neue', Arial, sans-serif"
MONO = "'Roboto Mono', Menlo, Consolas, monospace"
KIND = {
    "gke": ("GKE", "k-gke"), "fn": ("Fn", "k-fn"), "run": ("Run", "k-run"), "sql": ("SQL", "k-sql"),
    "redis": ("Rds", "k-redis"), "spanner": ("Spn", "k-spanner"), "composer": ("Air", "k-composer"),
    "lb": ("LB", "k-net"), "vpn": ("VPN", "k-net"), "psc": ("PSC", "k-net"), "vpc": ("VPC", "k-net"),
    "conn": ("Con", "k-net"), "pubsub": ("P/S", "k-pubsub"), "ext": ("Ext", "k-ext"), "edge": ("Edg", "k-ext"),
}
TRIG = {"http": "HTTP", "pubsub": "Pub/Sub", "gcs": "GCS", "eventarc": "Eventarc", "firestore": "Firestore", "event": "event"}
E = html.escape

DX = 280                # outside-world gutter: internet, edge providers (CDN/WAF, Apigee), corporate network
GX = 200 + DX           # Google Cloud boundary
RG = 70                 # right gutter: connector bus + per-project function counts
W = 1500 + DX + RG
LX, LW = 228 + DX, 452  # GKE column
RX, RW = 830 + DX, 620  # team-project column
CW, CG = 196, 8         # card width / gap inside team boxes
ROWH = 24


def trunc(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


class Canvas:
    def __init__(self, mode: str):
        self.mode = mode
        self.back, self.mid, self.edges, self.front = [], [], [], []
        self._hit = 0  # >0 inside a link group: paths get a wide invisible twin so they are easy to click

    @contextmanager
    def ref(self, layer, ref, label=None, edge=False):
        """Wrap what's drawn inside in a clickable group (web mode only). Nodes are focusable; links are not
        (each node's panel lists its links, so keyboard users don't need 100+ extra tab stops)."""
        if self.mode != "web" or not ref:
            yield
            return
        if edge:
            layer.append(f'<g class="rel" data-ref="{E(ref)}">')
            self._hit += 1
        else:
            layer.append(f'<g class="hot" data-ref="{E(ref)}" tabindex="0" role="button" aria-label="{E(label or ref)}">')
        try:
            yield
        finally:
            layer.append("</g>")
            if edge:
                self._hit -= 1

    def c(self, tok: str) -> str:
        return f"var(--{tok})" if self.mode == "web" else LIGHT[tok]

    # primitives ---------------------------------------------------------------
    def rect(self, layer, x, y, w, h, fill, stroke=None, rx=4, dash=None, sw=1.0, opacity=None):
        st = f"fill:{self.c(fill)};" + (f"stroke:{self.c(stroke)};stroke-width:{sw};" if stroke else "")
        if dash:
            st += f"stroke-dasharray:{dash};"
        if opacity is not None:
            st += f"opacity:{opacity};"
        layer.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{rx}" style="{st}"/>')

    def text(self, layer, x, y, s, size=12, color="ink", weight=None, anchor=None, mono=False, opacity=None, ls=None):
        st = f"fill:{self.c(color)};font-family:{MONO if mono else UI};font-size:{size}px;"
        if weight:
            st += f"font-weight:{weight};"
        if opacity is not None:
            st += f"opacity:{opacity};"
        if ls:
            st += f"letter-spacing:{ls};"
        a = f' text-anchor="{anchor}"' if anchor else ""
        layer.append(f'<text x="{x:.1f}" y="{y:.1f}"{a} style="{st}">{E(s)}</text>')

    def path(self, d, inferred=False, arrow=True, layer=None, color=None):
        st = (f"fill:none;stroke:{self.c('edge-inf')};stroke-width:1.2;stroke-dasharray:5 4;" if inferred
              else f"fill:none;stroke:{self.c(color or 'edge')};stroke-width:1.4;")
        if self._hit:
            (layer if layer is not None else self.edges).append(
                f'<path class="hit" d="{d}" style="fill:none;stroke:transparent;stroke-width:12"/>')
        (layer if layer is not None else self.edges).append(
            f'<path d="{d}" style="{st}"{" marker-end=" + chr(34) + "url(#ah)" + chr(34) if arrow else ""}/>')

    def label(self, x, y, s, anchor="middle"):
        w = len(s) * 6.1 + 10
        bx = x - w / 2 if anchor == "middle" else (x if anchor == "start" else x - w)
        self.rect(self.edges, bx, y - 10, w, 15, "lbl", "card-line", rx=3)
        self.text(self.edges, bx + w / 2, y + 1, s, 10.5, "muted", anchor="middle")

    # components -------------------------------------------------------------
    def card(self, x, y, w, kind, title, sub, h=44, badge=None, ref=None):
        g, tok = KIND[kind]
        g = badge or g
        maxc = int((w - 50) / 6.3)
        with self.ref(self.front, ref, f"{title}: {sub}" if sub else title):
            self.rect(self.front, x, y, w, h, "card", "card-line")
            self.rect(self.front, x + 8, y + (h - 28) / 2, 28, 28, tok, rx=5)
            self.front.append(f'<text x="{x + 22:.1f}" y="{y + h / 2 + 3.5:.1f}" text-anchor="middle" '
                              f'style="fill:#ffffff;font-family:{UI};font-size:10px;font-weight:700">{E(g)}</text>')
            self.text(self.front, x + 44, y + h / 2 - 3, trunc(title, maxc), 12.5, weight=500)
            self.text(self.front, x + 44, y + h / 2 + 12, trunc(sub, int((w - 50) / 5.3)), 11, "muted")

    def box(self, x, y, w, h, label, note="", style="proj", ref=None):
        fill, line = {"proj": ("proj", "proj-line"), "host": ("host", "host-line"), "ext": ("extbox", "ext-line")}[style]
        with self.ref(self.back, ref, f"{label}: {note}" if note else label):
            self.rect(self.back, x, y, w, h, fill, line, rx=6, dash="5 3" if style == "ext" else None)
            self.text(self.back, x + 10, y + 16, label, 12, weight=500, mono=True)
            if note:
                self.text(self.back, x + w - 10, y + 16, trunc(note, int((w - len(label) * 7.4 - 30) / 5.8)), 11, "muted", anchor="end")


# ------------------------------------------------------------------------------ card builders
# A card is (kind, title, sub, ref); ref is what the page's detail panel opens (see the module docstring).
def _fn_card(items: list[dict], pid: str, scope: str) -> tuple:
    n = len(items)
    trig = Counter(f.get("trigger") for f in items if f.get("trigger"))
    conn = sum(1 for f in items if f.get("vpcConnector"))
    if n == 1:
        t = items[0].get("trigger")
        sub = f"{TRIG.get(t, t)} trigger" if t and t != "http" else (items[0].get("runtime") or "HTTP")
        return ("fn", items[0]["name"], sub, f"fn:{pid}/{items[0]['name']}")
    if trig:
        parts = [f"{c} {TRIG.get(t, t)}" for t, c in trig.most_common(2)]
        if len(trig) == 1 and conn:
            parts.append(f"{conn} via connector")
        sub = " · ".join(parts)
    else:
        sub = "Cloud Functions"
    return ("fn", f"{n} functions", sub, f"group:fn:{pid}:{scope}")


def _redis_cards(items: list[dict], pid: str, scope: str) -> list[tuple]:
    def spec(i):
        tier = {"STANDARD_HA": "Standard HA", "BASIC": "Basic"}.get(i.get("tier", ""), i.get("tier", "") or "Redis")
        size = f" {i['sizeGb']} GB" if i.get("sizeGb") else ""
        base = f"{tier}{size}"
        ver = f" · Redis {i['version']}" if i.get("version") else ""
        return base + ver if len(base + ver) <= 26 else base
    if len(items) <= 2:
        return [("redis", i["name"], spec(i), f"redis:{pid}/{i['name']}") for i in items]
    main = [i for i in items if "stage" not in i["name"]]
    stage = len(items) - len(main)
    title = f"{len(main)} Redis" + (f"  (+{stage} stage)" if stage else "")
    return [("redis", title, spec(main[0] if main else items[0]), f"group:redis:{pid}:{scope}")]


def _sql_card(i: dict, pid: str) -> tuple:
    parts = [i.get("version") or "Cloud SQL"]
    if i.get("replicaOf"):
        parts.append("read replica")
    elif "ha" in i:
        parts.append("HA" if i["ha"] else "zonal")
    if i.get("vcpu"):
        parts.append(f"{i['vcpu']} vCPU")
    return ("sql", i["name"], " · ".join(parts), f"sql:{pid}/{i['name']}")


def project_cards(pid: str, P: dict, region_ok, include_lb=True, scope: str = "") -> list[tuple]:
    s = P["services"]
    pick = lambda k: [i for i in s.get(k, []) if region_ok(i)]
    cards = []
    fns = pick("fn")
    if fns:
        cards.append(_fn_card(fns, pid, scope))
        topics = {f["topic"] for f in fns if f.get("topic")}
        if len(topics) >= 2:
            n = sum(1 for f in fns if f.get("trigger") == "pubsub")
            cards.append(("pubsub", f"{len(topics)} Pub/Sub topics", f"trigger {n} functions", f"topics:{pid}"))
    if include_lb and P["lbs"].get("globalExternal"):
        cards.append(("lb", f"{P['lbs']['globalExternal']} global HTTPS LBs", "external load balancers", f"glb:{pid}"))
    cards += _redis_cards(pick("redis"), pid, scope)
    cards += [_sql_card(i, pid) for i in pick("sql")]
    cards += [("spanner", i["name"], f"Spanner · {i['location']}" if any(ch.isdigit() for ch in i["location"])
               else f"Spanner · multi-region '{i['location']}'", f"spanner:{pid}/{i['name']}") for i in pick("spanner")]
    run = pick("run")
    cards += [("composer", i["name"], "Composer · Airflow" + (f" + {len(run)} Cloud Run" if run else ""), f"composer:{pid}/{i['name']}")
              for i in pick("composer")]
    if run and not pick("composer"):
        cards.append(("run", f"{len(run)} Cloud Run" if len(run) > 1 else run[0]["name"], run[0]["name"] if len(run) > 1 else "Cloud Run service",
                      f"group:run:{pid}:{scope}" if len(run) > 1 else f"run:{pid}/{run[0]['name']}"))
    return cards


# ------------------------------------------------------------------------------ main
def build_svg(S: dict, mode: str = "web") -> str:
    cv = Canvas(mode)
    P = S["projects"]
    doms = S["domains"]
    dname = {d["id"]: d["name"] for d in doms}
    order = {d["id"]: i for i, d in enumerate(doms)}
    net = S["network"]
    vpc_host = net.get("vpcHost", "")
    region_names = S["meta"].get("regions", {})
    unlinked = set(S["meta"].get("diagram", {}).get("unlinkedProjects", []))

    prod_clusters = [c for c in S["clusters"] if c["env"] in ("prod", "shared")
                     and any(not v["system"] and v["deploy"] + v["sts"] > 0 for v in c["namespaces"].values())]
    reg_count = Counter(c["region"] for c in prod_clusters)
    primary = reg_count.most_common(1)[0][0] if reg_count else "us-east1"
    known = set(region_names) | {primary}
    norm = lambda r: r if r in known else primary
    item_region = lambda i: norm(i.get("region") or region_of(i.get("location")))
    prod_projects = {p: v for p, v in P.items() if v["env"] == "prod"}
    secondary = sorted({item_region(i) for v in prod_projects.values() for k in v["services"] for i in v["services"][k]} - {primary})

    host_projects = sorted({c["project"] for c in prod_clusters if c["region"] == primary},
                           key=lambda p: (-sum(1 for c in prod_clusters if c["project"] == p and
                                                any(v["domain"] not in (None, "platform") for v in c["namespaces"].values())), p))
    in_primary = lambda i: item_region(i) == primary

    # ---------------------------------------------------------------- right column entries
    right = []
    for p, v in prod_projects.items():
        if p in host_projects or p == vpc_host:
            continue
        cards = project_cards(p, v, in_primary, scope=primary)
        if cards:
            right.append(((order.get(v["domain"], 99), p), "proj", p, cards))
    prod_psc = [x for x in net.get("psc", []) if x["env"] == "prod"]
    ext_names = {x["external"]: x["name"] for x in net.get("psc", [])}
    for xid, usage in net.get("externalUsage", {}).items():
        targets = [x for x in prod_psc if x["external"] == xid]
        if not targets:
            continue
        rank = min((order.get(d, 99) for d in usage), default=99)
        cards = [("ext", x["target"], f"{x['count']} PSC endpoints", f"psc:{xid}/{x['target']}") for x in targets]
        right.append(((rank, "~"), "ext", xid, cards))
    right.sort(key=lambda r: r[0])

    TOP = 30
    R1 = TOP + 40
    VY = R1 + 34
    RY0 = VY + 74 + 18
    tbox = {}  # key -> (y, h)
    sql_pos = {}  # sql name -> (x_right, y_mid, project)
    y = RY0
    for _, kind, key, cards in right:
        rows = (len(cards) + 2) // 3
        h = 28 + rows * 44 + (rows - 1) * 6 + 8
        if kind == "ext":
            cv.box(RX, y, RW, h, ext_names.get(key, key), f"external · via PSC endpoints in {vpc_host}", "ext", ref=f"ext:{key}")
        else:
            v = P[key]
            cv.box(RX, y, RW, h, key, v.get("note") or dname.get(v["domain"], ""), "proj", ref=f"project:{key}")
        for i, (k, t, s, rf) in enumerate(cards):
            r, c = divmod(i, 3)
            cx, cy = RX + 10 + c * (CW + CG), y + 26 + r * 50
            cv.card(cx, cy, CW, k, t, s, ref=rf)
            if k == "sql":
                sql_pos[t] = (cx + CW, cy + 22, key)
        tbox[(kind, key)] = (y, h)
        y += h + 10
    right_end = y

    # ---------------------------------------------------------------- left column (GKE hosts)
    ns_rows = []  # (y_mid, x_right, [targets])
    ingress_y = []
    y = RY0
    for hp in host_projects:
        v = P.get(hp, {"services": {}, "lbs": {"k8s": []}, "domain": "platform"})
        cls = [c for c in prod_clusters if c["project"] == hp and c["region"] == primary]
        full = [c for c in cls if any(n["domain"] not in (None, "platform") for n in c["namespaces"].values())]
        compact = [c for c in cls if c not in full]
        k8s = v["lbs"].get("k8s", [])
        own_cards = project_cards(hp, v, in_primary, include_lb=False, scope=primary)
        start = y
        body = []
        cy = y + 26
        for c in full:
            groups = defaultdict(list)
            for n, nv in c["namespaces"].items():
                if not nv["system"] and nv["deploy"] + nv["sts"] > 0:
                    groups[nv["domain"]].append((n, nv["deploy"] + nv["sts"]))
            rows = []
            for d in sorted(groups, key=lambda d: (d == "platform", order.get(d, 99))):
                names = [n for n, _ in sorted(groups[d], key=lambda x: -x[1])]
                cnt = sum(w for _, w in groups[d])
                label = names[0]
                for n in names[1:]:
                    if len(label) + len(n) + 3 > 44:
                        label += f" +{len(names) - names.index(n)}"
                        break
                    label += " · " + n
                lbs = sum(1 for s in k8s if s["service"].split("/")[0] in names and not s["service"].startswith("istio-system/"))
                if lbs:
                    label += f"  ({lbs} L4 LB{'s' if lbs != 1 else ''})"
                if d == "platform":
                    label += "  (platform)"
                rows.append((d, label, cnt, f"nsgroup:{c['project']}/{c['name']}/{d or ''}"))
            istio = [s for s in k8s if s["service"].startswith("istio-system/")]
            nginx = [s for s in k8s if "nginx" in s["service"] and s["service"].split("/")[0] in c["namespaces"]]
            ingress = None
            if "istio-system" in c["namespaces"] and istio:
                e_, i_ = sum(s["external"] for s in istio), sum(not s["external"] for s in istio)
                ingress = ("Istio ingress gateway", "external + internal L4 LBs" if e_ and i_ else ("external L4 LB" if e_ else "internal L4 LB"))
            elif nginx:
                e_ = sum(s["external"] for s in nginx)
                ni = len(nginx) - e_
                ingress = (f"NGINX ingress (×{e_} external)" if e_ else "NGINX ingress", f"+ {ni} internal LB{'s' if ni != 1 else ''}")
            ch = 40 + (52 if ingress else 0) + len(rows) * ROWH + 6
            body.append(("cluster", c, cy, ch, ingress, rows))
            cy += ch + 10
        for c in compact:
            body.append(("compact", c, cy))
            cy += 52
        for card in own_cards:
            body.append(("own", card, cy))
            cy += 52
        h = cy - start + (0 if not (compact or own_cards) else 0)
        note = "shared GKE host project" if len(full) > 1 or (full and v.get("domain") == "platform") else dname.get(v.get("domain"), "")
        if v.get("env") == "shared":
            note = "platform tooling"
        cv.box(LX - 8, start, LW + 16, h, hp, note, ref=f"project:{hp}")
        for b in body:
            if b[0] == "cluster":
                _, c, cy0, ch, ingress, rows = b
                total = sum(n["deploy"] + n["sts"] for n in c["namespaces"].values())
                sub = f"{c['location']} · {c['nodePools']} node pool{'s' if c['nodePools'] != 1 else ''} · {total} workloads"
                with cv.ref(cv.back, f"cluster:{c['project']}/{c['name']}", f"GKE cluster {c['name']}: {sub}"):
                    cv.rect(cv.back, LX, cy0, LW, ch, "gkebox", "gke-line", rx=5)
                    cv.rect(cv.back, LX + 8, cy0 + 8, 22, 22, "k-gke", rx=4)
                    cv.back.append(f'<text x="{LX + 19}" y="{cy0 + 22.5}" text-anchor="middle" style="fill:#fff;font-family:{UI};font-size:8px;font-weight:700">GKE</text>')
                    cv.text(cv.back, LX + 38, cy0 + 18, c["name"], 12.5, "k-gke", weight=500, mono=True)
                    cv.text(cv.back, LX + 38, cy0 + 31, sub, 11, "muted")
                ry = cy0 + 40
                if ingress:
                    cv.card(LX + 10, ry, LW - 20, "lb", *ingress, ref=f"ingress:{c['project']}/{c['name']}")
                    ingress_y.append((ry + 22, c))
                    ry += 52
                for d, label, cnt, rf in rows:
                    faded = d == "platform"
                    with cv.ref(cv.back, rf, f"Namespaces {label}: {cnt} workloads"):
                        cv.rect(cv.back, LX + 10, ry, LW - 20, ROWH - 4, "nsr", "card-line", rx=3, opacity=0.55 if faded else None)
                        cv.text(cv.back, LX + 18, ry + 14, label, 12, "muted" if faded else "ink", mono=True)
                        cv.text(cv.back, LX + LW - 18, ry + 14, str(cnt), 11.5, "muted", weight=500, anchor="end", mono=True)
                    if not faded:
                        targets = [("proj", p) for (_, kind, p, _) in right
                                   if kind == "proj" and P[p]["domain"] == d and p not in unlinked]
                        for xid, usage in net.get("externalUsage", {}).items():
                            if d in usage and ("ext", xid) in tbox:
                                targets.append(("ext", xid))
                        ns_rows.append((ry + (ROWH - 4) / 2, LX + LW - 10, targets, rf))
                    ry += ROWH
            elif b[0] == "compact":
                _, c, cy0 = b
                apps = sorted((n for n, nv in c["namespaces"].items() if not nv["system"] and nv["deploy"] + nv["sts"] > 0),
                              key=lambda n: -(c["namespaces"][n]["deploy"] + c["namespaces"][n]["sts"]))
                cv.card(LX + 4, cy0, LW - 8, "gke", c["name"], ", ".join(apps[:4]), ref=f"cluster:{c['project']}/{c['name']}")
            else:
                _, (k, t, s, rf), cy0 = b
                cv.card(LX + 4, cy0, LW - 8, k, t, s, ref=rf)
                if k == "sql":
                    sql_pos[t] = (LX + LW - 4, cy0 + 22, hp)
        y += h + 12
    left_end = y

    # inferred edges namespace -> project/external
    for ym, xr, targets, src in ns_rows:
        for t in targets:
            ty, th = tbox[t]
            tyc = ty + min(th / 2, 40)
            mx = (xr + RX) / 2
            dst = f"project:{t[1]}" if t[0] == "proj" else f"ext:{t[1]}"
            with cv.ref(cv.edges, f"rel:inf|{src}|{dst}", edge=True):
                cv.path(f"M{xr:.1f} {ym:.1f} C{mx + 20:.1f} {ym:.1f} {mx - 20:.1f} {tyc:.1f} {RX - 2} {tyc:.1f}", inferred=True)

    # ---------------------------------------------------------------- VPC band (primary)
    band = []
    for x in net.get("vpn", []):
        if x["region"] == primary:
            band.append(("vpn", f"HA VPN  {x['name']}", "IPsec to corporate network", "vpn", f"vpn:{x['name']}"))
    if any(P[p]["services"].get(k) for p in prod_projects for k in ("redis", "sql")):
        band.append(("vpc", "Private Service Access", "Private IPs for Redis + SQL", None, "psa"))
    for xid in dict.fromkeys(x["external"] for x in prod_psc if x["region"] == primary):
        xs = [x for x in prod_psc if x["external"] == xid and x["region"] == primary]
        band.append(("psc", f"PSC → {xs[0]['name']}", f"{sum(x['count'] for x in xs)} prod endpoints ({len(xs)} targets)", None, f"ext:{xid}"))
    conn_name, conn_n = next(iter(net.get("connectors", {}).items()), (None, 0))
    if conn_name:
        band.append(("conn", f"VPC connector  {conn_name}", f"{conn_n} prod functions egress here", "conn", f"connector:{conn_name}"))
    bw = RX + RW - LX + 16
    cv.box(LX - 8, VY, bw, 74, f'{vpc_host} · Shared VPC host', primary, "host", ref=f"project:{vpc_host}")
    vpn_xy = conn_xy = vpn_ref = None
    if band:
        gap = 10
        cw = (bw - 24 - gap * (len(band) - 1)) / len(band)
        for i, (k, t, s, tag, rf) in enumerate(band):
            x = LX + 4 + i * (cw + gap)
            cv.card(x, VY + 24, cw, k, t, s, ref=rf)
            if tag == "vpn":
                vpn_xy, vpn_ref = (x, VY + 24 + 22), rf
            if tag == "conn":
                conn_xy = (x + cw - 30, VY + 24 + 44)

    # connector edges down the right gutter
    gut = RX + RW + 64
    if conn_xy:
        users = [(key, sum(1 for f in P[key]["services"].get("fn", []) if f.get("vpcConnector") == conn_name))
                 for (_, kind, key, _) in right if kind == "proj"]
        users = [(k, n) for k, n in users if n]
        if users:
            last = max(tbox[("proj", k)][0] for k, _ in users) + 30
            with cv.ref(cv.edges, f"connector:{conn_name}", edge=True):
                cv.path(f"M{conn_xy[0]:.1f} {conn_xy[1]:.1f} V{conn_xy[1] + 8:.1f} H{gut} V{last}", arrow=False)
                cv.path(f"M{conn_xy[0]:.1f} {conn_xy[1] + 8:.1f} V{conn_xy[1] + 1:.1f}")
            for k, n in users:
                ty = tbox[("proj", k)][0] + 30
                with cv.ref(cv.edges, f"rel:conn|connector:{conn_name}|project:{k}", edge=True):
                    cv.path(f"M{gut} {ty} H{RX + RW + 2}")
                    cv.label((RX + RW + gut) / 2 + 1, ty - 6, f"{n} fn")  # above the stub, clear of the bus

    # actors: internet -> edge providers -> ingress gateways
    AX, AW = 24, 150
    edge_on = net.get("firewallRead") and any("ingressFrom" in c for _, c in ingress_y)
    if ingress_y and edge_on:
        iy = ingress_y[0][0]
        provs = [e for e in net.get("edge", []) if any(e["id"] in c.get("ingressFrom", {}).get("edges", {}) for _, c in ingress_y)]
        PX, PW, PH, PG = AX + AW + 34, 168, 44, 34
        top = iy - (len(provs) * PH + (len(provs) - 1) * PG) / 2
        pos = {e["id"]: top + i * (PH + PG) for i, e in enumerate(provs)}
        bus = {e["id"]: PX + PW + 14 + i * 14 for i, e in enumerate(provs)}
        with cv.ref(cv.front, "internet", "Internet: customers and partners"):
            cv.rect(cv.front, AX, iy - 22, AW, 44, "card", "edge", rx=22, sw=1.2)
            cv.text(cv.front, AX + AW / 2, iy - 4, "Internet", 12.5, weight=500, anchor="middle")
            cv.text(cv.front, AX + AW / 2, iy + 11, "customers · partners", 11, "muted", anchor="middle")
        for e in provs:
            py = pos[e["id"]]
            nr = sum(r["ranges"] for r in e.get("rules", []))
            cv.card(PX, py, PW, "edge", e["name"], e.get("sub") or "", badge=e.get("badge"), ref=f"edgep:{e['id']}")
            cv.label(PX + PW / 2, py + PH + 13, f"443 · {nr} firewall ranges" if nr else "443 · firewall")
            for src in e.get("from", []):
                if src == "internet":
                    with cv.ref(cv.edges, f"rel:internet|internet|edgep:{e['id']}", edge=True):
                        cv.path(f"M{AX + AW} {iy:.1f} C{AX + AW + 18} {iy:.1f} {PX - 18} {py + PH / 2:.1f} {PX - 2} {py + PH / 2:.1f}")
                elif src in pos:  # provider behind another provider, e.g. Apigee behind CDN
                    sy = pos[src]
                    a, b = (sy + PH, py) if sy < py else (sy, py + PH)
                    with cv.ref(cv.edges, f"rel:behind|edgep:{src}|edgep:{e['id']}", edge=True):
                        cv.path(f"M{PX + PW - 24:.1f} {a:.1f} V{b + (-2 if sy < py else 2):.1f}")
            # firewall facts: a bus from the provider down to every ingress gateway its rule reaches on 443
            tg = [y for y, c in ingress_y if e["id"] in c.get("ingressFrom", {}).get("edges", {})]
            if tg:
                with cv.ref(cv.edges, f"edgep:{e['id']}", edge=True):
                    cv.path(f"M{PX + PW} {py + PH / 2:.1f} H{bus[e['id']]} V{max(tg):.1f}", arrow=False)
        # one arrow per gateway, labelled with the providers that can reach it
        last_bus = max(bus.values()) if bus else PX + PW
        for y, c in ingress_y:
            via = [e for e in provs if e["id"] in c.get("ingressFrom", {}).get("edges", {})]
            if not via:
                continue
            with cv.ref(cv.edges, f"rel:fw|internet|ingress:{c['project']}/{c['name']}", edge=True):
                cv.path(f"M{bus[via[0]['id']]} {y:.1f} H{LX + 8}")
                cv.label((last_bus + LX) / 2 + 2, y - 7, " + ".join(e["name"] for e in via))
        # anything the firewall leaves open to the whole internet: drawn direct, in red
        for y, c in ingress_y:
            op = c.get("ingressFrom", {}).get("open") or []
            if op:
                with cv.ref(cv.edges, f"rel:open|internet|ingress:{c['project']}/{c['name']}", edge=True):
                    cv.path(f"M{AX + AW / 2} {iy + 22:.1f} V{y + 12:.1f} H{LX + 8}", color="k-redis")
                    cv.label((AX + LX) / 2, y + 6, f"open 0.0.0.0/0: {trunc(op[0], 22)}")
    elif ingress_y:
        iy = ingress_y[0][0]
        with cv.ref(cv.front, "internet", "Internet: customers and partners"):
            cv.rect(cv.front, AX, iy - 22, AW, 44, "card", "edge", rx=22, sw=1.2)
            cv.text(cv.front, AX + AW / 2, iy - 4, "Internet", 12.5, weight=500, anchor="middle")
            cv.text(cv.front, AX + AW / 2, iy + 11, "customers · partners", 11, "muted", anchor="middle")
        c0 = ingress_y[0][1]
        with cv.ref(cv.edges, f"rel:unverified|internet|ingress:{c0['project']}/{c0['name']}", edge=True):
            cv.path(f"M{AX + AW} {iy:.1f} H{LX + 8}", inferred=True)
            cv.label((AX + AW + LX) / 2 + 4, iy - 6, "HTTPS · path not verified")   # no firewall data this run
        if len(ingress_y) > 1:
            bx = AX + AW / 2
            cv.path(f"M{bx} {iy + 22:.1f} V{ingress_y[-1][0]:.1f}", arrow=False)
            for yy, cc in ingress_y[1:]:
                with cv.ref(cv.edges, f"rel:unverified|internet|ingress:{cc['project']}/{cc['name']}", edge=True):
                    cv.path(f"M{bx} {yy:.1f} H{LX + 8}")
    if vpn_xy:
        oy = vpn_xy[1] - 22
        with cv.ref(cv.front, "corp", "Corporate network: stores, data centers, offices"):
            cv.rect(cv.front, AX, oy, AW, 44, "card", "edge", rx=6, sw=1.2)
            cv.text(cv.front, AX + AW / 2, oy + 18, "Corporate network", 12.5, weight=500, anchor="middle")
            cv.text(cv.front, AX + AW / 2, oy + 33, "stores · DCs · offices", 11, "muted", anchor="middle")
        with cv.ref(cv.edges, f"rel:ipsec|corp|{vpn_ref}", edge=True):
            cv.path(f"M{AX + AW} {vpn_xy[1]:.1f} H{LX + 2}")
            cv.label((AX + AW + LX) / 2, vpn_xy[1] - 6, "IPsec")

    r1_end = max(left_end, right_end) + 14
    cv.rect(cv.back, LX - 22, R1, RX + RW - LX + 44 + RG, r1_end - R1, "region", "region-line", rx=8, dash="6 4", sw=1.2)
    cv.text(cv.back, LX - 10, R1 + 20, f"{primary} · {region_names.get(primary, '')}".rstrip(" ·"), 13, "region-line", weight=700)
    cv.text(cv.back, RX + RW + 12 + RG, R1 + 20, "all prod GKE runs here" if not any(c["region"] != primary for c in prod_clusters) else "", 11.5, "muted", anchor="end")
    # move region rect to the very back
    cv.back.insert(0, cv.back.pop(-3))

    # ---------------------------------------------------------------- secondary regions
    y = r1_end + 24
    repl_gut = RX + RW + 80
    for reg in secondary:
        cells = []
        for x in net.get("vpn", []):
            if x["region"] == reg:
                cells.append((vpc_host, "Shared VPC host", ("vpn", f"HA VPN  {x['name']}", "IPsec to corporate network", f"vpn:{x['name']}"), "host"))
        for x in net.get("psc", []):
            if x["region"] == reg and (x["env"] in ("prod", "shared") or x["target"] == x["external"]):
                cells.append((vpc_host, "Shared VPC host", ("psc", f"PSC → {x['name']}", x.get("description") or f"{x['count']} endpoints",
                                                            f"psc:{x['external']}/{x['target']}"), "host"))
        for p in sorted(prod_projects, key=lambda p: (order.get(P[p]["domain"], 99), p)):
            cards = project_cards(p, P[p], lambda i, reg=reg: item_region(i) == reg, include_lb=False, scope=reg)
            for card in cards[:1]:  # one card per cell keeps the secondary region compact
                note = "same project as " + primary if any(in_primary(i) for k in P[p]["services"] for i in P[p]["services"][k]) else dname.get(P[p]["domain"], "")
                cells.append((p, note, card, "proj"))
        if not cells:
            continue
        cellw = (RX + RW - (LX - 8) - 3 * 10) / 4
        cellh = 26 + 44 + 10
        rows = (len(cells) + 3) // 4
        rh = 34 + rows * (cellh + 10) + 4
        cv.rect(cv.back, LX - 22, y, RX + RW - LX + 44 + RG, rh, "region", "region-line", rx=8, dash="6 4", sw=1.2)
        cv.text(cv.back, LX - 10, y + 20, f"{reg} · {region_names.get(reg, '')}".rstrip(" ·"), 13, "region-line", weight=700)
        for i, (pn, note, (k, t, s, rf), style) in enumerate(cells):
            r, c = divmod(i, 4)
            x = LX - 8 + c * (cellw + 10)
            yy = y + 34 + r * (cellh + 10)
            cv.box(x, yy, cellw, cellh, pn, note if len(pn) < 24 else "", style, ref=f"project:{pn}")
            cv.card(x + 8, yy + 26, cellw - 16, k, t, s, ref=rf)
            if k == "sql":
                src = next((i2 for i2 in P[pn]["services"].get("sql", []) if i2["name"] == t), {})
                master = src.get("replicaOf")
                if master and master in sql_pos:
                    sx, sy, mp = sql_pos[master]
                    tx, ty = x + cellw - 8, yy + 26 + 22
                    with cv.ref(cv.edges, f"rel:replica|sql:{pn}/{t}|sql:{mp}/{master}", edge=True):
                        cv.path(f"M{sx:.1f} {sy:.1f} H{repl_gut} V{ty:.1f} H{tx + 2:.1f}")
                        cv.label(repl_gut - 64, y - 8, "cross-region replica")
                    repl_gut += 8
        y += rh + 14

    H = y + 6
    cv.back.insert(0, f'<rect x="{GX}" y="{TOP}" width="{W - GX - 4}" height="{H - TOP - 6}" rx="10" style="fill:{cv.c("canvas")};stroke:{cv.c("gcp-line")};stroke-width:1.2"/>'
                      f'<text x="{GX + 14}" y="{TOP + 22}" style="fill:{cv.c("ink")};font-family:{UI};font-size:14px;font-weight:500">'
                      f'Google Cloud · org {E(S["meta"]["org"]["name"])} · production · {E(S["meta"]["snapshotDate"])}</text>')
    # legend
    ly = H + 6
    leg = [f'<g transform="translate({GX},{ly})">']
    lg = Canvas(mode)
    lg.path("M0 8 H40")
    lg.text(lg.edges, 48, 12, "from resource config (firewall, LBs, connector, PSC, replica)", 11.5, "muted")
    lg.path("M400 8 H440", inferred=True)
    lg.text(lg.edges, 448, 12, "inferred from namespace and project names", 11.5, "muted")
    lg.rect(lg.edges, 760, 0, 16, 16, "nsr", "card-line", rx=3, opacity=0.55)
    lg.text(lg.edges, 784, 12, "platform / unmapped namespace", 11.5, "muted")
    lg.text(lg.edges, 980, 12, "row count = Deployments + StatefulSets", 11.5, "muted")
    leg += lg.edges + ["</g>"]
    H2 = ly + 28
    bg = f'<rect width="{W}" height="{H2}" style="fill:{cv.c("canvas")}"/>' if mode == "standalone" else ""
    aria = ("Production architecture: apps run as namespaces in shared GKE clusters, while each team's "
            "Cloud Functions, Redis and Cloud SQL live in its own prod project on the Shared VPC.")
    role = "group" if mode == "web" else "img"   # web: the boxes inside are buttons, so it isn't a single image
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H2}" width="{W}" height="{H2}" role="{role}" aria-label="{E(aria)}">'
            f'<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
            f'<path d="M0 0 L10 5 L0 10 z" style="fill:{cv.c("edge")}"/></marker></defs>'
            + bg + "".join(cv.back) + "".join(cv.mid) + "".join(cv.edges) + "".join(cv.front) + "".join(leg) + "</svg>")
