# Honcho compatibility verification

## 0.7.0: Honcho provider 1.3.0, Honcho 3.5.0 through 3.8.0, SDK 2.8.0 through 2.11.0

### Hermes's Honcho provider 1.3.0 (issue #2)

Provider 1.3.0 (plastic-labs/honcho `b36280b`, `hermes-plugin-honcho/`)
migrates `honcho.json` to schema 2. Its `HonchoClientConfig` has no
`session_strategy`, `sessions`, `recall_mode`, `write_frequency`,
`save_messages`, `context_tokens` or observation flags, and
`resolve_session_name()` takes only `session_id`. The 0.6.0 backend read those
attributes and passed `cwd` and title keywords, so every view failed with
`'HonchoClientConfig' object has no attribute 'session_strategy'` before any
request reached Honcho.

The backend now detects the provider generation from the config object
(`_provider_maps_per_chat` in `dashboard/plugin_api.py`), never from a version
string, because each profile runs its own provider copy:

| | 1.2.0 and older | 1.3.0 and newer |
| --- | --- | --- |
| Session name | `resolve_session_name(cwd, title, title source, session id, gateway key)` | `resolve_session_name(session_id)`. Drafts have none. |
| Arguments sent | Filtered to the resolver's signature | Same |
| Memory relationship | AI peer about the user, or the user's own view when `ai_observe_others` is off | The user's own view. Every peer joins sessions observing only itself (`observe_self()` in `session_peers.py`). |
| Status settings | Strategy, recall mode, write frequency, save messages | `auto_recall`, `dialectic_reasoning_level`, `dialectic_cadence` |
| Context the provider injects | `session.context()` up to `contextTokens` | None. The profile card at session start and the chat answer each turn. |

The relationship applies everywhere memory is read or written: the snapshot's
conclusion count, Memory, conclusion search and detail, Ask (the observer's
`chat()` with `target` equal to the observer is the same as no target, per
`src/routers/peers.py`), corrections, and Context (no `peer_perspective`,
which Honcho reads as the target's own view). Provider 1.3.0 also resets both
peers' session flags to observe only themselves each time it opens a chat, so
the Settings tab says observation changes to those peers last until then.

The snapshot reports `provider_version` from the provider's `plugin.yaml`,
which holds no credentials. Settings a provider lacks are `null`, and the UI
hides those rows.

### Honcho 3.5.0 to 3.8.0

| Honcho change | Plugin impact |
| --- | --- |
| Workspace configuration replaced on update (3.5, #1458) | None. The plugin writes session configuration only, and `update_session` still merges at 3.8.0. |
| `Conclusion.source_message_ids`, message citations (3.5, #935) | The conclusion inspector reads the cited messages of an explicit conclusion, up to ten, through the non-creating message route in its session. Gated on SDK 2.8+ and on the `/openapi.json` `Conclusion` model, then on version 3.5.0. |
| `Session.scopes`, `Scope.session_count`, bulk scope removal (3.5) | None. The plugin sends neither `include_*` flag. SDK 2.2 to 2.11 read records carrying the fields. |
| Tombstone columns (3.5, 3.6) | None. Honcho filters them server-side. |
| List totals capped at `PAGINATION_COUNT_LIMIT` (3.6, #1500) | Totals carry `total_kind`. Older servers past 100,000 are reported as `at_least` and shown as `100,000+`. |
| Representation History (3.6, #1542) | Not shown. No plugin view matches it yet. |
| Multi-tenancy, primary keys, queue claim triggers (3.6) | Server deployment only. |
| `DB_SEARCH_STATEMENT_TIMEOUT_MS`, 504 on slow searches (3.7, #1637) | Message search uses a request-local client with no retries and a 15-second timeout, so a slow search is never started twice and stops before the collector's 20-second limit. A 504 is explained. |
| `joined_at`, webhook event types, dream filters (3.7) | None. The plugin uses none of them. |
| Peer card writes clear recorded cards (3.7, #1590) | None. The plugin never writes peer cards. |
| `total_kind` and `next_cursor` on offset pages (3.8, #1619) | `total_kind` is read from SDK 2.11 pages, or from older SDK pages' raw response. The plugin pages by number, so `next_cursor` is unused. |
| `organizer` workspace configuration (3.8, experimental) | None. Top-level unknown keys pass every SDK's response models, and instructions read raw JSON. |
| Auto workspaces, ingest, conclusion graph, `GET /v3/experimental` (3.7, 3.8, experimental) | Left out on purpose until Honcho marks them stable. |

SDK 2.8.0 to 2.11.0 change no call the plugin makes. 2.8 adds
`source_message_ids`, `scopes` and `session_count`, 2.9 dreams, 2.10
`joined_at` and dream filters, and 2.11 `total_kind`, cursor pages and the
experimental ingest client. Their top-level response models ignore unknown
fields, as earlier SDKs do.

### Hermes 1.0 session store

`hermes_state.SessionDB` keeps only the methods the plugin guide lists. Setting
a title now records it as the user's, and `set_session_title_source` is gone.
The plugin's own read (`resolve_session_id`, `get_session`) is unchanged, and
the profile test seeds titles through the remaining API.

### Verification

- Python suite (150 tests) passes under real `honcho-ai` 2.2.0, 2.4.0, 2.5.0,
  2.5.1 (installed), 2.7.0, 2.8.0, 2.9.0, 2.10.0 and 2.11.0, each loaded as an
  isolated overlay through the managed Hermes launcher. JavaScript suite: 101
  tests.
- The profile suite runs against the real provider code for 1.1.0, 1.2.0,
  1.3.0 (plastic-labs/honcho `b36280b`) and 1.3.1 (`0be37c2`) through
  `HONCHO_PROVIDER_DIR`. With the 0.6.0 backend, the 1.3.0 run reproduces the
  issue's error. With 0.7.0 all pass, with no changes needed for 1.3.1.
- Fixtures cover 3.5 to 3.8 records (workspace `organizer` and `auto`, session
  `scopes`, scope `session_count`, conclusion `source_message_ids`, page
  `total_kind` and `next_cursor`), every total kind, a 504 search with the
  SDK's default retry policy (one request), cited messages on 3.8.0, 3.4.1, a
  main-branch schema and an unknown version, and one unreadable cited message.
- A fresh process ran every read collector against a live 3.8.0 server through
  the installed provider 1.2.0, once with SDK 2.5.1 and once with an SDK
  2.11.0 overlay. A transport guard allowed only GET and POST to list, search,
  query and representation routes, and blocked none. Every collector returned
  `connected` with no errors. With 2.11.0 the inspector read an explicit
  conclusion's cited message. With 2.5.1 citations were reported unavailable.
- The same run through provider 1.3.1 on the Hermes Agent app's bundled
  runtime (Hermes 1.0.5, SDK 2.11.0) returned `connected` from every
  collector, with per-chat sessions, the user's own view and cited messages.
  A chat saved before the upgrade reads `session_missing`: 1.3.1 names the
  session from the chat ID, and the chat's messages are in its older
  per-directory session.

## 0.6.0: session settings, Honcho 3.0.0 and newer

Settings are read on every Honcho 3 server. Writes are enabled from 3.0.0,
where the session's `deriver` section became `reasoning`. The behaviour they
rely on, verified in Honcho source at each tag:

| Behaviour | Since | Source |
| --- | --- | --- |
| Session configuration with `reasoning`, `summary`, `dream`, `peer_card` sections | 3.0.0 (`deriver` before) | `src/schemas`, `get_configuration()` |
| Session update merges top-level keys, replacing each section it is sent | 2.5.0 | `crud/session.py:update_session` |
| Session-peer update merges the fields it is sent | 2.5.0 | `crud/session.py:set_peer_config` |
| Adding an active peer again keeps its stored session settings | 2.5.0 | `_get_or_add_peers_to_session` |
| `dialectic` section and per-section `custom_instructions` | 3.3.0 | `src/schemas/configuration.py` |

Reads use the list endpoint as JSON, as `/instructions` does, so 3.3
configuration does not break SDK 2.5.1 and older. Writes use the SDK client's
own transport. Tested with SDK 2.2.0, 2.4.0, 2.5.0, 2.5.1, 2.6.0 and 2.7.0.
Live read-only check against 3.5.0.

## 0.5.0: Honcho 3.3.0 through 3.4.1, SDK 2.6.0 and 2.7.0

### Honcho 3.4.0 and 3.4.1

The parsed OpenAPI documents for 3.3.0 and 3.4.1 differ only in a required
`uid` on `Workspace`, `Session` and `Peer`, and a `scope_id` parameter on
`POST /v3/keys`. No path, request body or configuration schema changed, and
`resolve_custom_instructions()` is unchanged, so the plugin's resolution
still mirrors the server.

| Honcho change | Plugin impact |
| --- | --- |
| `uid` on workspaces, peers and sessions (#1394) | None. SDK 2.2.0 to 2.6.0 ignore the field and 2.7.0 stores it. The plugin addresses records by `id`, which is unchanged. |
| Named-scope API keys (#1341) | Not supported. Honcho rejects them on the workspace list the plugin reads first, and on the `peer_perspective` and `limit_to_session` context options. Hermes's Honcho provider has no scoped-key support either. |
| Filter wildcards inside `AND`/`OR`/`NOT` (#1433) | None. The plugin sends only flat `id` and `session_id` filters, and a top-level `{}` still matches every row. |
| No retries for rejected LLM requests, 422 for failed `response_format` (#1435, #1379) | None. Ask sends no `response_format` and the plugin never retries it. |
| Dreamer working memory, creation CloudEvents (#1378, #1360) | None. Both are server-side and off by default. |
| Queue indexes and `deletion_generation` migration (#1409) | Server deployment only. |

SDK 2.7.0 adds `uid` and fixes the async client across event loops. The plugin
uses the synchronous client.

### Honcho 3.3.0 and SDK 2.6.0

- **Older SDKs and 3.3 settings.** honcho-ai 2.5.1 and older reject
  `custom_instructions` inside `summary`, `dream` and `peer_card`. A workspace
  with one of those blocked every view in its profile, and a session with one
  blocked that session. Workspace and session lookups now fall back to the same
  list endpoint as JSON on that error. Top-level `custom_instructions` and the
  new `dialectic` section never broke parsing.
- **Stored summaries.** The Memory view showed "No summary yet" whenever the
  summary did not fit its 2,048-token preview, which with 3.3's summary caps is
  nearly always. It now reads the stored summaries directly. The Context tab
  starts at Hermes's `contextTokens` cap (or 32,000 when Hermes sets none) and
  says when a stored summary does not fit.
- **Custom instructions.** New `/instructions` endpoint and UI, shown only on
  servers that report 3.3.0 or newer.
- **SDK 2.6.0** adds configuration types only. No request changed.

### Verification

- Python suite (113 tests) passes under real `honcho-ai` 2.2.0, 2.4.0, 2.5.0,
  2.5.1, 2.6.0 and 2.7.0, each loaded as an isolated overlay through the
  managed Hermes launcher. Each run printed its version. Fixtures use 3.4
  records with `uid`, and one test repeats every read with 3.3 records without
  it. The 3.3 configuration test fails against the 0.4.1 backend with
  `2 validation errors for WorkspaceResponse`. JavaScript suite: 85 tests.
- The synthetic screenshot harness ran every flow with no accessibility
  violations, browser errors or outside requests, including the new
  instructions, summary-budget and pre-3.3 states.
- A fresh process ran every read collector (snapshot, messages, conclusions,
  context, search, activity, instructions, scopes and capabilities) against a
  live 3.4.1 server, read-only. All returned `connected` with no errors. The
  same collectors had passed against 3.3.0 earlier. That server has no custom
  instructions set, so the fallback and resolution are verified offline with
  the real SDKs, not live.

## 0.4.1 (2026-10-08)

- No backend change. The Python suite (94 tests) passes with the installed
  runtime. JavaScript suite: 78 tests.
- The new `MessageTextContent` import first ships in Hermes 0.21.4
  (v2026.9.21) and is absent in 0.21.3, so the `>=0.21.4` floor is unchanged.
- Rendering follows Honcho's text formats from Honcho source:
  `Representation.format_as_markdown()` (stamped explicit and deductive
  entries, labelled inductive and contradiction entries) and the older
  `EXPLICIT:` form, `CATEGORY: Key: value` peer cards, and `EvidenceMessageRef`
  message evidence, which carries no text.

## 0.4.0 (2026-10-07)

- Python suite (94 tests) passes under real `honcho-ai` 2.2.0, 2.4.0, 2.5.0 and
  2.5.1, each loaded as an isolated overlay through the managed Hermes launcher.
  Each run printed the overlay's version. JavaScript suite: 68 tests.
- Conclusions are listed newest first. Honcho's server orders conclusions by
  `created_at` descending by default, and `reverse=true` means oldest first
  (verified in Honcho 3.0.0 through 3.3.0 source). Messages are the opposite:
  oldest first by default. Earlier releases sent `reverse=true` for both, which
  showed the oldest conclusions first. A regression test now pins the order.
- Host API floor: every Desktop SDK import exists from Hermes 0.21.0
  (`scripts/check-ui-surface.mjs`). The backend's profile-scope helper ships in
  0.21.1, and its per-profile secret scope in 0.21.4. Cross-profile reads rely on
  that secret scope, so the catalog entry declares `requires_hermes: ">=0.21.4"`.
  This floor comes from source inspection of tagged releases, not from running
  each release.

## Earlier verification

Offline matrix refreshed for the memory workbench on 2026-09-29. The installed
SDK for that matrix was **`honcho-ai==2.2.0`**. Isolated overlays also pass with **2.4.0**,
**2.5.0**, and **2.5.1**. Do not modify Hermes, upgrade its SDK, or change its
dependency pins to install this plugin. Earlier live-read results are historical
verification from 2026-09-21. Neither those nor the debundled-provider checks
below exercise live questions or corrections.
The reference dashboard uses the separate TypeScript `@honcho-ai/sdk` package.

## Debundled provider verification (2026-10-04)

Current Hermes installs the `honcho` memory provider separately from this
workbench. All backend paths now resolve its client through Hermes's
`plugins.memory.import_provider_module("honcho", "client")` inside the routed
profile scope. Hosts without that resolver retain the legacy bundled import.
An installed resolver's failure never triggers a bundled fallback, and the
workbench does not cache a provider across requests or profiles.

- `./scripts/check.sh`: 93 Python and 58 JavaScript tests passed with the
  installed `honcho-ai==2.5.1` runtime.
- Regression tests cover snapshot, shared-read and workbench imports without
  the bundled package, legacy hosts, resolver failures and repeat resolution.
- Profile tests use the real installed provider in isolated fixture homes,
  retaining routing, credential-scope, concurrency and timeout coverage.
- A fresh process loaded the installed API companion and exercised snapshot,
  messages, conclusions, context, capabilities, activity and scopes against the
  configured self-hosted server. All seven returned HTTP 200 and `connected`.
  The probe permitted only read operations. All 34 outgoing requests returned
  HTTP 200. No reasoning calls, corrections or uploads were performed.

This verifies the installed files in a fresh process, not a hot reload of the
running Desktop backend. Restart Hermes Desktop after changing the Python API.

## Automated matrix

`./scripts/check.sh` runs JavaScript syntax/contract/render checks, backend unit
checks, profile isolation checks using real Hermes imports, and real-SDK HTTP
contract checks. The HTTP fixtures are synthetic, offline test data, not live
server responses.

| Python SDK | Existing reads and confirmed upload | Named scopes | Attribution fields |
| --- | --- | --- | --- |
| 2.2.0 | Supported | Explicitly unavailable | Null when absent in SDK |
| 2.4.0 | Supported | Paginated non-creating lookup | Null when absent in SDK |
| 2.5.0 | Supported | Exact non-creating `get_scope` | Parent IDs and derivation counts |
| 2.5.1 | Supported | Exact non-creating `get_scope` | Parent IDs and derivation counts |
| 2.6.0 | Supported | Exact non-creating `get_scope` | Parent IDs and derivation counts |
| 2.7.0 | Supported | Exact non-creating `get_scope` | Parent IDs and derivation counts |
| 2.8.0 to 2.11.0 | Supported | Exact non-creating `get_scope` | Parent IDs, derivation counts and cited message IDs |

The new workbench suite runs through each real SDK's HTTP layer:

| Operation | SDK 2.2 / 2.4 | SDK 2.5.0 / 2.5.1 |
| --- | --- | --- |
| Semantic conclusion search | Supported, relationship/session filters verified | Supported |
| Exact-record inspector | Supported | Supported |
| Parent/derived inspector | Explicitly unavailable | One level, up to ten per direction, server 3.2+ required |
| Session/across-session questions | Supported, explicit submit only | Supported |
| Accessed-record evidence | Explicitly unavailable | Requires `include_evidence` and verified server 3.2+ |
| Additive correction | Confirmed create plus exact readback | Confirmed create plus exact readback |

Each SDK run passes 88 Python tests. The frontend suite passes 45 JavaScript
tests. Server metadata is synthetic in this matrix. The backend checks the
selected runtime's methods/signatures and a bounded read-only OpenAPI version
probe for optional graph/evidence support. An unavailable version probe keeps
those controls unavailable rather than speculatively sending newer flags.

The suites include local multiplexed read and upload routing regressions.
The matrix tests cover:

- Workspace, session and peer discovery without get-or-create writes.
- Message pagination and conclusion observer/observed/session filters.
- Real summary, session-context, peer-context and conclusion model conversion.
- Absent cards and unavailable total context token counts.
- Session, peer, workspace and named-scope search transport boundaries.
- Missing workspaces/sessions, unavailable scope APIs, denied scope listing,
  missing scopes and upstream 503 responses without broadening recall.
- Explicit upload preparation followed by multipart upload and exact readback
  of every returned message ID. The synthetic upload creates two fixture messages.
- Rendering parent IDs as conclusions, not messages, and suppressing unavailable
  attribution and token totals instead of inventing values.
- Bounded parent/derived navigation, exact identity checks, and partial graph
  failures that preserve the original record.
- Explicit questions with no SDK retry, correct session/target, and optional
  evidence failures that preserve the answer.
- Single-use correction tickets, resolved-profile isolation, changed targets,
  expiry, exact created-content readback, and ambiguous writes without retry.
- Browser tests for pending-dismissal locks, duplicate clicks, focus changes,
  stale-answer suppression, unsupported capabilities, and unknown outcomes.

Plugin doctor passes runtime discovery, manifest parsing, import and registration.
`git diff --check` passes.

### Repeating without upgrading Hermes

Use the Python interpreter that runs the selected Hermes backend. Set
`HERMES_PYTHON` to that executable and `SDK_TARGET` to a new scratch directory.
Install only the desired SDK into the overlay:

```sh
uv pip install --python "$HERMES_PYTHON" --target "$SDK_TARGET" --no-deps 'honcho-ai==2.5.0'
PYTHONPATH="$SDK_TARGET${PYTHONPATH:+:$PYTHONPATH}" ./scripts/check.sh
```

Repeat with 2.4.0 in a different directory, then run `./scripts/check.sh` without
an overlay for the installed runtime. The overlay uses the interpreter's existing
dependencies. It verifies compatibility with that dependency set, not every
possible clean installation.

For a **managed Hermes launcher**, do not substitute a surviving legacy venv.
Its composed bootstrap can take precedence over `PYTHONPATH`. Install the SDK
with `uv pip install --target "$SDK_TARGET" --no-deps 'honcho-ai==2.5.0'`, then
insert the overlay after that bootstrap. From the repository root, with
`SDK_TARGET` exported:

```sh
python3 -c 'import json, subprocess, sys
command = json.loads(subprocess.check_output(["hermes", "--print-runtime-command"], text=True))
bootstrap, marker, _ = command[-1].rpartition("; runpy.run_module(")
if not marker: raise SystemExit("Unrecognized managed launcher. Inspect its runtime command first.")
command[-1] = bootstrap + "; import os, importlib.metadata; sys.path.insert(0, os.path.abspath(os.environ[\"SDK_TARGET\"])); print(\"honcho-ai\", importlib.metadata.version(\"honcho-ai\")); sys.argv=[\"unittest\",\"discover\",\"-s\",\"tests\"]; runpy.run_module(\"unittest\", run_name=\"__main__\")"
sys.exit(subprocess.call(command))'
```

The printed distribution version must match the intended overlay. This command
only changes the test subprocess, not the installed runtime or its dependencies.

## Historical live read-only verification (2026-09-21)

The configured server reported **3.2.0** through its OpenAPI metadata. A separate
process loaded SDK 2.5.0 from the overlay, entered the plugin's default-profile
worker scope, and exercised the checked-out adapter through Hermes's real config
and SDK client factory.

These collectors returned `connected` with no scoped errors:

- Snapshot
- Messages
- Conclusions
- Context
- Activity
- Scopes

The same live check with the installed SDK 2.2.0 returned connected for the first
five collectors. Scopes returned the expected `unsupported_sdk` state.

No live uploads, chat calls, graph traversal, scope changes, SDK upgrades,
backend restarts, or production migrations were performed. Live search and the
Desktop-to-backend transport were not exercised by this smoke check. Search and
upload behavior were verified through the offline real-SDK transport suite.
Only version/status metadata was emitted, not memory content or credentials.

The running Hermes backend may retain previously imported Python code. Restart
the affected backend separately when deploying these changes. Updating the
plugin alone does not install SDK 2.5.0 into local or remote Hermes runtimes.

## Scope and limits

### Local multiplexed Desktop routing

Some Desktop builds mark shared local backends `sharedPrimary`, but their
registry REST dispatcher adds a profile query only for `sharedRemote`.
The plugin explicitly supplies `?profile=<selected-profile>` for local
`ctx.rest()` requests, including upload-ticket creation and multipart upload.
For remote requests, the plugin obtains `targetProfile` from Hermes's public
`host.profileRoutes()` API and uses that same value in the URL and body
provenance. It never infers a target from an alias or opens its own tunnel.
The backend's profile mismatch, plugin enablement, and upload ownership guards
remain unchanged. No Hermes source patch or SDK upgrade is needed.

Read-only checks through the plugin's ASGI router, real Hermes profile scopes,
and installed SDK 2.2.0 returned connected snapshots for the default profile
and multiple named profiles. Saved-session reads succeeded where a mapped
Honcho session existed. An unsaved session returned `session_missing`, not a
routing failure. Named scopes returned `unsupported_sdk` where a session was available.
These probes did not write Honcho records and do not verify the running
Desktop renderer has reloaded the edited plugin. Reload desktop plugins in the
command palette if the installed symlink's file watcher has not picked it up.

### Feature boundaries

This compatibility work does not port every dashboard feature:

- Parent/derived navigation is one level at a time, not a full graph explorer.
  `source_ids` contains parent conclusion IDs, not message IDs.
- SDK 2.5 defaults an omitted `times_derived` to 1. A displayed count alone does
  not prove server 3.2 support.
- Named scope listing remains paginated and the current Desktop picker loads
  its first 100 scopes. The backend accepts later-page scope IDs and verifies
  them correctly. SDK 2.4 verification has a 100-page safety budget and reports
  incomplete lookup if exhausted.
- Questions concern the configured agent-to-user relationship, not arbitrary
  peer or workspace chat. Evidence lists records accessed, not guaranteed
  citations or a record of the current Hermes turn's injected prompt.
- Corrections add explicit facts. They do not edit/delete prior conclusions,
  forge derivation links, or promise immediate representation changes.
- Service-wide `/deriver/metrics` backlog and optional collector call traces are
  not the workspace/session aggregate queue API and are not implemented here.
- Existing remote transport limitations still apply, including Hermes's
  OAuth-gated multipart upload restriction.

## References

- [Honcho API and SDK changelog](https://honcho.dev/docs/changelog/introduction)
- [Reference dashboard validation](https://github.com/outpoints/honcho-dashboard/blob/main/docs/HONCHO_3_2_VALIDATION.md)
- [Reference dashboard provenance](https://github.com/outpoints/honcho-dashboard/blob/main/site/src/lib/honcho/provenance.ts)
- [Reference dashboard scope listing](https://github.com/outpoints/honcho-dashboard/blob/main/site/src/lib/honcho/scopeListing.ts)
- Installed Python distributions inspected directly: `honcho-ai` 2.2.0, 2.4.0,
  2.5.0 (`client.py`, `session.py`, `peer.py`, `conclusions.py`, `api_types.py`).
