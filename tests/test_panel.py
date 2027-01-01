"""Detail panel contract: the refs arch.py puts on the web SVG must be ones web/panel.js can resolve."""
import html
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from footprint import arch
from footprint.collect import load_dir
from footprint.model import normalize
from footprint.pipeline import run
from footprint.store import LocalDest

from test_pipeline import RULES, mini_raw

FIXTURE = Path("fixtures/2026-11-06")
PANEL_JS = Path(__file__).parent.parent / "src/footprint/web/panel.js"
GRAPH_KINDS = {"project", "cluster", "ns", "lb", "connector", "psc", "topic", "secret", "tool",
               "fn", "run", "sql", "redis", "spanner", "composer", "gae"}
REL_TYPES = {"inf", "conn", "fw", "open", "unverified", "internet", "behind", "ipsec", "replica"}


def _refs(svg: str) -> list[str]:
    return [html.unescape(r) for r in re.findall(r'data-ref="([^"]+)"', svg)]


def _panel_resolvers() -> set[str]:
    js = PANEL_JS.read_text()
    svck = set(re.search(r"const SVCK=\[([^\]]+)\]", js).group(1).replace("'", "").split(","))
    return set(re.findall(r"\bR\.(\w+)=", js)) | svck


def _check(s: dict):
    web, light = arch.build_svg(s, "web"), arch.build_svg(s, "standalone")
    ET.fromstring(web)                                     # groups are balanced
    assert "data-ref" not in light and 'class="hit"' not in light and 'tabindex' not in light
    refs = _refs(web)
    assert refs, "web SVG has no clickable refs"
    nodes = s["graph"]["nodes"]
    known = _panel_resolvers()

    def ok(ref):
        t = ref.split(":", 1)[0]
        assert t in known, f"panel.js has no resolver for {t!r} ({ref})"
        if t in GRAPH_KINDS:
            assert ref in nodes or ref.startswith("project:"), f"{ref} is not a graph node"
        if t == "project":
            assert ref[8:] in s["projects"], ref

    for ref in refs:
        if ref.startswith("rel:"):
            typ, a, b = ref[4:].split("|")
            assert typ in REL_TYPES, ref
            ok(a), ok(b)
        else:
            ok(ref)
    # focusable nodes carry an accessible name; links stay out of the tab order
    assert all('aria-label="' in g for g in re.findall(r'<g class="hot"[^>]*>', web))
    assert not re.search(r'<g class="rel"[^>]*tabindex', web)
    return refs


def test_web_svg_refs_resolve_in_panel_and_graph():
    s = normalize(mini_raw(), RULES, snapshot_date="2026-01-01")
    refs = _check(s)
    assert any(r.startswith("cluster:") for r in refs) and any(r.startswith("nsgroup:") for r in refs)


@pytest.mark.skipif(not FIXTURE.exists(), reason="real fixture not present (gitignored)")
def test_real_fixture_refs_resolve():
    refs = _check(normalize(load_dir(FIXTURE), RULES, snapshot_date="2026-11-06"))
    kinds = {r.split(":", 1)[0] for r in refs}
    assert {"rel", "edgep", "ingress", "connector", "ext", "vpn", "internet", "corp"} <= kinds
    rels = {r.split("|")[0] for r in refs if r.startswith("rel:")}
    assert {"rel:inf", "rel:conn", "rel:fw", "rel:replica"} <= rels


def test_site_ships_the_panel(tmp_path):
    from footprint.collect import save_dir
    save_dir(mini_raw(), tmp_path / "raw")
    run(RULES, LocalDest(tmp_path / "site"), from_dir=str(tmp_path / "raw"), png=False, snapshot_date="2026-01-01")
    site = tmp_path / "site"
    assert (site / "panel.js").stat().st_size and (site / "panel.css").stat().st_size
    for page in ("index.html", "architecture.html"):
        t = (site / page).read_text()
        assert '<script src="panel.js">' in t and 'href="panel.css"' in t, page
