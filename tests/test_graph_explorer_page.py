"""Sprint 0: the in-Hermes Graph Explorer page must not error on the default path.

Hermes resolves ``@url`` through ``web_extract_tool``, which refuses loopback
with ``Blocked: URL targets a private or internal network address``
(``utils.url_safety``). That guard is a Hermes security boundary. This page
must not embed ``127.0.0.1`` unless an operator opts into the experimental
flag, and it must not relax the guard.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from hermes_memory.graph_explorer_page import (
    DEFAULT_EXPLORER_URL,
    EXPERIMENTAL_LABEL,
    page_decision,
)

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "desktop-plugins" / "graph-explorer" / "plugin.js"
PLUGIN_README = ROOT / "desktop-plugins" / "graph-explorer" / "README.md"
README = ROOT / "README.md"


def test_default_page_loads_without_embedding_loopback():
    decision = page_decision(experimental=False, override_url="http://127.0.0.1:9999/explorer")

    assert decision.loads is True
    assert decision.label == EXPERIMENTAL_LABEL == "experimental"
    assert decision.frame_src is None
    assert decision.relaxes_hermes_url_guard is False


def test_explicit_opt_in_stays_experimental_and_does_not_relax_the_url_guard():
    decision = page_decision(experimental=True)

    assert decision.loads is True
    assert decision.label == "experimental"
    assert decision.frame_src == DEFAULT_EXPLORER_URL
    assert "127.0.0.1" in decision.frame_src
    assert decision.relaxes_hermes_url_guard is False


def test_opt_in_honors_an_override_without_changing_guard_policy():
    decision = page_decision(
        experimental=True,
        override_url="http://127.0.0.1:17890/api/librarian/explorer",
    )

    assert decision.frame_src == "http://127.0.0.1:17890/api/librarian/explorer"
    assert decision.relaxes_hermes_url_guard is False


def test_shipped_plugin_is_experimental_and_off_by_default():
    text = PLUGIN.read_text(encoding="utf-8")

    assert re.search(r"const GRAPH_EXPLORER_EXPERIMENTAL = false\b", text)
    assert "hermes.graphExplorerExperimental" in text
    assert re.search(r"experimental", text, re.IGNORECASE)
    assert "src: EXPLORER_URL" not in text
    assert "src: DEFAULT_EXPLORER_URL" not in text
    assert "allow_private_urls" not in text
    assert "HERMES_ALLOW_PRIVATE_URLS" not in text


def test_plugin_route_renders_the_notice_and_no_iframe_by_default():
    """Execute plugin.js the way Desktop loads it: the route render, not a text scan.

    Hermes Desktop evaluates plugin.js as one module and rejects relative
    imports, so the page logic stays in that file. This runs that file with
    the SDK stubs and renders ``/graph-explorer``.
    """
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not on PATH (the static release gate uses os.defpath)")
    script = ROOT / "tests" / "render_graph_explorer_page.mjs"
    proc = subprocess.run(
        [node, str(script)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "route=/graph-explorer" in proc.stdout
    assert "default iframe=absent" in proc.stdout
    assert "default badge=experimental" in proc.stdout
    assert "opt-in iframe=http://127.0.0.1:7890/api/librarian/explorer" in proc.stdout
    assert "override iframe=http://127.0.0.1:17890/api/librarian/explorer" in proc.stdout


def test_docs_mark_the_in_hermes_page_experimental_and_default_off():
    readme = README.read_text(encoding="utf-8")
    plugin_readme = PLUGIN_README.read_text(encoding="utf-8")

    assert "The in-Hermes Graph page is experimental and off by default." in readme
    assert "experimental" in plugin_readme.lower()
    assert "off by default" in plugin_readme.lower()
    assert "hermes.graphExplorerExperimental" in plugin_readme
    assert "allow_private_urls" not in plugin_readme
    assert "HERMES_ALLOW_PRIVATE_URLS" not in plugin_readme
