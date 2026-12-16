// Development-only capture harness. The shipped plugin remains uncompiled ESM.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { readFile, readdir, writeFile, mkdir, mkdtemp, rm } from 'node:fs/promises'
import { createServer } from 'node:http'
import { dirname, resolve, join, extname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { execFileSync } from 'node:child_process'

const repo = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const source = process.env.HERMES_SOURCE
const scratch = process.env.SCREENSHOT_WORK_DIR
assert(source && scratch, 'Set HERMES_SOURCE to a prepared Hermes checkout and SCREENSHOT_WORK_DIR to a scratch directory.')
const hostRoot = resolve(source)
const src = join(hostRoot, 'apps/desktop/src')
const dist = join(hostRoot, 'apps/desktop/dist')
const requireHost = createRequire(join(hostRoot, 'package.json'))
const { build } = requireHost('esbuild')
const { chromium } = requireHost('playwright')
await mkdir(scratch, { recursive: true })
const work = await mkdtemp(join(resolve(scratch), 'honcho-screens-'))
const output = process.env.SCREENSHOT_OUTPUT_DIR ? resolve(process.env.SCREENSHOT_OUTPUT_DIR) : join(repo, 'docs/screenshots')
// On some host builds, changing host focus right after an in-plugin click does
// not reach the plugin in this isolated harness, so these steps time out. They
// capture no images. SCREENSHOT_SKIP_FOCUS_STEPS=1 leaves them out and records
// that in verification.json instead of failing the whole run.
const skipFocusSteps = process.env.SCREENSHOT_SKIP_FOCUS_STEPS === '1'
const FOCUS_STEPS = ['pending write dismissal and duplicate-submit guard', 'focus change suppresses stale answers and prevents confirmed write', 'pane focus handoff retains inspected tile', 'portalled menu preserves inspection target', 'host sidebar navigation preserves inspection target without reading host markup']
await mkdir(output, { recursive: true })
const hostHtml = await readFile(join(dist, 'index.html'), 'utf8')
// Newer builds inject most stylesheets from their scripts, so index.html
// links few or none (from late 2026, only a small transport sheet). Load
// every shipped stylesheet, as the app does once the components that own them
// mount, after the ones index.html links.
const linkedCss = [...hostHtml.matchAll(/href="([^"]+\.css)"/g)].map(m => m[1].replace(/^\.\//, '/'))
const shippedCss = (await readdir(join(dist, 'assets'))).filter(name => name.endsWith('.css')).sort().map(name => `/assets/${name}`)
const cssLinks = [...new Set([...linkedCss, ...shippedCss])]
assert(cssLinks.length, 'Build Hermes Desktop first: no shipped stylesheet found.')
const sdkSource = await readFile(join(src, 'sdk/index.ts'), 'utf8')
const pluginSource = await readFile(join(repo, 'desktop/plugin.js'), 'utf8')
const uiModules = {
  Button: 'components/ui/button', Codicon: 'components/ui/codicon', CopyButton: 'components/ui/copy-button',
  Dialog: 'components/ui/dialog', DialogContent: 'components/ui/dialog', DialogDescription: 'components/ui/dialog', DialogFooter: 'components/ui/dialog', DialogHeader: 'components/ui/dialog', DialogTitle: 'components/ui/dialog',
  DisclosureCaret: 'components/ui/disclosure-caret', MessageTextContent: 'components/assistant-ui/markdown-text',
  DropdownMenu: 'components/ui/dropdown-menu', DropdownMenuContent: 'components/ui/dropdown-menu', DropdownMenuItem: 'components/ui/dropdown-menu', DropdownMenuTrigger: 'components/ui/dropdown-menu',
  PanelEmpty: 'app/overlays/panel', SearchField: 'components/ui/search-field', SegmentedControl: 'components/ui/segmented-control',
  Select: 'components/ui/select', SelectContent: 'components/ui/select', SelectItem: 'components/ui/select', SelectTrigger: 'components/ui/select', SelectValue: 'components/ui/select',
  Skeleton: 'components/ui/skeleton', Textarea: 'components/ui/textarea', Tip: 'components/ui/tooltip',
}
for (const name of Object.keys(uiModules)) assert(sdkSource.includes(name), `Host SDK is missing ${name}`)
const themeSource = await readFile(join(src, 'themes/context.tsx'), 'utf8')
const themeTokens = themeSource.match(/  const seeds: Record<string, string> = \{[\s\S]+?(?=  const chromeBg)/)?.[0]
const mixTokens = themeSource.match(/const mixesFor = [\s\S]+?\n\}\)/)?.[0]
assert(themeTokens && mixTokens, 'Host theme application changed. Review the capture adapter.')
const theme = `import { nousTheme, DEFAULT_TYPOGRAPHY } from '@/themes/presets';
import { ensureContrast } from '@hermes/shared/color';
import { harmonize, readableInk } from '@/themes/color';
${mixTokens}
export function applyDemoTheme(mode) {
 const root = document.documentElement, isDark = mode === 'dark';
 const c = isDark ? nousTheme.darkColors : nousTheme.colors;
 const typo = { ...DEFAULT_TYPOGRAPHY, ...nousTheme.typography };
 const midground = c.midground ?? c.ring, PRIMARY_SOLID_FOREGROUND = '#fcfcfc';
 // Host-only knobs and the chat font picker are stubbed. The copied seed block
 // must keep running when the host adds calls inside it.
 const chatFontFamily = '', resolveChatFontFamily = (_, fallback) => fallback, applyTypographyKnobs = () => {}, applyChosenFont = () => {};
 root.classList.toggle('dark', isDark); root.style.colorScheme = mode;
 ${themeTokens}
}`
const sdk = `
import { atom } from 'nanostores';
import { QueryClient } from '@tanstack/react-query';
export { atom } from 'nanostores';
export { useStore as useValue } from '@nanostores/react';
export { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
export const queryClient = new QueryClient();
export { cn } from '@/lib/utils';
export { StatusDot } from '@/components/status-dot';
${Object.entries(uiModules).map(([name, path]) => `export { ${name} } from '@/${path}';`).join('\n')}
export * as icons from '@/lib/icons';
export const PANES_AREA='panes', PALETTE_AREA='palette', ROUTES_AREA='routes', SIDEBAR_NAV_AREA='sidebar.nav', STATUSBAR_AREAS={right:'statusBar.right'};
const values={profile:'demo',focusedSessionProfile:'demo',focusedSessionOwner:{profile:'demo',connectionId:'local'},connectionId:'local',focusedSessionId:'demo-runtime',focusedStoredSessionId:'demo-conversation',cwd:'/demo/field-guide',busy:false,awaitingResponse:false,viewport:{width:1200}};
export const host={state:Object.fromEntries(Object.entries(values).map(([key,value])=>[key,atom(value)])),paneVisibility:()=>atom(true),navigate:()=>{},notify:()=>{}};
`
const virtual = {
  '@hermes/plugin-sdk': sdk,
  'demo-theme': theme,
  '@/i18n': "import { en } from '@/i18n/en'; export const useI18n=()=>({t:en,locale:'en'}); export const translateNow=key=>key; export const isBundledLocale=value=>value==='en';",
  '@/lib/keybinds/use-keybind-hint': 'export const useKeybindHint=()=>null;',
  '@/lib/haptics': 'export const triggerHaptic=()=>{};',
  // PanelEmpty shares a module with overlay chrome it never renders.
  'overlay-view': "export const OVERLAY_TOP_CLEARANCE=''; export function OverlayView(props){ return props.children }",
}
// Generic arrows (`<T,>(...)`) only parse as TypeScript, not TSX.
const hostLoader = file => file.endsWith('.css') ? 'css' : file.endsWith('.tsx') ? 'tsx' : file.endsWith('.ts') ? 'ts' : 'tsx'
let server, browser
try {
  await build({ entryPoints: [join(repo, 'tests/screenshots/app.mjs')], outfile: join(work, 'app.js'), bundle: true, format: 'esm', jsx: 'automatic', platform: 'browser', nodePaths: [join(hostRoot, 'node_modules')], define: { 'process.env.NODE_ENV': '"production"', 'import.meta.env': JSON.stringify({ DEV: false, PROD: true, MODE: 'production', SSR: false, BASE_URL: '/' }) }, plugins: [{ name: 'isolated-host-ui', setup(builder) {
    builder.onResolve({ filter: /.*/ }, args => {
      if (args.path in virtual) return { path: args.path, namespace: 'demo' }
      if (args.path === './overlay-view') return { path: 'overlay-view', namespace: 'demo' }
      if (args.path.startsWith('@/')) return { path: args.path.slice(2), namespace: 'host-source' }
    })
    builder.onLoad({ filter: /.*/, namespace: 'demo' }, args => ({ contents: virtual[args.path], loader: 'tsx', resolveDir: src }))
    builder.onLoad({ filter: /.*/, namespace: 'host-source' }, async args => {
      const target = join(src, args.path)
      for (const suffix of ['', '.ts', '.tsx', '/index.ts', '/index.tsx']) {
        try { return { contents: await readFile(target + suffix, 'utf8'), loader: hostLoader(target + suffix), resolveDir: dirname(target + suffix) } } catch (error) { if (error.code !== 'ENOENT' && error.code !== 'EISDIR') throw error }
      }
      throw new Error(`Missing host module: ${args.path}`)
    })
  } }] })
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Honcho synthetic demo</title>${cssLinks.map(url => `<link rel="stylesheet" href="${url}">`).join('')}<link rel="stylesheet" href="/app.css"><style>body{margin:0;background:var(--ui-bg-base,var(--dt-background));color:var(--ui-text-primary);font-family:var(--dt-font-sans)}#demo-label{box-sizing:border-box;height:38px;padding:10px 24px;border-bottom:1px solid var(--ui-stroke-tertiary);font-size:12px;line-height:17px;color:var(--ui-text-secondary);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}#root{height:calc(100vh - 38px)}</style></head><body><div id="demo-label">Honcho for Hermes · Synthetic demo data · No live account connected</div><div id="root"></div><script type="module" src="/app.js"></script></body></html>`
  server = createServer(async (request, response) => {
    try {
      const path = new URL(request.url, 'http://fixture').pathname
      let data, mime
      if (path === '/') { data = html; mime = 'text/html' }
      else if (['/app.js', '/app.css'].includes(path)) { data = await readFile(join(work, path.slice(1))); mime = path.endsWith('.css') ? 'text/css' : 'text/javascript' }
      else if (path.startsWith('/assets/') && !path.includes('..')) { data = await readFile(join(dist, path)); mime = { '.css': 'text/css', '.woff2': 'font/woff2', '.woff': 'font/woff', '.ttf': 'font/ttf' }[extname(path)] || 'application/octet-stream' }
      else { response.writeHead(404); response.end(); return }
      response.writeHead(200, { 'Content-Type': mime }); response.end(data)
    } catch { response.writeHead(404); response.end() }
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const origin = `http://127.0.0.1:${server.address().port}`
  browser = await chromium.launch({ headless: true })
  const page = await browser.newPage({ viewport: { width: 1200, height: 800 }, deviceScaleFactor: 2, locale: 'en-US', timezoneId: 'UTC' })
  const errors = [], blocked = [], captures = []
  const accessibility = []
  const axeSource = await readFile(process.env.AXE_SOURCE || requireHost.resolve('axe-core/axe.min.js'), 'utf8')
  const checkAccessibility = async name => {
    await page.addScriptTag({ content: axeSource })
    const violations = await page.evaluate(async () => (await axe.run(document.getElementById('root'), { runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21aa'] } })).violations.map(v => ({ id: v.id, impact: v.impact, targets: v.nodes.map(n => n.target) })))
    accessibility.push({ name, violations })
  }
  page.on('pageerror', error => errors.push(error.message))
  await page.route('**/*', route => {
    if (new URL(route.request().url()).origin === origin) return route.continue()
    blocked.push(route.request().url()); return route.abort()
  })
  const ready = async () => {
    await page.waitForFunction(() => document.body.innerText.includes('demo-field-notes'))
    await page.evaluate(() => document.fonts.ready)
  }
  const capture = async name => {
    await page.mouse.move(0, 0)
    await page.screenshot({ path: join(output, name), animations: 'disabled' })
    captures.push({ file: name, width: page.viewportSize().width * 2, height: page.viewportSize().height * 2 })
  }
  const settled = () => page.waitForFunction(() => !document.querySelector('[data-slot="skeleton"]'))
  const tab = name => page.getByRole('tab', { name: new RegExp(`^${name}\\b`) })
  await page.goto(origin); await ready(); await settled()
  await capture('memory-dark.png')
  await checkAccessibility('memory-dark')
  assert.equal(await page.evaluate(() => window.demoCalls.some(call => /\/ask(?:\?|$)|\/correction/.test(call.path))), false, 'Landing must not ask or write automatically')

  // Inspect a conclusion's premises from the master list.
  await page.getByRole('button', { name: /Morning-length routes/ }).click()
  await page.waitForFunction(() => window.demoCalls.some(call => call.path.startsWith('/conclusion-detail')))
  await page.getByRole('heading', { name: 'Premises', exact: true }).waitFor()
  await settled()
  await capture('provenance.png')
  await checkAccessibility('provenance')

  // An explicit conclusion shows the messages it came from (Honcho 3.5), and
  // no empty Premises list. It is also a premise of the open one, so close that.
  await page.getByRole('button', { name: 'Close conclusion' }).click()
  await page.getByRole('button', { name: /Prefers concise route overviews/ }).click()
  await page.getByRole('heading', { name: 'Cited messages', exact: true }).waitFor(); await settled()
  assert.equal(await page.getByText('Use kilometers for distance. Keep the overview short', { exact: false }).count(), 1, 'The cited message renders once')
  assert.equal(await page.getByRole('heading', { name: 'Premises', exact: true }).count(), 0, 'An explicit conclusion with cited messages shows no empty Premises list')
  await capture('provenance-citations.png')
  await checkAccessibility('provenance-citations')

  // Semantic conclusion search submits on Enter only.
  await page.getByRole('button', { name: 'Close conclusion' }).click()
  await page.getByRole('textbox', { name: 'Search memory', exact: true }).fill('kilometers')
  assert.equal(await page.evaluate(() => window.demoCalls.some(call => call.path.startsWith('/conclusion-search'))), false)
  await page.getByRole('textbox', { name: 'Search memory', exact: true }).press('Enter')
  await page.waitForFunction(() => window.demoCalls.some(call => call.path.startsWith('/conclusion-search')))
  await page.getByText('Results for “kilometers”').waitFor()
  await capture('memory-search.png')

  for (const [name, file] of [['Messages', 'messages.png'], ['Context', 'context.png'], ['Status', 'diagnostics.png']]) {
    await tab(name).click()
    await settled()
    await capture(file)
  }
  await checkAccessibility('status')

  // Session settings: each value with its source, a reviewed change, and a
  // verified save. Opening the tab or moving a control writes nothing.
  await page.setViewportSize({ width: 1200, height: 1000 })
  await tab('Settings').click(); await settled()
  await page.getByRole('heading', { name: 'Learning from new messages', exact: true }).waitFor()
  await capture('settings.png')
  await checkAccessibility('settings')
  await page.getByRole('group', { name: 'Conclusions', exact: true }).getByRole('button', { name: 'Off', exact: true }).click()
  await page.getByRole('list', { name: 'Settings for demo-user', exact: true }).getByRole('group', { name: 'Learn from their messages', exact: true }).getByRole('button', { name: 'Off', exact: true }).click()
  await page.getByRole('heading', { name: 'Review changes', exact: true }).waitFor()
  assert.equal(await page.getByText('Skipped while conclusions are off.', { exact: true }).count(), 2, 'Dreams and peer card updates follow conclusions')
  assert.equal(await page.evaluate(() => window.demoCalls.some(call => call.path.startsWith('/session-settings-'))), false, 'Changing a control must not write')
  await capture('settings-review.png')
  await checkAccessibility('settings-review')
  // Moving a control back removes it from the review.
  await page.getByRole('group', { name: 'Conclusions', exact: true }).getByRole('button', { name: 'Inherit', exact: true }).click()
  await page.getByRole('button', { name: 'Save 1 change', exact: true }).waitFor()
  await page.getByRole('group', { name: 'Conclusions', exact: true }).getByRole('button', { name: 'Off', exact: true }).click()
  await page.getByRole('button', { name: 'Save 2 changes', exact: true }).evaluate(button => { button.click(); button.click() })
  await page.getByText('Saved and verified', { exact: true }).waitFor()
  assert.equal(await page.evaluate(() => window.demoCalls.filter(call => call.path.startsWith('/session-settings-ticket')).length), 1, 'A double click saves once')
  assert.equal(await page.evaluate(() => window.demoCalls.filter(call => call.path.startsWith('/session-settings-save')).length), 1)
  await page.getByText('Off · set for this session', { exact: true }).first().waitFor()
  await settled()
  await capture('settings-saved.png')
  await checkAccessibility('settings-saved')
  await page.setViewportSize({ width: 1200, height: 800 })

  // A preview budget too small for the stored summary says so and offers a
  // larger one, instead of reporting that no summary exists.
  await tab('Context').click(); await settled()
  // Hermes sets no cap in the fixture profile, so the preview starts at its largest.
  assert.equal((await page.getByRole('combobox', { name: 'Token budget' }).innerText()).trim(), '32,000 tokens')
  assert.equal(await page.evaluate(() => { const box = document.querySelector('[aria-label="Token budget"]'); return box.scrollWidth <= box.clientWidth }), true, 'Budget label must fit its control')
  await page.getByRole('combobox', { name: 'Token budget' }).click()
  await page.getByRole('option', { name: /^2,048 tokens/ }).click()
  await page.getByText('Honcho has a summary, but it doesn’t fit this budget.', { exact: false }).waitFor()
  await page.getByRole('button', { name: 'Try 4,096 tokens', exact: true }).waitFor()
  await capture('context-summary-budget.png')
  await checkAccessibility('context-summary-budget')

  // Honcho 3.3 custom instructions, beside the summary and peer card.
  await tab('Memory').click(); await settled()
  await page.setViewportSize({ width: 1200, height: 1500 })
  await page.getByRole('heading', { name: 'Custom instructions', exact: true }).waitFor()
  assert.equal(await page.getByText('Write about demo-user in plain English.', { exact: false }).count(), 1, 'Shared text renders once')
  await page.locator('aside').first().screenshot({ path: join(output, 'instructions.png'), animations: 'disabled' })
  captures.push({ file: 'instructions.png', element: 'aside' })
  await checkAccessibility('instructions')
  await page.setViewportSize({ width: 1200, height: 800 })

  // Ask names the instructions its answer will follow.
  await tab('Ask').click(); await settled()
  await page.getByText('Answers in this session follow custom instructions.', { exact: true }).waitFor()
  await page.getByRole('button', { name: 'Show', exact: true }).click()
  await page.getByText('Answer in two or three sentences', { exact: false }).waitFor()
  await capture('ask-instructions.png')
  await checkAccessibility('ask-instructions')
  assert.equal(await page.evaluate(() => window.demoCalls.some(call => call.path.startsWith('/ask'))), false, 'Showing instructions must not ask')
  await tab('Messages').click(); await settled()
  await page.getByRole('textbox', { name: 'Search messages', exact: true }).fill('routes')
  await page.getByRole('textbox', { name: 'Search messages', exact: true }).press('Enter')
  await page.getByText('Results for “routes”').waitFor()
  await capture('search.png')

  await page.getByRole('button', { name: 'Add to session', exact: true }).click()
  await page.getByRole('textbox', { name: 'Text to add to the current Honcho session' }).fill('Synthetic source note: coastal routes should include tide reminders, a wind layer, and practical rest stops.')
  await capture('add-to-session.png')
  await checkAccessibility('add-to-session')
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  assert.equal(await page.evaluate(() => window.demoCalls.some(call => /upload/.test(call.path))), false)

  await tab('Ask').click()
  await page.getByRole('textbox', { name: 'Question for memory', exact: true }).fill('Which units and format should the route pages use?')
  assert.equal(await page.evaluate(() => window.demoCalls.filter(call => call.path.startsWith('/ask')).length), 0)
  await page.getByRole('button', { name: 'Ask memory', exact: true }).click()
  await page.getByText('Use kilometers. Keep each route overview short', { exact: false }).waitFor()
  assert.equal(await page.evaluate(() => window.demoCalls.filter(call => call.path.startsWith('/ask')).length), 1)
  await capture('ask-memory.png')
  await checkAccessibility('ask-memory')

  // Accessed records open in Memory's inspector.
  await page.getByRole('button', { name: /Wants each route to end/ }).click()
  await page.getByRole('heading', { name: 'Premises', exact: true }).waitFor()
  assert.equal(await page.getByRole('tab', { name: /^Memory\b/ }).getAttribute('aria-selected'), 'true')

  // Correct a selected conclusion. Cancelling sends nothing.
  await page.getByRole('button', { name: 'Add correction', exact: true }).click()
  await page.getByRole('textbox', { name: 'Corrective fact', exact: true }).fill('Each route ends with a packing checklist and a water-refill note.')
  await capture('correction.png')
  await checkAccessibility('correction')
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  assert.equal(await page.evaluate(() => window.demoCalls.some(call => call.path.startsWith('/correction'))), false, 'Cancellation must not prepare or write a correction')
  await page.getByRole('button', { name: 'Add correction', exact: true }).click()
  await page.getByRole('textbox', { name: 'Corrective fact', exact: true }).fill('Each route ends with a packing checklist and a water-refill note.')
  await page.getByRole('button', { name: 'Save correction', exact: true }).click()
  await page.waitForFunction(() => window.demoCalls.some(call => call.path.startsWith('/corrections')))
  await page.getByText('Correction saved and verified').waitFor()
  assert.equal(await page.evaluate(() => window.demoCalls.filter(call => call.path.startsWith('/corrections')).length), 1)

  // Light-theme captures and accessibility checks.
  await page.goto(`${origin}/?theme=light`); await ready(); await settled(); await capture('memory-light.png')
  await checkAccessibility('memory-light')
  await page.getByRole('button', { name: /Morning-length routes/ }).click()
  await page.getByRole('heading', { name: 'Premises', exact: true }).waitFor(); await settled()
  await capture('provenance-light.png')
  await checkAccessibility('provenance-light')
  await page.getByRole('button', { name: 'Add correction', exact: true }).click()
  await page.getByRole('textbox', { name: 'Corrective fact', exact: true }).fill('Each route ends with a packing checklist and a water-refill note.')
  await capture('correction-light.png')
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  await page.getByRole('button', { name: 'Close conclusion' }).click()
  await tab('Ask').click()
  await page.getByRole('textbox', { name: 'Question for memory', exact: true }).fill('Which units and format should the route pages use?')
  await page.getByRole('button', { name: 'Ask memory', exact: true }).click()
  await page.getByText('Use kilometers. Keep each route overview short', { exact: false }).waitFor()
  await capture('ask-light.png')
  await checkAccessibility('ask-light')
  await tab('Messages').click(); await settled()
  await page.getByRole('textbox', { name: 'Search messages', exact: true }).fill('routes')
  await page.getByRole('textbox', { name: 'Search messages', exact: true }).press('Enter')
  await page.getByText('Results for “routes”').waitFor()
  await capture('search-light.png')
  await page.setViewportSize({ width: 1200, height: 1000 })
  await tab('Settings').click(); await settled()
  await page.getByRole('heading', { name: 'Learning from new messages', exact: true }).waitFor()
  await capture('settings-light.png')
  await checkAccessibility('settings-light')
  await page.setViewportSize({ width: 1200, height: 800 })
  await tab('Status').click(); await settled()
  await capture('status-light.png')
  await checkAccessibility('status-light')
  assert.equal(await page.evaluate(() => window.demoCalls.some(call => /\/correction|upload|\/session-settings-/.test(call.path))), false, 'Light gallery pass must not write')

  await page.setViewportSize({ width: 1600, height: 1000 })
  await page.goto(origin); await ready(); await settled(); await capture('memory-wide.png')
  await page.setViewportSize({ width: 380, height: 1100 })
  await page.goto(`${origin}/?pane=1`); await ready(); await settled(); await capture('memory-pane.png')
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, 'Narrow pane must not overflow')
  await page.getByRole('button', { name: /^Custom instructions/ }).click()
  await page.getByRole('list', { name: 'Custom instructions by agent' }).waitFor()
  await capture('instructions-pane.png')
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, 'Narrow instructions must not overflow')
  await checkAccessibility('instructions-pane')
  await page.getByRole('button', { name: /^Custom instructions/ }).click()
  await page.getByRole('button', { name: /Morning-length routes/ }).click()
  await page.getByRole('button', { name: 'All conclusions' }).waitFor(); await settled()
  await capture('memory-pane-detail.png')
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, 'Narrow inspector must not overflow')
  await page.setViewportSize({ width: 380, height: 1700 })
  await page.goto(`${origin}/?pane=1`); await ready(); await settled()
  await page.getByRole('button', { name: /^Section:/ }).click()
  await page.getByRole('menuitem', { name: /^Settings/ }).click()
  await page.getByRole('heading', { name: 'Peers in this session', exact: true }).waitFor(); await settled()
  await page.getByRole('list', { name: 'Settings for demo-assistant', exact: true }).getByRole('group', { name: 'Build a view of others', exact: true }).getByRole('button', { name: 'Off', exact: true }).click()
  await page.getByRole('heading', { name: 'Review changes', exact: true }).waitFor()
  await capture('settings-pane.png')
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, 'Narrow settings must not overflow')
  await checkAccessibility('settings-pane')
  await page.getByRole('button', { name: 'Discard', exact: true }).click()
  assert.equal(await page.getByRole('heading', { name: 'Review changes', exact: true }).count(), 0)
  assert.equal(await page.evaluate(() => window.demoCalls.some(call => call.path.startsWith('/session-settings-'))), false, 'Discard must not write')
  await page.setViewportSize({ width: 380, height: 1100 })
  await page.goto(`${origin}/?pane=1&theme=light`); await ready(); await settled(); await capture('memory-narrow-light.png')
  await checkAccessibility('memory-narrow-light')
  await page.getByRole('button', { name: /Morning-length routes/ }).click()
  await page.getByRole('button', { name: 'All conclusions' }).waitFor(); await settled()
  await capture('memory-pane-detail-light.png')
  await page.setViewportSize({ width: 1200, height: 800 })

  await page.goto(`${origin}/?scenario=unsupported`); await ready(); await settled()
  assert.equal(await page.getByText('Custom instructions').count(), 0, 'Servers before 3.3.0 show no instructions')
  await tab('Ask').click()
  await capture('unsupported.png')
  assert.equal(await page.evaluate(() => window.demoCalls.some(call => call.path.startsWith('/ask'))), false)
  assert.equal(await page.getByRole('button', { name: 'Ask memory', exact: true }).isDisabled(), true)
  await page.setViewportSize({ width: 1200, height: 1000 })
  await tab('Settings').click(); await settled()
  await page.getByText('Changing these needs Honcho 3.0.0 or later.', { exact: false }).waitFor()
  assert.equal(await page.getByRole('group', { name: 'Conclusions', exact: true }).getByRole('button', { name: 'Off', exact: true }).isDisabled(), true, 'Old servers lock the controls')
  await capture('settings-unsupported.png')
  await checkAccessibility('settings-unsupported')
  await page.setViewportSize({ width: 1200, height: 800 })

  await page.goto(`${origin}/?scenario=unknown-correction`); await ready(); await settled()
  await page.getByRole('button', { name: 'Add fact', exact: true }).click()
  await page.getByRole('textbox', { name: 'Corrective fact' }).fill('Synthetic corrective fact.')
  await page.getByRole('button', { name: 'Save correction', exact: true }).click()
  await page.getByText('Outcome unknown', { exact: true }).waitFor()
  assert.equal(await page.getByRole('button', { name: 'Save correction' }).isDisabled(), true)
  assert.equal(await page.evaluate(() => window.demoCalls.filter(c => c.path.startsWith('/corrections')).length), 1)
  await capture('unknown-correction.png')

  if (!skipFocusSteps) {
    // Block at the HTTP boundary, not with timing sleeps. A stale confirmation
    // must not dispatch a write after the focused conversation changes.
    await page.goto(origin); await ready(); await settled()
    await page.getByRole('button', { name: 'Add fact', exact: true }).click()
    await page.getByRole('textbox', { name: 'Corrective fact' }).fill('Synthetic stale fact.')
    await page.evaluate(() => { window.demoHolds['/correction-ticket'] = true })
    await page.getByRole('button', { name: 'Save correction' }).evaluate(button => { button.click(); button.click() })
    await page.waitForFunction(() => window.demoReleases['/correction-ticket'])
    await page.keyboard.press('Escape')
    assert.equal(await page.getByRole('dialog').count(), 1, 'Pending correction must not dismiss')
    assert.equal(await page.evaluate(() => window.demoCalls.filter(c => c.path.startsWith('/correction-ticket')).length), 1)
    await page.evaluate(() => { window.demoHost.state.focusedStoredSessionId.set('different-conversation') })
    await page.getByRole('dialog').waitFor({ state: 'detached' })
    await page.evaluate(() => window.demoReleases['/correction-ticket']())
    await page.getByRole('button', { name: 'Add fact', exact: true }).waitFor()
    assert.equal(await page.evaluate(() => window.demoCalls.some(c => c.path.startsWith('/corrections'))), false)

    await page.goto(origin); await ready(); await settled()
    await tab('Ask').click()
    await page.getByRole('textbox', { name: 'Question for memory' }).fill('Synthetic delayed question?')
    await page.evaluate(() => { window.demoHolds['/ask'] = true })
    await page.getByRole('button', { name: 'Ask memory', exact: true }).evaluate(button => { button.click(); button.click() })
    await page.waitForFunction(() => window.demoReleases['/ask'])
    assert.equal(await page.evaluate(() => window.demoCalls.filter(c => c.path.startsWith('/ask')).length), 1)
    await page.evaluate(() => window.demoHost.state.focusedStoredSessionId.set('another-conversation'))
    await page.waitForFunction(() => document.querySelector('textarea')?.value === '')
    await page.evaluate(() => window.demoReleases['/ask']())
    assert.equal(await page.getByText('Use kilometers. Keep each route overview short', { exact: false }).count(), 0, 'Old answers must not appear under new focus')
  }

  await page.goto(`${origin}/?scenario=cross-profile`); await ready(); await settled()
  assert.equal(await page.getByText('Owner unknown').count() + await page.getByText('Other connection').count(), 0, 'Another local profile must not be blocked')
  assert.equal(await page.evaluate(() => window.demoCalls.every(c => c.path.includes('profile=demo') && c.body?.profile === 'demo')), true, 'Reads must target the chat owner profile')
  await capture('cross-profile.png')

  // Hermes's Honcho provider 1.3.0: the user's own view and one session per
  // chat. Status shows only the settings this provider has.
  await page.goto(`${origin}/?scenario=provider-1.3`); await ready(); await settled()
  await page.getByText('demo-user’s own view', { exact: false }).first().waitFor()
  await tab('Status').click(); await settled()
  await page.getByText('Hermes chat · one session per chat', { exact: true }).waitFor()
  await page.getByText('demo-user’s own', { exact: true }).waitFor()
  assert.equal(await page.getByText('Recall mode', { exact: true }).count(), 0, 'Provider 1.3.0 has no recall mode')
  assert.equal(await page.getByText('Write frequency', { exact: true }).count(), 0, 'Provider 1.3.0 has no write frequency')
  await capture('status-provider-1.3.png')
  await checkAccessibility('status-provider-1.3')
  await tab('Context').click(); await settled()
  await page.getByText('This Honcho provider doesn’t add this context to Hermes chats.', { exact: false }).waitFor()
  await tab('Settings').click(); await settled()
  await page.getByText('sets the user and agent peers to learn only about themselves again', { exact: false }).waitFor()
  assert.equal(await page.getByText('Hermes recalls through this view.', { exact: false }).count(), 0, 'Provider 1.3.0 does not recall through the agent view')
  assert.equal(await page.evaluate(() => window.demoCalls.some(c => /\/ask|\/correction|\/upload|\/session-settings-/.test(c.path))), false, 'The provider 1.3.0 tour reads only')

  await page.goto(`${origin}/?scenario=draft`)
  await page.getByText('No Honcho session for this chat').waitFor()
  assert.equal(await page.getByText('Not saved yet').count(), 1)
  assert.equal(await page.getByRole('button', { name: 'Add to session', exact: true }).isDisabled(), true)
  assert.equal(await page.evaluate(() => window.demoCalls.every(c => c.path.startsWith('/snapshot'))), true, 'A draft must not fan out into section reads')
  await capture('draft.png')
  await checkAccessibility('draft')

  await page.goto(`${origin}/?scenario=disconnected`)
  await page.getByText('Synthetic disconnected backend', { exact: false }).first().waitFor()
  assert.equal(await page.getByRole('button', { name: 'Add to session', exact: true }).isDisabled(), true)
  await capture('disconnected.png')
  await checkAccessibility('disconnected')

  if (!skipFocusSteps) {
    await page.setViewportSize({ width: 360, height: 1200 })
    await page.goto(`${origin}/?pane=1&scenario=focus-handoff`); await ready()
    await page.getByRole('button', { name: 'Refresh', exact: true }).click()
    await page.waitForFunction(() => window.demoHost.state.focusedStoredSessionId.get() === 'primary-other')
    await page.getByRole('button', { name: /^Section:/ }).click()
    await page.getByRole('menuitem', { name: /^Messages/ }).click()
    await page.waitForFunction(() => window.demoCalls.some(c => c.path.startsWith('/messages')))
    assert.equal(await page.evaluate(() => window.demoCalls.every(c => c.body.stored_session_id === 'demo-conversation')), true, 'Pane and portalled menu must retain the inspected tile, not the host primary')
    await page.getByRole('button', { name: 'Open Honcho page' }).click()
    await page.waitForFunction(() => window.demoHost.state.focusedStoredSessionId.get() === null)
    await page.locator('#honcho-page-section').waitFor()
    await page.getByRole('button', { name: 'Refresh', exact: true }).click()
    await page.getByRole('button', { name: 'Add to session', exact: true }).click()
    await page.getByRole('textbox', { name: 'Text to add to the current Honcho session' }).fill('Synthetic focus retention check. Do not submit.')
    await page.getByRole('button', { name: 'Cancel', exact: true }).click()
    assert.equal(await page.evaluate(() => window.demoCalls.every(c => c.body.stored_session_id === 'demo-conversation')), true, 'Sidebar navigation and dialog must retain the inspected tile')
  }
  assert.deepEqual(accessibility.flatMap(result => result.violations), [], 'Accessibility violations')
  assert.deepEqual(errors, [], 'Browser runtime errors')
  assert.deepEqual(blocked, [], 'Unexpected external network requests')
  const report = {
    synthetic: true,
    host_commit: execFileSync('git', ['-C', hostRoot, 'rev-parse', 'HEAD'], { encoding: 'utf8' }).trim(),
    plugin_sha256: (await import('node:crypto')).createHash('sha256').update(pluginSource).digest('hex'),
    captures, accessibility, browser_errors: errors, external_requests: blocked, upload_requests: 0,
    exercised: ['landing does not reason or write', 'every section', 'conclusion search submits on Enter only', 'message search', 'premise inspection', 'explicit memory question', 'accessed record opens in the inspector', 'correction cancel without requests', 'confirmed synthetic correction', 'wide, pane, and inspector layouts in light and dark', 'unsupported capabilities', 'unknown write without retry', 'pending write dismissal and duplicate-submit guard', 'focus change suppresses stale answers and prevents confirmed write', 'another local profile reads in its owner profile', 'draft chat without a session', 'disconnected state', 'pane focus handoff retains inspected tile', 'portalled menu preserves inspection target', 'host sidebar navigation preserves inspection target without reading host markup', 'stored summary shown when the preview budget is too small', 'custom instructions on wide and pane layouts and under Ask', 'no instructions on servers before 3.3.0', 'session settings show each value and its source', 'changing a setting control writes nothing until Save', 'moving a control back removes it from the review', 'session settings save once on a double click and read back as verified', 'session settings on the narrow pane and in light theme', 'discarding settings changes writes nothing', 'settings locked on servers before 3.0.0', 'Honcho provider 1.3.0 status, context and settings notes', 'cited messages of an explicit conclusion'].filter(step => !(skipFocusSteps && FOCUS_STEPS.includes(step))),
    ...(skipFocusSteps ? { skipped: { steps: FOCUS_STEPS, reason: 'Left out with SCREENSHOT_SKIP_FOCUS_STEPS=1: on this host build, changing host focus right after an in-plugin click does not reach the plugin in the isolated harness, so these steps time out. They capture no images. Not yet diagnosed.', last_passed_host_commit: 'bf0203a794a07aac3ff764972ab9087baa4e4f4e' } } : {})
  }
  await writeFile(join(output, 'verification.json'), JSON.stringify(report, null, 2) + '\n')
  console.log(JSON.stringify(report, null, 2))
} finally {
  await browser?.close()
  if (server) await new Promise(resolve => server.close(resolve))
  await rm(work, { recursive: true, force: true })
}