import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { jsx } from 'react/jsx-runtime'
import plugin from '../../desktop/plugin.js'
import { fixtureTransport } from './fixtures.mjs'
import { applyDemoTheme } from 'demo-theme'
import { host } from '@hermes/plugin-sdk'

const ownView = item => ({ ...item, observer_id: 'demo-user' })

async function providerThirteen(path, options) {
  const endpoint = path.split('?')[0]
  const result = await fixtureTransport(path, options)
  if (endpoint === '/snapshot') {
    return {
      ...result,
      config: {
        ...result.config, provider_version: '1.3.0', session_mapping: 'per-chat', session_strategy: null, recall_mode: null,
        write_frequency: null, save_messages: null, auto_recall: true, recall_level: 'medium', recall_cadence: 2,
        memory_observer: 'demo-user', memory_observed: 'demo-user', memory_view: 'self'
      },
      chat: { ...result.chat, mapping_source: 'Hermes session' }
    }
  }
  if (endpoint === '/conclusions' || endpoint === '/conclusion-search') return { ...result, items: result.items.map(ownView), observer_id: 'demo-user' }
  if (endpoint === '/conclusion-detail' && result.item) {
    return { ...result, item: ownView(result.item), parents: result.parents.map(ownView), derived: result.derived.map(ownView) }
  }
  return result
}

const contributions = []
const params = new URLSearchParams(location.search)
window.demoCalls = []
window.demoHost = host
window.demoScenario = params.get('scenario') || ''
window.demoHolds = {}
window.demoReleases = {}
plugin.register({
  registerMany: items => contributions.push(...items),
  onDispose() {},
  rest: async (path, options) => {
    window.demoCalls.push({ path, method: options?.method, body: options?.body })
    const endpoint = path.split('?')[0]
    if (window.demoHolds[endpoint]) await new Promise(resolve => { window.demoReleases[endpoint] = resolve })
    if (window.demoScenario === 'disconnected') throw new Error('Synthetic disconnected backend')
    // A new draft: the workspace answers, but the chat has no Honcho session.
    if (window.demoScenario === 'draft' && path.startsWith('/snapshot')) {
      const snapshot = await fixtureTransport(path, options)
      return { ...snapshot, state: 'partial', errors: [{ scope: 'session', message: 'The focused chat has no resolvable Honcho session.' }], chat: { ...snapshot.chat, found: null, honcho_session_id: null, messages: null, hermes_session_id: null } }
    }
    if (window.demoScenario === 'unsupported' && path.startsWith('/capabilities')) return { ok: true, state: 'connected', errors: [], capabilities: { conclusion_search: false, conclusion_detail: false, ask: false, correction: false, ask_evidence: false }, reasons: { conclusion_search: 'Synthetic SDK cannot search conclusions.', conclusion_detail: 'Synthetic SDK cannot inspect provenance.', ask: 'Synthetic SDK cannot ask memory.', correction: 'Synthetic SDK cannot verify corrections.', ask_evidence: 'Synthetic SDK has no evidence.' } }
    // A Honcho server older than 3.3.0: the backend reports no instructions.
    if (window.demoScenario === 'unsupported' && path.startsWith('/instructions')) return { ok: true, state: 'connected', errors: [], capabilities: { instructions: false }, reason: 'Custom instructions need Honcho 3.3.0 or later. This server runs 3.2.2.', agents: [], configured: false }
    // A Honcho server older than 3.0.0: settings stay readable but locked.
    if (window.demoScenario === 'unsupported' && path.startsWith('/session-settings')) {
      const settings = await fixtureTransport(path, options)
      return { ...settings, server_version: '2.5.0', capabilities: { learning: false, observation: false }, reasons: { learning: 'Changing these needs Honcho 3.0.0 or later. This server runs 2.5.0.', observation: 'Changing these needs Honcho 3.0.0 or later. This server runs 2.5.0.' } }
    }
    if (window.demoScenario === 'unknown-correction' && path.startsWith('/corrections')) return { ok: false, verified: false, outcome: 'unknown', state: 'unknown', errors: [{ scope: 'correction', message: 'Synthetic response lost. Inspect memory before retrying.' }] }
    // Hermes's Honcho provider 1.3.0: one session per chat, and memory is the
    // user's own view.
    if (window.demoScenario === 'provider-1.3') return providerThirteen(path, options)
    return fixtureTransport(path, options)
  },
})
applyDemoTheme(params.get('theme') || 'dark')
// Hermes Desktop renders its redesigned "portal" shell by default, and every
// portal rule is gated on <html data-shell="portal">. The default accent
// (blue) and density (comfortable) leave their attributes unset. ?shell=classic
// shows the classic shell a user can switch back to.
if (params.get('shell') !== 'classic') document.documentElement.dataset.shell = 'portal'
if (window.demoScenario === 'cross-profile') {
  // The "all profiles" sidebar focuses a chat owned by another local profile
  // while the window's active profile stays put.
  host.state.profile.set('work')
}
if (window.demoScenario === 'focus-handoff') {
  // Model the real host seam: its pane handler runs below window capture and
  // changes the SDK focus from the tile to a different route-primary chat.
  let handedOff = false
  document.addEventListener('pointerdown', event => {
    if (handedOff || !event.target.closest('[data-honcho-surface]')) return
    handedOff = true
    host.state.focusedStoredSessionId.set('primary-other')
    host.state.focusedSessionId.set('primary-runtime')
  }, true)
  const nav = document.createElement('button')
  const label = document.createElement('span')
  label.dataset.tour = 'sidebar-nav-hermes-honcho-plugin:nav'
  label.textContent = 'Open Honcho page'
  nav.append(label)
  nav.onclick = () => {
    location.hash = '#/honcho'
    setTimeout(() => {
      host.state.focusedStoredSessionId.set(null)
      host.state.focusedSessionId.set(null)
      root.render(jsx(QueryClientProvider, { client, children: contributions.find(item => item.id === 'page').render() }))
    }, 0)
  }
  document.getElementById('demo-label').append(nav)
}
const contribution = contributions.find(item => item.id === (params.get('pane') ? 'memory' : 'page'))
const client = new QueryClient({ defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } } })
const root = createRoot(document.getElementById('root'))
root.render(jsx(QueryClientProvider, { client, children: contribution.render() }))