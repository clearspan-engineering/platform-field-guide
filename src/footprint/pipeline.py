"""collect → normalize → diff → render site → (optional) PNG."""
from __future__ import annotations

import json
import logging
from datetime import date as _date, datetime, timedelta, timezone
from importlib import resources

from . import arch, collect, findings, ownership
from .diff import diff
from .model import normalize
from .rules import Rules
from .store import Dest

log = logging.getLogger(__name__)
MAX_DROP = 0.10   # a run that loses more than this share of clusters/projects/namespaces is treated as a bad collection
# Rolling windows on the Changes tab: (id, days back, label). Each is a net diff from the newest history snapshot at
# least that many days old (or the oldest one we have, while history is shorter than the window).
WINDOWS = (("7d", 7, "Last 7 days"), ("30d", 30, "Last 30 days"))
KEEP_DAYS = 400   # matches the bucket lifecycle rule on data/history/ and data/diffs/; older index entries are dropped


class DegradedSnapshot(RuntimeError):
    """The new snapshot looks like a failed collection (big drop vs the previous one); latest.json is left alone."""


def _counts(s: dict) -> dict:
    return s["meta"].get("counts") or {
        "projects": len(s.get("projects", {})), "clusters": len(s.get("clusters", [])),
        "namespaces": sum(1 for c in s.get("clusters", []) for v in c["namespaces"].values() if not v.get("system"))}


def check_drop(prev: dict | None, snap: dict) -> list[str]:
    """Problems that suggest a partial collection (e.g. a CAI permission gap returning fewer rows without an error)."""
    if not prev:
        return []
    a, b = _counts(prev), _counts(snap)
    return [f"{k}: {a[k]} -> {b.get(k, 0)}" for k in a if a[k] and (a[k] - b.get(k, 0)) / a[k] > MAX_DROP]


WEB_FILES = ("index.html", "architecture.html", "panel.js", "panel.css", "logo.svg", "favicon.svg")
WEB_TYPES = {".html": "text/html; charset=utf-8", ".svg": "image/svg+xml", ".css": "text/css; charset=utf-8",
             ".js": "text/javascript; charset=utf-8",
             ".woff2": "font/woff2"}


def web_assets() -> dict[str, bytes]:
    """Pages, icons and the self-hosted fonts (fonts/*.css, fonts/*.woff2), as {site path: bytes}."""
    web = resources.files("footprint.web")
    out = {name: web.joinpath(name).read_bytes() for name in WEB_FILES}
    for f in sorted(web.joinpath("fonts").iterdir(), key=lambda f: f.name):
        if f.name.endswith((".css", ".woff2")):
            out[f"fonts/{f.name}"] = f.read_bytes()
    return out


def detail_targets(raw: dict, rules: Rules) -> dict[str, list[str]]:
    """Describe calls: functions and Redis for prod and shared (platform) projects; Cloud SQL for every project.

    Shared matters: acme-gcp-platform holds grafana-production, which the prod diagram shows.
    """
    snap = normalize(raw, rules, source="pre-details")
    wanted = {"functions": [], "redis": [], "sql": [],
              # who may reach GKE nodes from outside: host firewall rules + every cluster's node tags
              "firewalls": [rules.vpc_host] if rules.vpc_host else [],
              "clusters": sorted({c["project"] for c in snap["clusters"]})}
    for pid, p in snap["projects"].items():
        # Cloud SQL in every env: version end-of-life costs money in preprod too (one cheap list call per project)
        if p["services"].get("sql"):
            wanted["sql"].append(pid)
        if p["env"] not in ("prod", "shared"):
            continue
        for kind, key in (("functions", "fn"), ("redis", "redis")):
            if p["services"].get(key):
                wanted[kind].append(pid)
    return wanted


def collect_raw(rules: Rules, from_dir: str | None = None, details: bool = True) -> tuple[dict, str]:
    if from_dir:
        return collect.load_dir(from_dir), f"dir:{from_dir}"
    raw = collect.collect_live_inventory(rules.org_id)
    if details:
        raw["details"] = collect.collect_live_details(detail_targets(raw, rules))
    return raw, "live"


def render_png(svg_light: str) -> bytes | None:
    """cairosvg if available (container), else headless Chrome (local Mac), else skip."""
    try:
        import cairosvg  # optional extra: pip install '.[png]' (needs the cairo system library)
        return cairosvg.svg2png(bytestring=svg_light.encode(), output_width=3000)
    except Exception as e:  # ImportError, or OSError when libcairo is missing
        reason = str(e).splitlines()[0]
    data = _chrome_png(svg_light)
    if data is None:
        log.warning("PNG skipped: cairosvg unavailable (%s) and no Chrome found (set FOOTPRINT_CHROME)", reason)
    return data


CHROME_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome",
)


def _chrome_png(svg: str) -> bytes | None:
    import os
    import re
    import subprocess
    import tempfile
    from pathlib import Path

    chrome = os.environ.get("FOOTPRINT_CHROME") or next((c for c in CHROME_CANDIDATES if Path(c).exists()), None)
    if not chrome:
        return None
    m = re.search(r'viewBox="0 0 (\d+) (\d+)"', svg)
    w, h = (int(m.group(1)), int(m.group(2))) if m else (1500, 1700)
    with tempfile.TemporaryDirectory() as d:
        page, png = Path(d) / "a.html", Path(d) / "a.png"
        page.write_text('<!doctype html><meta charset="utf-8"><link rel="stylesheet" '
                        'href="https://fonts.googleapis.com/css2?family=Roboto:wght@400;500;700&family=Roboto+Mono:wght@400;500&display=swap">'
                        f'<style>html,body{{margin:0;background:#fff}}svg{{display:block}}</style>{svg}')
        cmd = [chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=2",
               f"--window-size={w},{h}", "--virtual-time-budget=5000", f"--screenshot={png}", page.as_uri()]
        try:
            subprocess.run(cmd, capture_output=True, timeout=90, check=False)
        except Exception as e:
            log.warning("Chrome PNG failed: %s", e)
            return None
        return png.read_bytes() if png.exists() else None


def write_site(snapshot: dict, change: dict, dest: Dest, png: bool = True, latest: bool = True,
               windows: dict[str, dict] | None = None) -> dict:
    """latest=False (a backfill older than the current latest) writes only the history file.
    windows: {window id: diff} from window_diffs(), published next to the daily diff.

    Everything is rendered in memory first, so a rendering failure (SVG, PNG) writes nothing the site reads. Then
    data/latest.json is written LAST: it's the commit point. A run that dies partway leaves the site on the previous
    snapshot (plus, at worst, extra history/diff files that the next run overwrites), never new data with a stale
    diagram. Readers that catch the few seconds of writing can see a diff newer than latest.json; the page ignores a
    diff whose "to" doesn't match the snapshot."""
    date = snapshot["meta"]["snapshotDate"]
    body = json.dumps(snapshot, separators=(",", ":"))
    if not latest:
        dest.write(f"data/history/{date}.json", body, "application/json")
        update_history_index(dest, date)
        update_trend(dest, snapshot)
        return {"png": None}

    pages = web_assets()
    own_md = ownership.render(snapshot)
    web_svg = arch.build_svg(snapshot, "web")
    light = arch.build_svg(snapshot, "standalone")
    png_bytes = render_png(light) if png else None

    dest.write(f"data/history/{date}.json", body, "application/json")
    update_history_index(dest, date)
    dest.write("data/diff.json", json.dumps(change, indent=1), "application/json")
    write_diffs(dest, change, windows or {})
    update_trend(dest, snapshot)
    dest.write("architecture.svg", web_svg, "image/svg+xml")
    dest.write("architecture-light.svg", light, "image/svg+xml")
    if png_bytes:
        dest.write("architecture.png", png_bytes, "image/png")
    dest.write("data/ownership.md", own_md, "text/markdown; charset=utf-8")   # Teams > Ownership "Download Markdown"
    for name, data in pages.items():
        dest.write(name, data, WEB_TYPES[name[name.rindex("."):]])
    dest.write("data/latest.json", body, "application/json")       # commit point: keep last
    return {"png": png_bytes}


def run(rules: Rules, dest: Dest, from_dir: str | None = None, details: bool = True,
        save_raw: str | None = None, png: bool = True,
        snapshot_date: str | None = None, allow_drop: bool = False) -> dict:
    raw, source = collect_raw(rules, from_dir, details)
    if save_raw:
        collect.save_dir(raw, save_raw)
        log.info("raw inventory saved to %s", save_raw)
    snap = normalize(raw, rules, source=source, generated_at=datetime.now(timezone.utc), snapshot_date=snapshot_date)
    today = snap["meta"]["snapshotDate"]
    prev_txt = dest.read_text("data/latest.json")
    latest = json.loads(prev_txt) if prev_txt else None
    backfill = bool(latest) and today < latest["meta"]["snapshotDate"]
    if latest and latest["meta"]["snapshotDate"] < today:
        prev = latest                                   # the normal daily case
    elif latest:
        # Same-day re-run or backfill: compare with the newest snapshot *older* than this one. With none (a re-run on
        # the very first day), this run is the baseline, not a diff against itself. For a backfill this also keeps
        # the drop gate from comparing against a newer, possibly bigger org.
        prev = _previous_history(dest, today)
    else:
        prev = None
    n = findings.carry_over(prev, snap)
    if n:
        log.warning("%d findings could not be re-checked (failed lookups); carried over from %s",
                    n, prev["meta"]["snapshotDate"])
    findings.first_seen(prev, snap)
    drops = check_drop(prev, snap)
    if drops and not allow_drop:
        dest.write(f"data/rejected/{snap['meta']['snapshotDate']}.json", json.dumps(snap, separators=(",", ":")), "application/json")
        raise DegradedSnapshot(f"snapshot rejected, counts dropped more than {MAX_DROP:.0%} ({'; '.join(drops)}). "
                               "latest.json left unchanged; the rejected snapshot is in data/rejected/. "
                               "Re-run with --allow-drop if the drop is real.")
    if backfill:
        log.info("backfill for %s: writing history only, latest.json unchanged", snap["meta"]["snapshotDate"])
    change = diff(prev, snap)
    windows = {} if backfill else window_diffs(dest, snap, prev)
    out = write_site(snap, change, dest, png=png, latest=not backfill, windows=windows)
    return {"snapshot": snap, "diff": change, "dest": dest.describe(), "png": bool(out.get("png"))}


def _previous_history(dest: Dest, today: str) -> dict | None:
    idx = dest.read_text("data/history/index.json")
    dates = sorted(json.loads(idx)) if idx else []
    older = [d for d in dates if d < today]
    if not older:
        return None
    txt = dest.read_text(f"data/history/{older[-1]}.json")
    return json.loads(txt) if txt else None


def update_history_index(dest: Dest, date: str) -> None:
    """Adds date; drops dates older than KEEP_DAYS before the newest, whose files the bucket lifecycle deletes."""
    idx = dest.read_text("data/history/index.json")
    dates = set(json.loads(idx)) if idx else set()
    dates.add(date)
    cutoff = (_date.fromisoformat(max(dates)) - timedelta(days=KEEP_DAYS)).isoformat()
    dest.write("data/history/index.json", json.dumps(sorted(d for d in dates if d >= cutoff)), "application/json")


def window_diffs(dest: Dest, snap: dict, prev: dict | None) -> dict[str, dict]:
    """Net diffs for WINDOWS, from history. A window is skipped when its baseline is the same snapshot the daily diff
    already uses, or one an earlier window used (early on, 7d and 30d would otherwise be the same diff twice)."""
    today = snap["meta"]["snapshotDate"]
    idx = dest.read_text("data/history/index.json")
    older = sorted(d for d in (json.loads(idx) if idx else []) if d < today)
    used = {prev["meta"]["snapshotDate"]} if prev else set()
    out: dict[str, dict] = {}
    for wid, days, _ in WINDOWS:
        target = (_date.fromisoformat(today) - timedelta(days=days)).isoformat()
        base = ([d for d in older if d <= target] or older[:1] or [None])[-1]
        if base is None or base in used:
            continue
        txt = dest.read_text(f"data/history/{base}.json")
        if not txt:
            continue
        used.add(base)
        out[wid] = diff(json.loads(txt), snap)
    return out


def _entry(id_: str, file: str, change: dict, label: str | None = None) -> dict:
    e = {"id": id_, "file": file, "from": change["from"], "to": change["to"], "summary": change.get("summary", {})}
    if label:
        e["label"] = label
    return e


def write_diffs(dest: Dest, change: dict, windows: dict[str, dict]) -> None:
    """data/diffs/<date>.json for every run that had a baseline (a same-day re-run replaces it), window-<id>.json for
    the rolling windows, and data/diffs/index.json listing both for the Changes tab's picker."""
    today = change["to"]
    txt = dest.read_text("data/diffs/index.json")
    daily = {e["id"]: e for e in (json.loads(txt).get("daily", []) if txt else [])}
    if change.get("from"):
        f = f"data/diffs/{today}.json"
        dest.write(f, json.dumps(change, indent=1), "application/json")
        daily[today] = _entry(today, f, change)
    cutoff = (_date.fromisoformat(today) - timedelta(days=KEEP_DAYS)).isoformat()
    wins = []
    for wid, _, label in WINDOWS:
        if wid in windows:
            f = f"data/diffs/window-{wid}.json"
            dest.write(f, json.dumps(windows[wid], indent=1), "application/json")
            wins.append(_entry(wid, f, windows[wid], label))
    index = {"to": today, "windows": wins,
             "daily": [daily[k] for k in sorted(daily, reverse=True) if cutoff <= k <= today]}
    dest.write("data/diffs/index.json", json.dumps(index, indent=1), "application/json")


def trend_row(snap: dict) -> dict:
    """One day of the Overview's trend charts: open findings by severity, size of the estate, posture ratios."""
    F = snap.get("findings") or []
    openf = [f for f in F if not f.get("accepted")]
    app_ns = [v for c in snap["clusters"] for v in c["namespaces"].values() if not v.get("system")]
    return {
        "date": snap["meta"]["snapshotDate"],
        "open": {sev: sum(1 for f in openf if f["sev"] == sev) for sev in ("high", "medium", "low")},
        "openProd": sum(1 for f in openf if f.get("env") == "prod"),
        "openOld": sum(1 for f in openf if f.get("ageDays", 0) >= findings.OLD_DAYS),
        "accepted": len(F) - len(openf),
        "counts": {"projects": len(snap["projects"]), "clusters": len(snap["clusters"]), "namespaces": len(app_ns),
                   "workloads": sum(v["deploy"] + v["sts"] for v in app_ns)},
        "posture": {x["id"]: [x["ok"], x["total"]] for x in snap.get("posture") or []},
    }


def update_trend(dest: Dest, snap: dict) -> None:
    """data/trend.json: one small row per day, upserted (a same-day re-run or backfill replaces its day) and kept
    for KEEP_DAYS, so the Overview can chart months without fetching every history file."""
    txt = dest.read_text("data/trend.json")
    days = {r["date"]: r for r in (json.loads(txt).get("days", []) if txt else [])}
    row = trend_row(snap)
    days[row["date"]] = row
    cutoff = (_date.fromisoformat(max(days)) - timedelta(days=KEEP_DAYS)).isoformat()
    dest.write("data/trend.json", json.dumps({"days": [days[d] for d in sorted(days) if d >= cutoff]},
                                             separators=(",", ":")), "application/json")
