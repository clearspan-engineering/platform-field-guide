"""servecache.BlobCache: `footprint serve` answers from memory and re-checks GCS off the request path."""
import gzip
import time

from footprint import cli
from footprint.servecache import BlobCache

from test_serve import FakeBlob, FakeBucket


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _cache(files, **kw):
    clock = Clock()
    bucket = FakeBucket(files)
    return BlobCache(bucket, "", ttl=60, clock=clock, **kw), bucket, clock


def test_hits_are_served_from_memory():
    big = b'{"x":"' + b"y" * 4000 + b'"}'
    files = {"data/latest.json": FakeBlob(big, "application/json")}
    c, bucket, _ = _cache(files)
    e = c.get("data/latest.json")
    assert e.data == big and gzip.decompress(e.gz) == big and e.etag == '"e1-4008"'
    for _ in range(5):
        c.get("data/latest.json")
    assert bucket.metadata_calls == 1 and files["data/latest.json"].downloads == 1


def test_due_objects_are_rechecked_and_downloaded_only_when_changed():
    files = {"index.html": FakeBlob(b"<html>v1</html>", "text/html")}
    c, bucket, clock = _cache(files)
    c.get("index.html")
    clock.t += 61
    assert c.refresh_due() == 1                          # unchanged: metadata only
    assert files["index.html"].downloads == 1 and bucket.metadata_calls == 2
    files["index.html"] = FakeBlob(b"<html>v2</html>", "text/html", generation=2)
    clock.t += 61
    c.refresh_due()
    assert c.get("index.html").data == b"<html>v2</html>"


def test_stale_hit_is_answered_at_once_and_refreshed_in_the_background():
    files = {"data/diff.json": FakeBlob(b"{}", "application/json")}
    c, _, clock = _cache(files)
    c.get("data/diff.json")
    files["data/diff.json"] = FakeBlob(b'{"v":2}', "application/json", generation=2)
    clock.t += 61
    assert c.get("data/diff.json").data == b"{}"         # old copy, no wait on GCS
    for _ in range(100):                                  # background refresh lands shortly after
        if c.get("data/diff.json").data == b'{"v":2}':
            break
        time.sleep(0.01)
    assert c.get("data/diff.json").data == b'{"v":2}'


def test_missing_objects_are_remembered():
    c, bucket, _ = _cache({})
    assert c.get("nope.json").data is None and c.get("nope.json").data is None
    assert bucket.metadata_calls == 1


def test_object_changing_mid_download_is_retried():
    class Flaky(FakeBlob):
        def download_as_bytes(self, if_generation_match=None):
            raise type("PreconditionFailed", (Exception,), {})("changed")

    files = {"a.json": Flaky(b"{}", "application/json")}
    c, bucket, _ = _cache(files)

    class Bucket2(FakeBucket):
        def get_blob(self, name):
            self.metadata_calls += 1
            return files[name] if self.metadata_calls == 1 else FakeBlob(b'{"ok":1}', "application/json", generation=2)

    c.bucket = Bucket2(files)
    assert c.get("a.json").data == b'{"ok":1}'


def test_failed_refresh_keeps_serving_the_old_copy():
    files = {"index.html": FakeBlob(b"<html>v1</html>", "text/html")}
    c, bucket, clock = _cache(files)
    c.get("index.html")

    def boom(name):
        raise ConnectionError("gcs down")

    bucket.get_blob = boom
    clock.t += 61
    c.refresh_due()
    assert c.get("index.html").data == b"<html>v1</html>"


def test_memory_is_bounded():
    files = {f"data/history/{i}.json": FakeBlob(b"x" * 600, "application/json") for i in range(5)}
    files["huge.json"] = FakeBlob(b"x" * 5000, "application/json")
    c, bucket, _ = _cache(files, max_bytes=2000, max_object=3000)
    for i in range(5):
        c.get(f"data/history/{i}.json")
    assert sum(e.size for e in c._entries.values()) <= 2000
    assert "data/history/0.json" not in c._entries and "data/history/4.json" in c._entries   # LRU dropped first
    assert c.get("huge.json").data == b"x" * 5000 and "huge.json" not in c._entries           # served, not kept


def test_cache_headers_by_path():
    assert cli._cache_policy("fonts/roboto-0a44e0bb.woff2") == "public, max-age=31536000, immutable"
    assert cli._cache_policy("fonts/fonts-064f00da.css").endswith("immutable")
    assert cli._cache_policy("logo.svg") == "public, max-age=86400"
    for p in ("index.html", "data/latest.json", "data/history/2026-11-06.json"):
        assert cli._cache_policy(p) == "no-cache"


def test_csp_no_longer_allows_google_fonts():
    assert "googleapis" not in cli.CSP and "gstatic" not in cli.CSP
    assert "font-src 'self';" in cli.CSP


def test_site_ships_its_own_fonts(tmp_path):
    import re
    from footprint.collect import save_dir
    from footprint.pipeline import run
    from footprint.store import LocalDest
    from test_pipeline import RULES, mini_raw
    save_dir(mini_raw(), tmp_path / "raw")
    run(RULES, LocalDest(tmp_path / "site"), from_dir=str(tmp_path / "raw"), png=False, snapshot_date="2026-11-06")
    site = tmp_path / "site"
    for page in ("index.html", "architecture.html"):
        html = (site / page).read_text()
        assert "fonts.googleapis.com" not in html and "fonts.gstatic.com" not in html
        css = re.findall(r'href="(fonts/[^"]+\.css)"', html)
        assert len(css) == 1 and (site / css[0]).exists()
        for woff in re.findall(r"url\(([^)]+\.woff2)\)", (site / css[0]).read_text()):
            assert (site / "fonts" / woff).stat().st_size > 1000
