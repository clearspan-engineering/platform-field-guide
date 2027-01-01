"""footprint: collect the GCP footprint and publish the interactive site.

  footprint run    [--from-dir DIR] [--dest DIR|gs://bucket[/prefix]] [--save-raw DIR] [--no-details] [--no-png]
  footprint collect --out raw/ [--no-details]           save raw inventory only (becomes a fixture)
  footprint render  --snapshot S.json [--previous P.json] --dest DIR
  footprint serve   [--root DIR|gs://bucket] [--port 8080]
"""
from __future__ import annotations

import argparse
import functools
import gzip
import http.server
import json
import logging
import signal
import threading
import os
import sys
import urllib.parse

from . import collect
from .diff import diff
from .pipeline import DegradedSnapshot, collect_raw, run, write_site
from .rules import Rules
from .store import open_dest


def _rules(a) -> Rules:
    return Rules.load(a.config)


def cmd_run(a):
    try:
        res = run(_rules(a), open_dest(a.dest), from_dir=a.from_dir, details=not a.no_details,
                  save_raw=a.save_raw, png=not a.no_png, snapshot_date=a.date,
                  allow_drop=a.allow_drop)
    except DegradedSnapshot as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)
    s, d = res["snapshot"], res["diff"]
    print(f"snapshot {s['meta']['snapshotDate']}: {len(s['clusters'])} clusters, {len(s['projects'])} projects "
          f"({s['meta']['source']})")
    print(f"diff vs {d.get('from') or 'nothing'}: {d.get('summary') or d.get('note') or 'no changes'}")
    lv = s["meta"].get("labelValues", {})
    if lv:
        print("label values seen:", {k: len(v) for k, v in lv.items()}, "(map them to domains in config/overrides.yaml)")
    if s["meta"].get("warnings"):
        print(f"WARNING: {len(s['meta']['warnings'])} detail lookups failed (site shows a partial-data banner): "
              + ", ".join(s["meta"]["warnings"]))
    print(f"site written to {res['dest']}{'' if res['png'] else '  (no PNG: install the [png] extra and cairo)'}")


def cmd_collect(a):
    raw, source = collect_raw(_rules(a), None, details=not a.no_details)
    collect.save_dir(raw, a.out)
    print(f"raw inventory ({source}) saved to {a.out}")


def cmd_render(a):
    snap = json.load(open(a.snapshot))
    prev = json.load(open(a.previous)) if a.previous else None
    write_site(snap, diff(prev, snap), open_dest(a.dest), png=not a.no_png)
    print(f"rendered to {a.dest}")


# The page has inline <script>/<style> blocks, so CSP allows those; everything else, fonts included (self-hosted under
# fonts/), is same-origin only. oauth2-proxy (Google login) sits in front in the cluster; these headers are defence in depth.
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
       "font-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'; object-src 'none'")
COMPRESSIBLE = (".html", ".json", ".svg", ".js", ".css", ".txt", ".md")


def _security_headers(h: http.server.BaseHTTPRequestHandler) -> None:
    h.send_header("Content-Security-Policy", CSP)
    h.send_header("X-Content-Type-Options", "nosniff")
    h.send_header("Referrer-Policy", "no-referrer")
    h.send_header("X-Frame-Options", "DENY")


def _send_body(h: http.server.BaseHTTPRequestHandler, path: str, data: bytes, ctype: str, etag: str,
               cache: str = "no-cache", gzipped: bytes | None = None) -> None:
    """200 (gzip when accepted and worth it) or 304 when the client already has this ETag.
    gzipped: a ready-made gzip of data (the GCS cache keeps one), else it's compressed here when worth it."""
    if h.headers.get("If-None-Match") == etag:
        h.send_response(304)
        h.send_header("ETag", etag)
        _security_headers(h)
        h.end_headers()
        return
    accepts = "gzip" in (h.headers.get("Accept-Encoding") or "")
    gz = accepts and (gzipped is not None or (path.endswith(COMPRESSIBLE) and len(data) > 1024))
    if gz:
        data = gzipped if gzipped is not None else gzip.compress(data, compresslevel=6)
    h.send_response(200)
    h.send_header("Content-Type", ctype)
    h.send_header("Content-Length", str(len(data)))
    h.send_header("ETag", etag)
    h.send_header("Vary", "Accept-Encoding")
    h.send_header("Cache-Control", cache)
    if gz:
        h.send_header("Content-Encoding", "gzip")
    _security_headers(h)
    h.end_headers()
    if h.command != "HEAD":
        h.wfile.write(data)


def _cache_policy(path: str) -> str:
    # Fonts have content-hashed names (web/fonts/LICENSES.md), so browsers keep them for a year. Icons change rarely.
    # Everything else (pages, data) is revalidated via ETag on each load, which costs nothing with the GCS cache.
    # History files are not immutable: a same-day re-run or a backfill rewrites them.
    if path.startswith("fonts/"):
        return "public, max-age=31536000, immutable"
    if path in ("logo.svg", "favicon.svg"):
        return "public, max-age=86400"
    return "no-cache"


class _Base:
    """Shared by both handlers: idle-socket timeout (slow clients can't pin threads) and a /healthz probe."""
    timeout = 30                      # seconds; BaseRequestHandler applies it to the connection socket

    def log_message(self, fmt, *args):
        # One line per request, with who asked: behind oauth2-proxy X-Forwarded-Email is the signed-in user (the app
        # binds 127.0.0.1, so only the proxy can set it). Probes are skipped; they'd be most of the log.
        if getattr(self, "path", "").split("?")[0] == "/healthz":
            return
        h = getattr(self, "headers", None)
        user = (h.get("X-Forwarded-Email") if h else None) or "-"
        client = ((h.get("X-Forwarded-For") if h else None) or self.client_address[0]).split(",")[0].strip()
        sys.stderr.write(f"{client} {user} [{self.log_date_time_string()}] {fmt % args}\n")

    def _healthz(self) -> bool:
        if self.path.split("?")[0] != "/healthz":
            return False
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(b"ok")
        return True


class _GcsHandler(_Base, http.server.BaseHTTPRequestHandler):
    cache = None      # servecache.BlobCache: objects are served from memory and re-checked in the background

    def do_GET(self):
        if self._healthz():
            return
        path = urllib.parse.unquote(self.path.split("?")[0]).lstrip("/") or "index.html"
        if path.endswith("/") or ".." in path.split("/"):
            self.send_error(404)
            return
        e = self.cache.get(path)
        if e.data is None:
            self.send_error(404)
            return
        _send_body(self, path, e.data, e.ctype, e.etag, _cache_policy(path), gzipped=e.gz)

    do_HEAD = do_GET


class _NoCache(_Base, http.server.SimpleHTTPRequestHandler):
    """Local directory (or a GCS FUSE mount): ETag + gzip + security headers, no directory listings."""

    def do_GET(self):
        if self._healthz():
            return
        fs = self.translate_path(self.path)
        if os.path.isdir(fs):
            idx = os.path.join(fs, "index.html")
            if not os.path.exists(idx):
                self.send_error(404)
                return
            fs = idx
        if not os.path.isfile(fs):
            self.send_error(404)
            return
        st = os.stat(fs)
        etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
        rel = os.path.relpath(fs, self.directory).replace(os.sep, "/")
        with open(fs, "rb") as f:
            data = f.read()
        _send_body(self, rel, data, self.guess_type(fs), etag, _cache_policy(rel))

    do_HEAD = do_GET

    def list_directory(self, path):
        self.send_error(404)
        return None


def _warm(cache) -> None:
    """Preload what the first page view needs, in the background so the server answers probes right away."""
    import re
    cache.warm(["index.html", "data/latest.json", "data/diff.json", "data/trend.json", "data/diffs/index.json",
                "logo.svg", "favicon.svg", "architecture.html", "architecture.svg", "panel.js", "panel.css"])
    page = cache.get("index.html").data or b""
    for css in sorted(set(re.findall(rb'href="(fonts/[^"]+\.css)"', page))):
        cache.warm([css.decode()])
        body = cache.get(css.decode()).data or b""
        cache.warm(sorted({"fonts/" + u.decode() for u in re.findall(rb"url\(([^)]+\.woff2)\)", body)}))


def cmd_ownership(a):
    """Print the namespace ownership report (docs/ownership.md) for a snapshot JSON."""
    import json
    from .ownership import render
    with open(a.snapshot, encoding="utf-8") as f:
        sys.stdout.write(render(json.load(f)))


def cmd_serve(a):
    port = int(a.port or os.environ.get("PORT", 8080))
    if a.root.startswith("gs://"):
        from google.cloud import storage
        from .servecache import BlobCache
        bucket, _, prefix = a.root[5:].partition("/")
        cache = BlobCache(storage.Client().bucket(bucket), prefix, ttl=float(os.environ.get("FOOTPRINT_CACHE_TTL", 60)))
        _GcsHandler.cache = cache
        threading.Thread(target=_warm, args=(cache,), name="blobcache-warm", daemon=True).start()
        cache.start_refresher()
        handler = _GcsHandler
    else:
        handler = functools.partial(_NoCache, directory=a.root)
    # Cloud Run sets $PORT and needs 0.0.0.0; locally, stay on loopback so real org data isn't on the LAN/VPN
    host = a.host or ("0.0.0.0" if os.environ.get("PORT") else "127.0.0.1")
    srv = http.server.ThreadingHTTPServer((host, port), handler)
    srv.daemon_threads = True
    # Kubernetes sends SIGTERM on rollout / drain: stop accepting, let in-flight requests finish, exit 0.
    # shutdown() blocks until serve_forever returns, so call it from another thread.
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=srv.shutdown, daemon=True).start())
    print(f"serving {a.root} on http://{host}:{port} (health: /healthz)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


def main(argv=None):
    # Must be set before grpc is imported (the Google clients import it lazily): silences the
    # "Other threads are currently calling into gRPC, skipping fork() handlers" noise when
    # subprocesses (gcloud credential helpers, headless Chrome for the PNG) fork.
    os.environ.setdefault("GRPC_ENABLE_FORK_SUPPORT", "0")
    os.environ.setdefault("GRPC_VERBOSITY", "ERROR")
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(levelname)s %(name)s: %(message)s")
    # googleapiclient passes a per-request timeout that google_auth_httplib2 can't honour and warns about on every
    # call. The real timeout is the socket timeout set in collect._discovery (HTTP_TIMEOUT), so the warning is noise.
    logging.getLogger("google_auth_httplib2").setLevel(logging.ERROR)
    p = argparse.ArgumentParser(prog="footprint", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", help="overrides.yaml (default: $FOOTPRINT_CONFIG or ./config/overrides.yaml)")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="collect, diff and publish the site")
    r.add_argument("--from-dir", help="use saved raw inventory instead of calling GCP")
    r.add_argument("--dest", default=os.environ.get("FOOTPRINT_DEST", "out/site"), help="site directory or gs://bucket[/prefix]")
    r.add_argument("--save-raw", help="also save the raw inventory here")
    r.add_argument("--no-details", action="store_true", help="skip Functions/Redis/SQL describe calls")
    r.add_argument("--no-png", action="store_true")
    r.add_argument("--date", help="override snapshot date (YYYY-MM-DD), useful with fixtures")
    r.add_argument("--allow-drop", action="store_true", help="publish even if counts dropped sharply vs the previous snapshot")
    r.set_defaults(fn=cmd_run)

    c = sub.add_parser("collect", help="save raw inventory from GCP")
    c.add_argument("--out", required=True)
    c.add_argument("--no-details", action="store_true")
    c.set_defaults(fn=cmd_collect)

    d = sub.add_parser("render", help="render a site from a snapshot JSON")
    d.add_argument("--snapshot", required=True)
    d.add_argument("--previous")
    d.add_argument("--dest", default="out/site")
    d.add_argument("--no-png", action="store_true")
    d.set_defaults(fn=cmd_render)

    o = sub.add_parser("ownership", help="print the namespace ownership report (Markdown) for a snapshot JSON")
    o.add_argument("snapshot", help="path to a snapshot, e.g. out/site/data/latest.json")
    o.set_defaults(fn=cmd_ownership)

    s = sub.add_parser("serve", help="serve the site (local dir or gs:// bucket)")
    s.add_argument("--root", default=os.environ.get("FOOTPRINT_ROOT", "out/site"))
    s.add_argument("--port")
    s.add_argument("--host", help="bind address (default 127.0.0.1, or 0.0.0.0 when $PORT is set)")
    s.set_defaults(fn=cmd_serve)

    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
