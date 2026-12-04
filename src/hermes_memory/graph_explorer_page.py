"""Whether the in-Hermes Graph Explorer page may embed the local inspector.

Hermes Agent's ``@url`` accessor fetches through ``web_extract_tool``, which
refuses loopback and other private targets (``utils.url_safety`` reports
``Blocked: URL targets a private or internal network address``). This module
does not disable that guard and does not set ``allow_private_urls``.

The desktop page is experimental and off by default. It renders a notice and
does not embed ``127.0.0.1`` until an operator opts in. The full visualizer
is a later sprint; this decision only keeps a release from shipping a page
that errors inside Hermes.
"""

from __future__ import annotations

from dataclasses import dataclass

# Code default. The desktop plugin mirrors this constant. Opt in there with
# localStorage ``hermes.graphExplorerExperimental`` = ``1``.
GRAPH_EXPLORER_EXPERIMENTAL = False

DEFAULT_EXPLORER_URL = "http://127.0.0.1:7890/api/librarian/explorer"
EXPERIMENTAL_LABEL = "experimental"


@dataclass(frozen=True)
class ExplorerPage:
    """What the in-Hermes page is allowed to do."""

    loads: bool
    label: str
    frame_src: str | None
    relaxes_hermes_url_guard: bool = False


def page_decision(
    *,
    experimental: bool = GRAPH_EXPLORER_EXPERIMENTAL,
    override_url: str | None = None,
) -> ExplorerPage:
    """Return the page embed. Default is a loadable notice with no frame URL.

    ``relaxes_hermes_url_guard`` stays false on every path. Opting in only
    names the inspector URL for an explicit experimental embed; it does not
    change Hermes's SSRF policy.
    """
    if experimental is not True:
        return ExplorerPage(
            loads=True,
            label=EXPERIMENTAL_LABEL,
            frame_src=None,
            relaxes_hermes_url_guard=False,
        )
    raw = DEFAULT_EXPLORER_URL if override_url is None else override_url
    url = raw.strip() or None
    return ExplorerPage(
        loads=True,
        label=EXPERIMENTAL_LABEL,
        frame_src=url,
        relaxes_hermes_url_guard=False,
    )
