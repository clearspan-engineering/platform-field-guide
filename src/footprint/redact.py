"""What the published site may name (audit S2, 2026-11-12).

Everyone who can sign in can read the snapshot, so it doesn't spell out things that work as a map for an attacker:

- Service-account emails: reduced to their kind ("default compute SA", "App Engine default SA") or a stable hash
  for a custom SA, so shared SAs and SA changes stay visible.
- People's addresses in namespace owner labels: first letter only (the finding says "owned by a person").

These hashes are not encryption: someone who already knows a name can confirm it. They keep names off the page.
Team Google group addresses are fine to show and are not touched. Secret Manager secret names were hashed here too
until 2026-11-13, when the site owners decided the names may show (`secret_ref` now returns the plain name; only
names, never values, are collected).
"""
from __future__ import annotations

import hashlib
import re

_DEFAULT_COMPUTE = re.compile(r"^\d+-compute@developer\.gserviceaccount\.com$")


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:8]


def secret_ref(project: str, name: str) -> str:
    """'<project>/<secret name>' for a Secret Manager secret (names may show since 2026-11-13; values never collected)."""
    return f"{project}/{name}"


def service_account(email: str) -> str:
    if not email or "@" not in email:     # already redacted (older snapshots carry emails, newer ones labels)
        return email
    if _DEFAULT_COMPUTE.match(email):
        return "default compute SA"
    if email.endswith("@appspot.gserviceaccount.com"):
        return "App Engine default SA"
    return f"custom SA #{_h(email)}"


def person(label: str) -> str:
    """A namespace owner label that names a person (e.g. 'jdoe-example.com'): first letter only."""
    return f"{label[:1]}…" if label else label
