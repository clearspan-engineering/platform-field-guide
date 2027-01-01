"""In-memory copy of the site's GCS objects for `footprint serve`.

Without it every request paid two GCS round trips (metadata + download, ~0.2 s) before the first byte, even for a
304. The site changes once a day, so the server keeps each object (raw and gzipped) in memory and re-checks it in
the background instead of on the request path:

- A hit is served from memory, also when it is due for a re-check ("stale"): the re-check runs in a background
  thread and the next request gets the new copy. Only a cold miss waits on GCS.
- A refresher thread re-checks recently used objects every `ttl` seconds (one metadata call each; the body is
  downloaded again only when the generation changed), so the daily run shows up within about `ttl`.
- Downloads use if_generation_match, so the ETag always matches the body.
- Missing objects are remembered for `ttl` too (no GCS call per 404).
- Memory is bounded: least recently used objects are dropped past `max_bytes`, objects over `max_object` are
  served but not kept.
"""
from __future__ import annotations

import gzip
import logging
import mimetypes
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field

log = logging.getLogger(__name__)
COMPRESSIBLE = (".html", ".json", ".svg", ".js", ".css", ".txt", ".md")


@dataclass
class Entry:
    data: bytes | None          # None: the object doesn't exist (cached 404)
    ctype: str = ""
    etag: str = ""
    generation: int | None = None
    gz: bytes | None = None     # gzipped body when compressible and worth it
    checked: float = 0.0        # monotonic time of the last check against GCS
    used: float = 0.0           # monotonic time of the last request
    refreshing: bool = field(default=False, repr=False)

    @property
    def size(self) -> int:
        return len(self.data or b"") + len(self.gz or b"")


def _make_entry(path: str, blob, data: bytes) -> Entry:
    ctype = blob.content_type or mimetypes.guess_type(path)[0] or "application/octet-stream"
    gz = gzip.compress(data, compresslevel=6) if path.endswith(COMPRESSIBLE) and len(data) > 1024 else None
    return Entry(data=data, ctype=ctype, etag=f'"{blob.etag}"', generation=blob.generation, gz=gz)


class BlobCache:
    def __init__(self, bucket, prefix: str = "", ttl: float = 60.0, max_bytes: int = 96 << 20,
                 max_object: int = 8 << 20, clock=time.monotonic):
        self.bucket, self.prefix, self.ttl = bucket, prefix.strip("/"), ttl
        self.max_bytes, self.max_object, self.clock = max_bytes, max_object, clock
        self._entries: OrderedDict[str, Entry] = OrderedDict()
        self._lock = threading.Lock()
        self._stop = threading.Event()

    # ------------------------------------------------------------------ public
    def get(self, path: str) -> Entry:
        """The object at `path` (Entry.data None when it doesn't exist). Waits on GCS only for a cold miss."""
        now = self.clock()
        with self._lock:
            e = self._entries.get(path)
            if e is not None:
                self._entries.move_to_end(path)
                e.used = now
                if now - e.checked >= self.ttl and not e.refreshing:
                    e.refreshing = True
                    threading.Thread(target=self._refresh, args=(path,), daemon=True).start()
                return e
        e = self._fetch(path, None)
        e.used = now
        self._store(path, e)
        return e

    def warm(self, paths) -> None:
        """Load these objects now (at startup), so the first visitors don't pay for a cold miss."""
        for p in paths:
            try:
                self.get(p)
            except Exception as ex:   # a warm-up failure must not stop the server from starting
                log.warning("cache warm-up of %s failed: %s", p, ex)

    def start_refresher(self) -> threading.Thread:
        t = threading.Thread(target=self._refresh_loop, name="blobcache-refresher", daemon=True)
        t.start()
        return t

    def stop(self) -> None:
        self._stop.set()

    def refresh_due(self) -> int:
        """Re-check objects used within the last 10 * ttl whose check is due. Returns how many were checked."""
        now = self.clock()
        with self._lock:
            due = [p for p, e in self._entries.items()
                   if now - e.checked >= self.ttl and now - e.used <= 10 * self.ttl and not e.refreshing]
            for p in due:
                self._entries[p].refreshing = True
        for p in due:
            self._refresh(p)
        return len(due)

    # ------------------------------------------------------------------ internals
    def _key(self, path: str) -> str:
        return f"{self.prefix}/{path}" if self.prefix else path

    def _fetch(self, path: str, old: Entry | None) -> Entry:
        """One metadata call; a download only when the object is new or its generation changed."""
        for _ in range(2):    # the object can change between the metadata call and the download: try once more
            blob = self.bucket.get_blob(self._key(path))
            now = self.clock()
            if blob is None:
                return Entry(data=None, checked=now)
            if old is not None and old.data is not None and old.generation == blob.generation:
                old.checked = now
                return old
            try:
                data = blob.download_as_bytes(if_generation_match=blob.generation)
            except Exception as ex:
                if type(ex).__name__ == "PreconditionFailed":
                    continue
                raise
            e = _make_entry(path, blob, data)
            e.checked = now
            return e
        raise RuntimeError(f"{path} kept changing while being read")

    def _refresh(self, path: str) -> None:
        with self._lock:
            old = self._entries.get(path)
        try:
            e = self._fetch(path, old)
        except Exception as ex:   # keep serving the old copy; try again next round
            log.warning("cache refresh of %s failed: %s", path, ex)
            with self._lock:
                if old is not None:
                    old.refreshing = False
                    old.checked = self.clock()
            return
        e.refreshing = False
        e.used = old.used if old is not None else self.clock()
        self._store(path, e)

    def _store(self, path: str, e: Entry) -> None:
        if e.size > self.max_object:
            return
        with self._lock:
            self._entries[path] = e
            self._entries.move_to_end(path)
            total = sum(x.size for x in self._entries.values())
            while total > self.max_bytes and len(self._entries) > 1:
                _, dropped = self._entries.popitem(last=False)
                total -= dropped.size

    def _refresh_loop(self) -> None:
        while not self._stop.wait(self.ttl):
            try:
                self.refresh_due()
            except Exception as ex:
                log.warning("cache refresher: %s", ex)
