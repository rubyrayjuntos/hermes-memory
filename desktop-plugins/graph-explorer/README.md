# Graph Explorer (Hermes Desktop plugin)

Pins **Graph** in the Desktop sidebar. The in-Hermes page is **experimental**
and **off by default**.

Hermes resolves `@url` through its web extract path, which refuses loopback
(`Blocked: URL targets a private or internal network address`). This plugin
does not bypass that guard. With the flag off, the page loads a notice and
does not embed `http://127.0.0.1:7890/api/librarian/explorer`.

The live inspector itself is unchanged. Open that URL in a browser when you
want it. Do not attach it with `@url` inside Hermes.

## Install

```bash
mkdir -p ~/.hermes/desktop-plugins
cp -R desktop-plugins/graph-explorer ~/.hermes/desktop-plugins/
```

Enable **Graph Explorer** under **Capabilities → Plugins**. The Graph nav
entry opens the experimental notice.

## Opt in to the embed

The code default is `GRAPH_EXPLORER_EXPERIMENTAL = false`. To embed the
inspector inside Hermes anyway:

```js
localStorage.setItem('hermes.graphExplorerExperimental', '1')
```

Reload the page. The embed stays experimental and can still fail inside
Hermes. Override its URL with
`localStorage.setItem('hermes.graphExplorerUrl', '…')` only after that opt-in.
Turn the embed back off with
`localStorage.removeItem('hermes.graphExplorerExperimental')`.

Policy twin: `src/hermes_memory/graph_explorer_page.py`.

## Requirements for the opt-in embed

- Viz API running (`python -m hermes_memory.graph_api serve`)
- Built explorer assets in `docs/graph/explorer/` (`npm run build` in `ui/graph-explorer`)
