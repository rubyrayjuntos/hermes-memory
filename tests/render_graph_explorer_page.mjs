/**
 * Execute desktop-plugins/graph-explorer/plugin.js.
 *
 * Hermes Desktop loads that file as one module and allows only
 * @hermes/plugin-sdk and react* imports, so this strips those imports,
 * stubs jsx/jsxs/host/localStorage, and calls the registered /graph-explorer
 * render. It does not start Hermes and does not fetch 127.0.0.1.
 */
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = join(dirname(fileURLToPath(import.meta.url)), '..')
const pluginPath = join(root, 'desktop-plugins/graph-explorer/plugin.js')
const source = readFileSync(pluginPath, 'utf8')
  .replace(/^import .*$/gm, '')
  .replace('export default', 'const __plugin =')

function load(storage) {
  const localStorage = {
    getItem(key) {
      return Object.prototype.hasOwnProperty.call(storage, key) ? storage[key] : null
    },
    setItem(key, value) {
      storage[key] = String(value)
    },
    removeItem(key) {
      delete storage[key]
    },
  }
  const host = { navigate() {} }
  function jsx(type, props) {
    return { type, props: props ?? {} }
  }
  const factory = new Function(
    'jsx',
    'jsxs',
    'host',
    'localStorage',
    'ROUTES_AREA',
    'SIDEBAR_NAV_AREA',
    `${source}\nreturn { ExplorerPage, __plugin }`,
  )
  return factory(jsx, jsx, host, localStorage, 'routes', 'sidebar')
}

function expand(node) {
  if (node == null || typeof node !== 'object') return node
  if (Array.isArray(node)) return node.map(expand)
  if (typeof node.type === 'function') return expand(node.type(node.props ?? {}))
  const children = node.props?.children
  return {
    type: node.type,
    props: { ...node.props, children: expand(children) },
  }
}

function collect(node, acc = []) {
  if (node == null || typeof node === 'boolean') return acc
  if (typeof node === 'string' || typeof node === 'number') {
    acc.push(String(node))
    return acc
  }
  if (Array.isArray(node)) {
    node.forEach((child) => collect(child, acc))
    return acc
  }
  acc.push(node)
  collect(node.props?.children, acc)
  return acc
}

function renderRoute(storage) {
  const { __plugin } = load(storage)
  const items = []
  __plugin.register({
    registerMany(entries) {
      items.push(...entries)
    },
  })
  const page = items.find((entry) => entry.id === 'page')
  if (!page || page.data.path !== '/graph-explorer') {
    throw new Error(`route missing, got ${page && page.data && page.data.path}`)
  }
  return expand(page.render())
}

function iframeSrc(tree) {
  const iframe = collect(tree).find((node) => node && node.type === 'iframe')
  return iframe ? iframe.props.src : null
}

function textOf(tree) {
  return collect(tree)
    .filter((node) => typeof node === 'string')
    .join(' ')
}

function assertNotice(tree, label) {
  const src = iframeSrc(tree)
  if (src) throw new Error(`${label} rendered an iframe: ${src}`)
  const text = textOf(tree)
  if (!text.includes('experimental')) throw new Error(`${label} notice missing experimental`)
  if (!text.includes('Graph Explorer')) throw new Error(`${label} notice missing title`)
  return text
}

const defaultTree = renderRoute({})
const defaultText = assertNotice(defaultTree, 'default')
console.log('route=/graph-explorer')
console.log('default iframe=absent')
console.log('default badge=experimental')
console.log(`default text=${JSON.stringify(defaultText)}`)

const opted = renderRoute({ 'hermes.graphExplorerExperimental': '1' })
const optedSrc = iframeSrc(opted)
if (optedSrc !== 'http://127.0.0.1:7890/api/librarian/explorer') {
  throw new Error(`opt-in iframe was ${optedSrc}`)
}
if (!textOf(opted).includes('experimental')) throw new Error('opt-in page dropped the experimental label')
console.log(`opt-in iframe=${optedSrc}`)

const overridden = renderRoute({
  'hermes.graphExplorerExperimental': '1',
  'hermes.graphExplorerUrl': 'http://127.0.0.1:17890/api/librarian/explorer',
})
const overrideSrc = iframeSrc(overridden)
if (overrideSrc !== 'http://127.0.0.1:17890/api/librarian/explorer') {
  throw new Error(`override iframe was ${overrideSrc}`)
}
console.log(`override iframe=${overrideSrc}`)

function escapeHtml(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
}

function styleAttr(style) {
  if (!style || typeof style !== 'object') return ''
  const css = Object.entries(style)
    .map(([key, value]) => {
      const name = key.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`)
      return `${name}:${value}`
    })
    .join(';')
  return css ? ` style="${escapeHtml(css)}"` : ''
}

function toHtml(node) {
  if (node == null || typeof node === 'boolean') return ''
  if (typeof node === 'string' || typeof node === 'number') return escapeHtml(node)
  if (Array.isArray(node)) return node.map(toHtml).join('')
  if (typeof node.type === 'function') return toHtml(expand(node))
  const props = node.props ?? {}
  const attrs = `${props.className ? ` class="${escapeHtml(props.className)}"` : ''}${styleAttr(props.style)}`
  if (node.type === 'iframe') {
    return `<iframe title="${escapeHtml(props.title || '')}" src="${escapeHtml(props.src || '')}"${attrs}></iframe>`
  }
  return `<${node.type}${attrs}>${toHtml(props.children)}</${node.type}>`
}

const html = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Graph Explorer default</title>
  <style>
    html, body { margin: 0; height: 100%; background: #12161C; font-family: sans-serif; }
    .flex { display: flex; }
    .flex-col { flex-direction: column; }
    .items-center { align-items: center; }
    .gap-2 { gap: 0.5rem; }
    .gap-3 { gap: 0.75rem; }
    .self-start { align-self: flex-start; }
  </style>
</head>
<body>
${toHtml(defaultTree)}
</body>
</html>
`
const artifactDir = process.env.GRAPH_EXPLORER_ARTIFACT_DIR
if (artifactDir) {
  mkdirSync(artifactDir, { recursive: true })
  writeFileSync(join(artifactDir, 'graph-explorer-default-off.html'), html)
}
