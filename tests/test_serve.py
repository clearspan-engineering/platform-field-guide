"""`footprint serve`: the GKE site path (gs:// bucket) and the local-directory path."""
import functools
import gzip
import http.client
import http.server
import threading

import pytest

from footprint import cli


class FakeBlob:
    def __init__(self, data: bytes, ctype: str, generation: int = 1):
        self.data, self.content_type, self.generation = data, ctype, generation
        self.etag = f"e{generation}-{len(data)}"
        self.downloads = 0

    def download_as_bytes(self, if_generation_match=None):
        assert if_generation_match == self.generation
        self.downloads += 1
        return self.data


class FakeBucket:
    def __init__(self, files):
        self.files = files
        self.metadata_calls = 0

    def get_blob(self, name):
        self.metadata_calls += 1
        return self.files.get(name)


@pytest.fixture
def gcs_server():
    big = b'{"k":"' + b"x" * 5000 + b'"}'
    files = {"index.html": FakeBlob(b"<html>hi</html>", "text/html"),
             "data/latest.json": FakeBlob(big, "application/json"),
             "data/history/2026-11-06.json": FakeBlob(b"{}", "application/json")}
    from footprint.servecache import BlobCache
    cli._GcsHandler.cache = BlobCache(FakeBucket(files), "", ttl=3600)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), cli._GcsHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], files
    srv.shutdown()


def get(port, path, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request("GET", path, headers=headers or {})
    r = c.getresponse()
    return r, r.read()


def test_gcs_serving(gcs_server):
    port, files = gcs_server
    r, body = get(port, "/healthz")
    assert r.status == 200 and body == b"ok"
    r, body = get(port, "/")
    assert r.status == 200 and body == b"<html>hi</html>"
    assert "frame-ancestors 'none'" in r.getheader("Content-Security-Policy")
    r, body = get(port, "/data/latest.json", {"Accept-Encoding": "gzip"})
    assert r.getheader("Content-Encoding") == "gzip" and gzip.decompress(body).startswith(b'{"k"')
    etag = r.getheader("ETag")
    n = files["data/latest.json"].downloads
    r, _ = get(port, "/data/latest.json", {"If-None-Match": etag})
    assert r.status == 304 and files["data/latest.json"].downloads == n      # no download for a revalidation
    r, _ = get(port, "/data/history/2026-11-06.json")
    assert r.getheader("Cache-Control") == "no-cache"   # a same-day re-run or backfill rewrites history files
    for bad in ("/missing.json", "/data/", "/../secret"):
        assert get(port, bad)[0].status == 404


def test_local_dir_serving(tmp_path):
    (tmp_path / "index.html").write_text("<html>local</html>")
    (tmp_path / "data").mkdir()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(cli._NoCache, directory=str(tmp_path)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        assert get(port, "/healthz")[1] == b"ok"
        assert get(port, "/")[1] == b"<html>local</html>"
        assert get(port, "/data/")[0].status == 404              # no directory listings
    finally:
        srv.shutdown()


def test_access_log_names_user_and_skips_probes(tmp_path, capsys):
    import functools
    import http.server
    import threading
    import urllib.request
    from footprint.cli import _NoCache
    (tmp_path / "index.html").write_text("<html>hi</html>")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_NoCache, directory=str(tmp_path)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz").read()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/index.html",
                                     headers={"X-Forwarded-Email": "someone@example.com", "X-Forwarded-For": "10.1.2.3, 10.0.0.1"})
        urllib.request.urlopen(req).read()
    finally:
        srv.shutdown()
        srv.server_close()
    err = capsys.readouterr().err
    assert "/healthz" not in err
    assert "10.1.2.3 someone@example.com" in err and "GET /index.html" in err
