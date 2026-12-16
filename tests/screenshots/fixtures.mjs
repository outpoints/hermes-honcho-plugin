// Invented demonstration data only. Never capture or import a real profile.
export const sessionId = 'demo-field-notes'
export const timestamp = '2026-01-15T10:30:00Z'
const otherSession = 'demo-trip-planning'
const at = (day, time) => `2026-01-${String(day).padStart(2, '0')}T${time}:00Z`
const sessionQueue = { total: 31, completed: 30, pending: 0, in_progress: 1 }
const workspaceQueue = { total: 212, completed: 211, pending: 0, in_progress: 1 }
const base = { ok: true, state: 'connected', profile: 'demo', errors: [], stale_at: timestamp }

// Real wire formats: Hermes saves assistant turns as markdown and prefixes
// each chunk after the first of an oversized turn with "[continued] ".
const coastalDraft = `## Coastal route draft

The **Harbour Loop** is ready for review.

| Leg | Distance | Terrain |
| --- | --- | --- |
| Harbour to lighthouse | 2.4 km | Paved |
| Lighthouse to cove | 1.8 km | Sand and shingle |
| Cove to car park | 2.0 km | Grass path |

### Seasonal notes

- Check the tide table before crossing the cove. The sand route closes about two hours either side of high tide.
- Pack a wind layer from October to March.

### Packing checklist

- Water
- Wind layer
- Printed map

Two rest stops are marked: the lighthouse bench and the café at the cove.`
const messages = [
  ['demo-user', 'Let’s organize the field guide by habitat. Start with coastal trails, then add woodland routes.', 14, '16:31'],
  ['demo-assistant', 'I’ll keep every route in the same format:\n\n1. **Distance** in kilometers\n2. **Terrain** and surface\n3. **Seasonal notes**\n4. A short packing checklist\n\nThe coastal section comes first.', 14, '16:33'],
  ['demo-user', 'Use kilometers for distance. Keep the overview short and put the detailed observations in a separate section.', 15, '10:11'],
  ['demo-assistant', coastalDraft, 15, '10:14'],
  ['demo-assistant', '[continued] Detailed observations moved to `field-guide/coastal-notes.md`, so the overview stays under 120 words.', 15, '10:14'],
  ['demo-user', 'For the next draft, prioritize routes that can be completed in a morning without specialist equipment.', 15, '10:26'],
  ['demo-assistant', 'Understood. I’ll mark the three **morning-length routes** first and move the ridge traverse to a later section.', 15, '10:28'],
].map(([peer_id, content, day, time], index) => ({ id: `demo-message-${index + 1}`, session_id: sessionId, peer_id, content, created_at: at(day, time), token_count: Math.ceil(content.length / 4), metadata: { source: 'synthetic-demo' } }))

// Honcho 3.5 records the messages an explicit conclusion came from. Derived
// levels cite premises instead, and older explicit records cite nothing.
const conclusion = (id, content, { level = 'explicit', session = sessionId, day = 15, time = '10:30', parents = [], derived = 1, cited = null } = {}) => ({
  id: `demo-conclusion-${id}`, content, observer_id: 'demo-assistant', observed_id: 'demo-user',
  source_session_id: session, belongs_to_current_session: session === sessionId, level,
  created_at: at(day, time), source_ids: parents.map(parent => `demo-conclusion-${parent}`), times_derived: derived,
  source_message_ids: cited && cited.map(index => `demo-message-${index}`), source_message_ids_truncated: false,
})
// Honcho lists conclusions newest first, so the fixture does too.
const conclusions = [
  conclusion(3, 'Morning-length routes that need no specialist equipment are the current planning priority.', { level: 'deductive', time: '10:29', parents: [5, 1] }),
  conclusion(4, 'Wants each route to end with a short packing checklist.', { level: 'deductive', time: '10:16', parents: [1] }),
  conclusion(2, 'Uses kilometers for every distance and a fixed distance, terrain, and seasonal-notes format.', { time: '10:12', derived: 2, cited: [3, 2] }),
  conclusion(1, 'Prefers concise route overviews, with detailed observations kept in a separate section.', { time: '10:04', derived: 3, cited: [3] }),
  conclusion(5, 'Plans to publish the coastal section before the woodland section.', { day: 14, time: '16:40', cited: [1] }),
  conclusion(6, 'Tends to ask for tide and wind notes on any coastal route.', { level: 'inductive', session: otherSession, day: 12, parents: [5, 7], derived: 4 }),
  conclusion(8, 'Practical rest stops matter more to this group than scenic detours.', { level: 'deductive', session: otherSession, day: 11, time: '11:05', parents: [7] }),
  conclusion(7, 'Is writing the guide for a small walking group, not for experienced hikers.', { session: otherSession, day: 11, time: '10:50' }),
]
const current = conclusions.filter(item => item.belongs_to_current_session)
// Honcho formats: CATEGORY: Key: value peer cards, markdown summaries, and
// Representation.format_as_markdown() for session and peer context.
const peerCard = [
  'IDENTITY: Name: demo-user',
  'IDENTITY: Role: Organizer of a small walking group',
  'ATTRIBUTE: Units: Kilometers for every distance',
  'ATTRIBUTE: Format: Distance, terrain, seasonal notes, packing checklist',
  'ATTRIBUTE: Prefers practical checklists',
  'ATTRIBUTE: Values clear source provenance',
  'INSTRUCTION: Keep route overviews short',
]
const summary = `A synthetic field guide is being organized by habitat for a small walking group. The coastal section comes first, then woodland routes.

Every route uses one format:

1. **Distance** in kilometers
2. **Terrain** and seasonal notes
3. A short **packing checklist**

Detailed observations live in \`field-guide/coastal-notes.md\`, so each overview stays short. The next draft leads with morning-length routes.`
const representation = `## Explicit Observations

[2026-01-14 16:40:12] demo-user plans to publish the coastal section before the woodland section.
[2026-01-15 10:02:31] demo-user wants the field guide organized by habitat.
[2026-01-15 10:02:31] demo-user wants coastal trails before woodland routes.
[2026-01-15 10:11:05] demo-user uses kilometers for every distance.
[2026-01-15 10:11:05] demo-user wants route overviews kept short.
[2026-01-15 10:26:48] demo-user wants routes that can be finished in a morning without specialist equipment listed first.

## Deductive Observations

[2026-01-15 10:29:40] Morning-length routes that need no specialist equipment are the current planning priority.
   Premises:
   - demo-user wants routes that can be finished in a morning without specialist equipment listed first.
   - demo-user plans to publish the coastal section before the woodland section.

`
const peerContext = `## Explicit Observations

[2026-01-11 10:50:03] demo-user is writing the guide for a small walking group, not for experienced hikers.
[2026-01-12 09:15:44] demo-user asked for tide and wind notes on a coastal route.

## Deductive Observations

[2026-01-11 11:05:19] Practical rest stops matter more to this group than scenic detours.
   Premises:
   - demo-user is writing the guide for a small walking group, not for experienced hikers.

## Inductive Observations

 **Pattern** [high]: Tends to ask for tide and wind notes on any coastal route.
   **Type**: tendency
   **Sources**:
   - demo-user asked for tide and wind notes on a coastal route.
   - demo-user plans to publish the coastal section before the woodland section.

`
// Mirrors the backend's copy_text sections.
const copyText = [
  ['SESSION REPRESENTATION', representation],
  ['SESSION SUMMARY', summary],
  ['SESSION MESSAGES', messages.map(message => `${message.peer_id}: ${message.content}`).join('\n\n')],
  ['PEER CONTEXT', peerContext],
  ['PEER CARD', peerCard.join('\n')],
].map(([label, value]) => `[${label}]\n${value.trim()}`).join('\n\n')
// Honcho 3.3 custom instructions, already resolved the way the backend does:
// session settings before workspace settings, an agent's own text before the
// shared text, and peer card never using the shared text.
const instruction = (module, source, text) => ({ module, source, text, text_truncated: false, off: false })
const sharedInstruction = 'Write about demo-user in plain English. Use kilometers, and name the route when a fact is about one route.'
const instructions = {
  capabilities: { instructions: true }, reason: null, server_version: '3.8.0', configured: true,
  shared: instruction(null, 'workspace.shared', sharedInstruction),
  agents: [
    instruction('reasoning', 'workspace.shared', sharedInstruction),
    instruction('summary', 'workspace.summary', 'Keep summaries to decisions and the next draft’s priorities. Skip greetings and small talk.'),
    instruction('dialectic', 'session.dialectic', 'Answer in two or three sentences, then name the conclusions you relied on.'),
    instruction('dream', 'workspace.shared', sharedInstruction),
    instruction('peer_card', 'workspace.peer_card', 'Keep only facts that matter for planning walks: units, format, and the group’s needs.'),
  ],
  across_sessions: instruction('dialectic', 'workspace.shared', sharedInstruction),
}
// Both stored summaries. Honcho gives a summary at most 40% of the budget left
// after the representation and peer card, so small previews return none.
const storedSummaries = {
  short: { content: summary, content_truncated: false, token_count: 900, created_at: at(15, '10:28') },
  long: null,
}

const answer = `Use kilometers. Keep each route overview short, put detailed observations in their own section, and end the route with a short packing checklist.

### What memory says

1. **Units:** every distance is in kilometers.
2. **Format:** distance, terrain and seasonal notes, then the checklist.
   - Detailed observations go in a separate section.
3. **Coastal routes** also get tide and wind notes.

The ridge traverse is still deferred to a later section.`

export const fixtures = {
  '/snapshot': { ...base, latency_ms: 38, config: { workspace_id: 'demo-workspace', endpoint: 'https://honcho.example.com', user_peer: 'demo-user', ai_peer: 'demo-assistant', provider_version: '1.2.0', session_mapping: 'strategy', session_strategy: 'per-repo', recall_mode: 'hybrid', write_frequency: 'async', save_messages: true, auto_recall: null, recall_level: null, recall_cadence: null, memory_observer: 'demo-assistant', memory_observed: 'demo-user', memory_view: 'agent', context_tokens: null }, chat: { found: true, hermes_session_id: 'demo-conversation', honcho_session_id: sessionId, messages: messages.length, messages_kind: 'exact', peers: ['demo-user', 'demo-assistant'], queue: sessionQueue, mapping_source: 'repository', cwd: '/demo/field-guide', latest_message_at: messages.at(-1).created_at, latest_peer_id: 'demo-assistant' }, queue: workspaceQueue, totals: { conclusions: conclusions.length }, total_kinds: { sessions: null, peers: null, conclusions: 'exact' } },
  '/messages': { ...base, items: [...messages].reverse(), total: messages.length, total_kind: 'exact', page: 1, pages: 1 },
  '/context': { ...base, session: { summary, messages, token_count: null }, stored_summaries: storedSummaries, session_representation: representation, peer_context: peerContext, peer_card: peerCard, layers: { peer_card: true, conclusions: true, summaries: true, messages: true }, copy_text: copyText, preview: copyText, character_count: copyText.length, token_estimate: Math.ceil(copyText.length / 4), token_budget: 2048, scope_explanation: 'Session layers come from this demonstration session. The peer card covers the whole workspace.' },
  '/scopes': { ...base, items: [], capabilities: { scope_search: false } },
  '/activity': { ...base, session_queue: sessionQueue, workspace_queue: workspaceQueue, sdk_version: '2.11.0', capability_note: 'Detailed reasoning traces are not exposed by this SDK.' },
  '/instructions': { ...base, session_id: sessionId, workspace_id: 'demo-workspace', ...instructions },
}

// Session settings in the backend's shape: each switch with the value in
// effect and where it comes from, and each peer's settings in this session.
const learningRow = (key, choice, workspace = null) => {
  const session = choice === 'inherit' ? null : choice === 'on'
  const source = session !== null ? 'session' : workspace !== null ? 'workspace' : 'server'
  return { key, choice, session, legacy: false, workspace, effective: session ?? workspace, source }
}
const settingsPeer = (id, role, observeMe, observeOthers) => ({
  id, role, observe_me: observeMe, observe_others: observeOthers, peer_observe_me: null,
  effective_observe_me: observeMe ?? true, observe_me_source: observeMe === null ? 'default' : 'session',
  effective_observe_others: observeOthers === true, observe_others_source: observeOthers === null ? 'unset' : 'session',
})
const sessionSettings = {
  ...base, session_id: sessionId, workspace_id: 'demo-workspace', server_version: '3.8.0', revision: '5e'.repeat(32),
  capabilities: { learning: true, observation: true }, reasons: {}, user_peer: 'demo-user', ai_peer: 'demo-assistant',
  learning: [learningRow('reasoning', 'inherit'), learningRow('summary', 'inherit', true), learningRow('dream', 'off'), learningRow('peer_card', 'inherit')],
  peers: [settingsPeer('demo-user', 'user', true, true), settingsPeer('demo-assistant', 'ai', true, true)],
  peers_truncated: false, queue: sessionQueue,
}
let settingsState = structuredClone(sessionSettings)
let settingsRevision = 0
const settingsTickets = new Map()

function plannedSettings(body) {
  const planned = []
  for (const [key, to] of Object.entries(body.learning || {})) {
    const row = settingsState.learning.find(item => item.key === key)
    if (row && row.choice !== to) planned.push({ id: `learning.${key}`, kind: 'learning', key, from: row.choice, to })
  }
  for (const [peerId, change] of Object.entries(body.observation || {})) {
    const peer = settingsState.peers.find(item => item.id === peerId)
    for (const [field, to] of Object.entries(change)) {
      const from = peer[field] === null ? 'unset' : peer[field] ? 'on' : 'off'
      if (to && from !== to) planned.push({ id: `observation.${peerId}.${field}`, kind: 'observation', peer_id: peerId, field, from, to })
    }
  }
  return planned
}

function applySettings(planned) {
  for (const change of planned) {
    if (change.kind === 'learning') {
      const index = settingsState.learning.findIndex(item => item.key === change.key)
      settingsState.learning[index] = learningRow(change.key, change.to, settingsState.learning[index].workspace)
    } else {
      const index = settingsState.peers.findIndex(item => item.id === change.peer_id)
      const peer = settingsState.peers[index]
      const next = { observe_me: peer.observe_me, observe_others: peer.observe_others, [change.field]: change.to === 'on' }
      settingsState.peers[index] = settingsPeer(peer.id, peer.role, next.observe_me, next.observe_others)
    }
  }
  settingsState.revision = (++settingsRevision).toString(16).padStart(64, '0')
}

let ticketSequence = 0
const correctionTickets = new Map()
const correctionTarget = { workspace_id: 'demo-workspace', session_id: sessionId, observer_id: 'demo-assistant', observed_id: 'demo-user' }

export async function fixtureTransport(path, options = {}) {
  const endpoint = path.split('?')[0]
  const body = options.body || {}
  if (endpoint === '/capabilities') return { ...base, capabilities: { conclusion_search: true, conclusion_detail: true, ask: true, correction: true, ask_evidence: true }, reasons: {} }
  if (endpoint === '/conclusions') {
    const items = body.scope === 'all' ? conclusions : current
    return { ...base, items, total: items.length, total_kind: 'exact', page: 1, pages: 1, observer_id: 'demo-assistant', observed_id: 'demo-user' }
  }
  if (endpoint === '/conclusion-search') {
    const pool = body.scope === 'all' ? conclusions : current
    const items = pool.filter(item => item.content.toLowerCase().includes((body.query || '').toLowerCase()))
    return { ...base, items, total: items.length, query: body.query, scope: body.scope }
  }
  if (endpoint === '/conclusion-detail') {
    const item = conclusions.find(candidate => candidate.id === body.conclusion_id)
    const cited = (item?.source_message_ids || []).map(id => messages.find(message => message.id === id)).filter(Boolean)
    return { ...base, item: item || null, parents: conclusions.filter(parent => item?.source_ids.includes(parent.id)), derived: conclusions.filter(child => child.source_ids.includes(body.conclusion_id)), cited_messages: cited, capabilities: { parents: true, derived: true, citations: true }, truncated: false, citations_truncated: false }
  }
  if (endpoint === '/search') {
    const query = (body.query || '').toLowerCase().replace(/s$/, '')
    return { ...base, items: messages.filter(message => message.content.toLowerCase().includes(query)).map((message, index) => ({ ...message, rank: index + 1 })), query: body.query }
  }
  if (endpoint === '/context' && (body.token_budget || 0) < 2250) {
    // 900 / 0.4: below this the stored summary can't fit, as on a real server.
    const context = structuredClone(fixtures['/context'])
    return { ...context, token_budget: body.token_budget, session: { ...context.session, summary: '', messages: context.session.messages.slice(-2) }, layers: { ...context.layers, summaries: false } }
  }
  if (endpoint === '/ask') return { ...base, query: body.query, scope: body.scope, answer, evidence: body.include_evidence ? { conclusions: ['demo-conclusion-2', 'demo-conclusion-1', 'demo-conclusion-4'].map(id => conclusions.find(item => item.id === id)), messages: [messages[2]].map(({ id, session_id, peer_id, created_at }) => ({ id, session_id, peer_id, created_at })), tool_calls: [], reasoning_trace_id: 'demo-trace' } : null }
  if (endpoint === '/correction-ticket') {
    const ticket = `demo-ticket-${++ticketSequence}`
    correctionTickets.set(ticket, body.content)
    return { ...base, ticket, target: correctionTarget, content: body.content }
  }
  if (endpoint === '/corrections') {
    if (!correctionTickets.has(body.ticket)) throw new Error('Synthetic ticket is missing or already consumed')
    const content = correctionTickets.get(body.ticket)
    correctionTickets.delete(body.ticket)
    return { ...base, verified: true, outcome: 'verified', target: correctionTarget, item: { ...conclusions[0], id: `demo-correction-${ticketSequence}`, content, created_at: at(15, '10:40'), level: 'explicit', source_ids: [], times_derived: 1 } }
  }
  if (endpoint === '/session-settings') return structuredClone(settingsState)
  if (endpoint === '/session-settings-ticket') {
    if (body.revision !== settingsState.revision) return { ...base, ok: false, state: 'stale', ticket: null, errors: [{ scope: 'settings', message: 'These settings changed after you opened them.' }] }
    const ticket = `demo-settings-ticket-${++ticketSequence}`
    const changes = plannedSettings(body)
    settingsTickets.set(ticket, changes)
    return { ...base, state: 'ready', ticket, target: { workspace_id: 'demo-workspace', session_id: sessionId }, changes }
  }
  if (endpoint === '/session-settings-save') {
    if (!settingsTickets.has(body.ticket)) throw new Error('Synthetic settings ticket is missing or already consumed')
    const changes = settingsTickets.get(body.ticket)
    settingsTickets.delete(body.ticket)
    applySettings(changes)
    return { ...structuredClone(settingsState), verified: true, outcome: 'verified', state: 'verified', target: { workspace_id: 'demo-workspace', session_id: sessionId }, changes: changes.map(change => ({ ...change, status: 'verified' })) }
  }
  if (!(endpoint in fixtures)) throw new Error(`Demo blocks writes and unknown endpoints: ${endpoint}`)
  return structuredClone(fixtures[endpoint])
}