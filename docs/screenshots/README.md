# Synthetic screenshot gallery

Every image renders the actual `desktop/plugin.js` using Hermes's real native
controls, shipped stylesheet and Nous light/dark theme, in the redesigned
("portal") shell that Hermes Desktop starts with. The plugin has no styling of
its own beyond Hermes's tokens and components, so it follows the classic shell
too when a user switches back. All profile names,
conversation text, metrics and responses are invented in
`tests/screenshots/fixtures.mjs`. The invented text uses Honcho's real formats
(markdown messages, summaries and answers, `format_as_markdown()`
representations, categorized peer cards), so the captures show how real memory
renders. No live account or Honcho service is connected.
The bar at the top of each capture labels this explicitly. These are isolated UI
captures, not screenshots of an activated plugin in a running Desktop/SSH session.

| Image | Purpose |
| --- | --- |
| [Memory, dark](memory-dark.png) | Landing view: newest conclusions and session context |
| [Memory, light](memory-light.png) | Light-theme landing view |
| [Memory, wide](memory-wide.png) | Full-width page |
| [Memory search](memory-search.png) | Semantic conclusion search |
| [Provenance](provenance.png) | Selected conclusion with premises and derived conclusions |
| [Provenance, light](provenance-light.png) | Light-theme inspector |
| [Cited messages](provenance-citations.png) | An explicit conclusion with the message it came from (Honcho 3.5+, SDK 2.8+) |
| [Ask](ask-memory.png) | New synthesis and the records Honcho read |
| [Messages](messages.png) | Saved messages |
| [Message search](search.png) | Scoped message search |
| [Context](context.png) | What Honcho would supply now |
| [Summary and budget](context-summary-budget.png) | A stored summary too large for the chosen preview budget |
| [Custom instructions](instructions.png) | Honcho 3.3+ instructions beside the summary and peer card |
| [Instructions, pane](instructions-pane.png) | The same in the docked pane |
| [Ask and instructions](ask-instructions.png) | The instructions an answer will follow |
| [Status](diagnostics.png) | Connection, profile, memory provider 1.2.0, mapping and queues |
| [Status, provider 1.3.0](status-provider-1.3.png) | One Honcho session per chat, the user's own view, and automatic recall |
| [Settings](settings.png) | What Honcho learns from the session, each value with its source |
| [Settings review](settings-review.png) | Two unsaved changes, the review list and the Save bar |
| [Settings saved](settings-saved.png) | Values read back after a verified save |
| [Settings, pane](settings-pane.png) | The same in the docked pane, with provider 1.2.0's Hermes recall note |
| [Settings, old server](settings-unsupported.png) | Read-only on Honcho before 3.0.0 |
| [Add to session](add-to-session.png) | Target confirmation, no write |
| [Correction](correction.png) | Additive correction confirmation |
| [Memory pane](memory-pane.png) | Docked pane, dark |
| [Pane inspector](memory-pane-detail.png) | Docked pane with a conclusion open |
| [Memory pane, light](memory-narrow-light.png) | Docked pane, light |
| [Draft chat](draft.png) | A chat with no Honcho session yet |
| [Another profile](cross-profile.png) | A chat from another local profile, read in its owner profile |
| [Unsupported](unsupported.png) | Honest SDK capability gaps |
| [Unknown correction](unknown-correction.png) | Ambiguous write with retry blocked |
| [Disconnected](disconnected.png) | Backend unavailable without fallback |

The light captures `ask-light.png`, `correction-light.png`, `search-light.png`,
`settings-light.png`, `status-light.png` and `memory-pane-detail-light.png`
cover the light theme.
The catalog art in [`docs/catalog`](../catalog) uses the dark captures.

## Reproduce

Use a prepared Hermes checkout with installed `esbuild`, `playwright`, React and
UI dependencies, a built `apps/desktop/dist`, and Playwright Chromium installed.
The harness also needs `axe-core`. If it is not in the host checkout, install
it only in a scratch directory and set `AXE_SOURCE` to its `axe.min.js` file.
No dependencies or builds are added to the shipped plugin.

```sh
HERMES_SOURCE=/path/to/hermes-agent SCREENSHOT_WORK_DIR=/path/to/scratch \
  [SCREENSHOT_SKIP_FOCUS_STEPS=1] node scripts/screenshots.mjs
HERMES_SOURCE=/path/to/hermes-agent node scripts/catalog-art.mjs
```

The harness binds an ephemeral loopback port, blocks external network requests,
uses a fixed fixture timestamp, waits for local fonts, captures at 2× scale,
then shuts down the browser/server and removes its temporary bundle. It
exercises every section, cancels document ingestion without uploading, and
tests corrections only through the synthetic in-memory transport. It also
checks focus-switch races, host navigation, cross-profile routing, drafts,
unknown outcomes, disabled capabilities, and axe accessibility.
`SCREENSHOT_OUTPUT_DIR` can redirect captures to scratch. `verification.json`
records dimensions, the tested host commit, the plugin SHA-256 and
runtime/network checks. OS font rendering may vary.

The current gallery (0.7.0) was captured against host `2e0157dd93` with
`SCREENSHOT_SKIP_FOCUS_STEPS=1`: 38 images and 25 axe checks with no
violations, browser errors or outside requests. On this host, as on
`2bd378ed1b` for 0.6.0, the three steps that change host focus right after an
in-plugin click (stale correction, delayed question, pane focus handoff) time
out in this isolated harness. They capture no images, and `verification.json`
lists them under `skipped`. They last passed against host `bf0203a794`.

The fixtures answer the way the 0.7.0 backend does: Honcho provider 1.2.0 on a
Honcho 3.8 server read through SDK 2.11, with cited messages on explicit
conclusions. The `provider-1.3` scenario switches the same data to provider
1.3.0. The page always renders the portal shell unless `?shell=classic` is in
its URL. Newer hosts link almost no stylesheet from `index.html`, so the harness
loads every shipped one. It also stubs the host-only calls the theme seed block
and `@/i18n` make.

`catalog-art.mjs` composes the 2:1 banner and the six gallery images from these
captures and the generated drawings in [`docs/catalog/art`](../catalog/art/README.md).
It loads Mondwest and Neuebit from the host checkout's `@nous-research/ui`
package (MIT) and JetBrains Mono from the built Desktop assets at render time,
and copies none of them here. The banner holds no UI and was not rebuilt for
0.7.0. The six gallery plates were, from the captures above.

Review regenerated images visually before publishing. Do not replace these
fixtures with exports, screenshots, paths or IDs from a real profile.