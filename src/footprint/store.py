"""Where the site lives: a local directory or a gs:// bucket (served by Cloud Run via a GCS volume)."""
from __future__ import annotations

import mimetypes
import os
from pathlib import Path

NO_CACHE = "no-cache, max-age=0"


class Dest:
    def read_text(self, path: str) -> str | None: ...
    def write(self, path: str, data: bytes | str, content_type: str | None = None) -> None: ...
    def describe(self) -> str: ...


class LocalDest(Dest):
    def __init__(self, root: str | Path):
        self.root = Path(root)

    def read_text(self, path):
        f = self.root / path
        return f.read_text() if f.exists() else None

    def write(self, path, data, content_type=None):
        # temp file + rename: a crash mid-write never leaves a truncated latest.json (which would break every later run)
        f = self.root / path
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f".{f.name}.tmp-{os.getpid()}")
        tmp.write_bytes(data.encode() if isinstance(data, str) else data)
        os.replace(tmp, f)

    def describe(self):
        return str(self.root.resolve())


class GcsDest(Dest):
    def __init__(self, url: str):
        from google.cloud import storage

        bucket, _, prefix = url[len("gs://"):].partition("/")
        self.bucket = storage.Client().bucket(bucket)
        self.prefix = prefix.strip("/")
        self.url = url

    def _key(self, path):
        return f"{self.prefix}/{path}" if self.prefix else path

    def read_text(self, path):
        b = self.bucket.blob(self._key(path))
        return b.download_as_text() if b.exists() else None

    def write(self, path, data, content_type=None):
        b = self.bucket.blob(self._key(path))
        b.cache_control = NO_CACHE
        b.upload_from_string(data, content_type=content_type or mimetypes.guess_type(path)[0] or "application/octet-stream")

    def describe(self):
        return self.url


def open_dest(target: str) -> Dest:
    return GcsDest(target) if target.startswith("gs://") else LocalDest(target)
