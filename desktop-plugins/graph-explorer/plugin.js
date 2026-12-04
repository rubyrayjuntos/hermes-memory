/**
 * Hermes Desktop — Graph Explorer sidebar entry.
 *
 * Install: copy this folder to ~/.hermes/desktop-plugins/graph-explorer/
 * (folder name must match plugin id). Enable under Capabilities → Plugins.
 *
 * EXPERIMENTAL and off by default. Hermes resolves @url through web_extract,
 * which refuses 127.0.0.1 ("Blocked: URL targets a private or internal
 * network address", utils.url_safety). This plugin does not bypass that
 * guard. The default page is a notice.
 * Opt in with:
 *   localStorage.setItem('hermes.graphExplorerExperimental', '1')
 * then reload. The embed stays experimental. Policy twin:
 * src/hermes_memory/graph_explorer_page.py
 */
import { host, ROUTES_AREA, SIDEBAR_NAV_AREA } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'

const GRAPH_EXPLORER_EXPERIMENTAL = false

const DEFAULT_INSPECTOR_URL = 'http://127.0.0.1:7890/api/librarian/explorer'

function experimentalEnabled() {
  if (GRAPH_EXPLORER_EXPERIMENTAL === true) return true
  try {
    return (
      typeof localStorage !== 'undefined' &&
      localStorage.getItem('hermes.graphExplorerExperimental') === '1'
    )
  } catch (_err) {
    return false
  }
}

function explorerFrameSrc() {
  if (!experimentalEnabled()) return null
  try {
    const override =
      typeof localStorage !== 'undefined' && localStorage.getItem('hermes.graphExplorerUrl')
    if (override && String(override).trim()) return String(override).trim()
  } catch (_err) {
    /* keep the default inspector URL */
  }
  return DEFAULT_INSPECTOR_URL
}

function ExperimentalNotice() {
  return jsxs('div', {
    className: 'flex h-full w-full flex-col gap-3 px-4 py-4 text-sm',
    style: { background: 'var(--ui-bg, #12161C)', color: 'var(--ui-text, #EDEFF2)' },
    children: [
      jsxs('div', {
        className: 'flex items-center gap-2',
        children: [
          jsx('span', { className: 'font-medium', children: 'Graph Explorer' }),
          jsx('span', {
            className: 'rounded px-1.5 py-0.5 text-xs',
            style: { background: 'var(--ui-border, #2E3846)' },
            children: 'experimental',
          }),
        ],
      }),
      jsx('p', {
        style: { color: 'var(--ui-text-tertiary, #A7B0BC)', maxWidth: '42rem' },
        children:
          'This page is experimental and off by default. It does not embed the local inspector, and it does not change Hermes\u2019s URL guard. Open the inspector in a browser if you need it: ' +
          DEFAULT_INSPECTOR_URL +
          '. Do not attach that address with @url.',
      }),
      jsx('p', {
        className: 'text-xs',
        style: { color: 'var(--ui-text-tertiary, #A7B0BC)' },
        children:
          'To embed it here anyway, set localStorage hermes.graphExplorerExperimental to 1 and reload. That embed stays experimental.',
      }),
      jsx('button', {
        className: 'self-start text-xs underline',
        onClick: () => host.navigate('/'),
        children: 'Back to chat',
      }),
    ],
  })
}

function ExplorerPage() {
  const frameSrc = explorerFrameSrc()
  if (!frameSrc) return jsx(ExperimentalNotice, {})
  return jsxs('div', {
    className: 'flex h-full w-full flex-col',
    style: { background: 'var(--ui-bg, #12161C)' },
    children: [
      jsxs('div', {
        className: 'flex items-center gap-2 border-b px-3 py-2 text-xs',
        style: {
          borderColor: 'var(--ui-border, #2E3846)',
          color: 'var(--ui-text-tertiary, #A7B0BC)',
        },
        children: [
          jsx('span', {
            className: 'font-medium',
            style: { color: 'var(--ui-text, #EDEFF2)' },
            children: 'Graph Explorer',
          }),
          jsx('span', { children: 'experimental' }),
          jsx('span', { children: '·' }),
          jsx('span', { className: 'truncate', children: frameSrc }),
          jsx('button', {
            className: 'ml-auto underline',
            onClick: () => host.navigate('/'),
            children: 'Back to chat',
          }),
        ],
      }),
      jsx('iframe', {
        title: 'Hermes Graph Explorer',
        src: frameSrc,
        className: 'h-full w-full flex-1 border-0',
        style: { minHeight: 0 },
      }),
    ],
  })
}

export default {
  id: 'graph-explorer',
  name: 'Graph Explorer',
  register(ctx) {
    ctx.registerMany([
      {
        id: 'page',
        area: ROUTES_AREA,
        data: { path: '/graph-explorer' },
        render: () => jsx(ExplorerPage, {}),
      },
      {
        id: 'nav',
        area: SIDEBAR_NAV_AREA,
        data: {
          path: '/graph-explorer',
          label: 'Graph',
          codicon: 'type-hierarchy-sub',
        },
      },
    ])
  },
}
