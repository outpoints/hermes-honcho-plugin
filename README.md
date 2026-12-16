# Honcho Memory for Hermes

![Honcho Memory](docs/catalog/banner.png)

A Hermes Desktop plugin for the [Honcho](https://honcho.dev) memory behind the
chat you are looking at. Read what Honcho concluded, see where each conclusion
came from, search what was said, ask a question, and correct memory that is
wrong, without leaving the conversation.

This is an independent community plugin. It is not affiliated with, or
endorsed by, Nous Research or Plastic Labs.

It opens as a page from the sidebar (**Honcho**) and as a **Honcho Memory**
pane docked beside the chat. A status-bar item shows whether Honcho is
reachable and whether background reasoning is still running.

![Memory section with synthetic demonstration data](docs/screenshots/memory-dark.png)

## What it shows

- **Memory**: the session's conclusions, newest first, with semantic search and
  a switch between this session and all sessions. Select a conclusion to see its
  premises, what was derived from it, and where it was recorded. On Honcho 3.5
  or newer it also shows the messages an explicit conclusion came from. Beside
  them are the stored session summary, the peer card, and on Honcho 3.3 or
  newer, the custom instructions Honcho follows for this session.
- **Ask**: asks Honcho a question about the user, scoped to this session or all
  sessions, at the reasoning effort you choose. On supported servers it lists the
  records Honcho read. Reading a record is not proof that it supports the answer.
  On Honcho 3.3 or newer it also names the custom instructions the answer follows.
- **Messages**: saved messages for the session, grouped by day and rendered as
  they appear in chat, plus Honcho search across the session, the user, the
  whole workspace, or a named Honcho scope.
- **Context**: what Honcho would supply right now at a token budget you pick:
  the session summary, what Honcho knows in this session and across sessions,
  the peer card, and the recent messages. The budget starts at the cap Hermes
  uses, or at the largest preview when Hermes sets none. If the stored summary
  doesn't fit the budget, it says so. This is a fresh build, not a record of
  what an earlier reply received. Honcho provider 1.3.0 and newer don't add
  this context to chats, and the tab says so.
- **Settings**: what Honcho learns from new messages in this session. Each
  setting shows its value and where that value comes from: this session, the
  workspace, or the server default. See [Session settings](#session-settings).
- **Status**: the connection, profile, Honcho session and how it was mapped,
  the memory provider and its settings, and background-reasoning queues for
  this chat.

With Honcho provider 1.2.0 and older, a Honcho session can span several Hermes
chats, for example when sessions are mapped per repository. Provider 1.3.0 uses
one per chat. The header shows the connection, profile, Honcho session, and
peer, so it is always clear whose memory you are reading.

The plugin is built only from Hermes's own components and theme tokens, so it
matches whichever Desktop shell you use: the redesigned one Desktop starts with
(shown in the screenshots), or classic.

## Honcho provider versions

Each profile runs its own copy of Hermes's Honcho memory provider, and the
plugin follows whichever one the profile has:

| | Provider 1.2.0 and older | Provider 1.3.0 and newer |
| --- | --- | --- |
| Honcho session | Chosen by `sessionStrategy` (per directory, per repository, per chat, or global) and the `sessions` map | One per Hermes chat, named from its session ID |
| Memory shown | The agent peer's view of the user | The user's own view (every peer learns only about itself) |
| Status shows | Session strategy, recall mode, write frequency, save messages | Automatic recall, its reasoning level and how often it runs |

**Add fact** and **Add correction** write to the same view Memory shows.
Provider 1.3.0 leaves conclusions the agent peer drew earlier in place, but
Hermes no longer reads them, so Memory doesn't list them either. The same
goes for sessions: a chat saved before the upgrade has its messages in the
older session, so the plugin shows it as not saved in Honcho.

## Session settings

Honcho can stop learning from one session without touching the rest of the
workspace. The **Settings** tab changes these for the focused chat's Honcho
session:

- **Conclusions**, **Summaries**, **Dreams**, and **Peer card updates**, each set
  to Inherit, On, or Off. Inherit uses the workspace's setting, then the
  server's default. With conclusions off, Honcho also skips dreams and peer card
  updates for the session.
- For each peer in the session: whether Honcho learns from that peer's
  messages, and whether the peer builds its own view of the others. With
  provider 1.2.0 and older, Hermes recalls through its own peer's view. If you
  turn that view off, Hermes reads the user's own memory for the session the
  next time it opens it. Provider 1.3.0 and newer set the user and agent peers
  to learn only about themselves each time Hermes opens the chat, so changes to
  those two peers last until then.

Changes are listed for review and saved together. The plugin checks that
nothing changed since you opened the tab, writes each change once, and reads
every value back before saying it saved.

What these settings don't do:

- They apply to messages saved after the change. Memory Honcho already has
  stays, and other sessions can still recall it. Work already queued for the
  session keeps the settings it was queued with.
- They apply to the whole Honcho session, so every Hermes chat mapped to it.
- Dreams combine conclusions from every session. A dream started from another
  session can still use this session's conclusions.

Changing them needs Honcho 3.0.0 or newer. On older servers, or when the
plugin can't confirm the server's version, they are shown read-only.

## Changing memory

Three actions write to Honcho. Each asks you to confirm the exact target first.

- **Add fact** and **Add correction** add one explicit conclusion about the
  user, attributed to the current Honcho session and recorded in the view the
  profile's provider recalls from (see
  [Honcho provider versions](#honcho-provider-versions)). Nothing is deleted or
  overwritten, and derived memory may take a while to catch up. The plugin reads
  the saved text back before reporting success.
- **Add to session** sends pasted text or a PDF, JSON, or text file into the
  current session. Honcho may split it into several messages, and each one is
  read back by ID.
- **Save** in Settings changes what Honcho learns from the session. See
  [Session settings](#session-settings).

If a response is lost, the outcome is reported as unknown and the action is not
retried. Check Memory, Messages, or Settings before trying again.

## Profiles and connections

The plugin follows the chat in focus. With the sidebar showing every profile, a
chat from another profile on the same connection is read in that profile, using
that profile's own Honcho configuration. A chat that lives on a different
connection than the active one, or whose owner Hermes cannot determine, is
shown as blocked with the reason. It is never read through another profile.

Remote SSH and gateway connections work the same way when the plugin's backend
is installed on the remote profile. See [Windows and SSH testing](docs/windows-ssh-testing.md).

## Requirements

- Hermes 0.21.4 or newer, with Hermes Desktop.
- The Honcho memory provider installed and configured in each profile you want
  to inspect:

  ```sh
  hermes plugins install honcho
  hermes memory setup honcho
  ```

- Hermes's Honcho memory provider 1.2.0 or 1.3.0 (see
  [Honcho provider versions](#honcho-provider-versions)).
- A Honcho 3 server. Read-only live checks have passed against 3.2.0, 3.3.0,
  3.4.1, 3.5.0 and 3.8.0. Changing session settings needs 3.0.0 or newer.
- The Python `honcho-ai` SDK that the provider installs. The plugin is tested
  with every release from 2.2.0 to 2.11.0. Premises, derived conclusions, and
  the records list in Ask need SDK 2.5 and a Honcho 3.2 or newer server.
  Custom instructions need a Honcho 3.3 or newer server and work with every
  tested SDK. Cited messages need SDK 2.8 and a Honcho 3.5 or newer server.
  Features the selected server does not support are shown as unavailable, not
  as empty.

## Install

```sh
hermes plugins install outpoints/hermes-honcho-plugin --enable
```

The page and pane are added once, on the machine running Hermes Desktop. The
backend must be installed and enabled in every profile you want to read,
including profiles on remote hosts:

```sh
hermes -p <profile> plugins install outpoints/hermes-honcho-plugin --enable
```

Restart Hermes after installing so each profile's backend loads the plugin. If
**Honcho** does not appear in the sidebar, turn it on in **Settings → Plugins**.

## What it reads and sends

- Requests go only to the Honcho server each profile is already configured to
  use, through that profile's Honcho provider. The plugin has no telemetry and
  makes no other network calls.
- It reads the focused chat's title and working directory from that profile's
  Hermes session database, read-only, to find the Honcho session. It also
  reads the version line of the profile's Honcho provider `plugin.yaml`, which
  holds no credentials.
- Opening an explicit conclusion reads up to ten messages it cites, from the
  conclusion's own Honcho session (Honcho 3.5 or newer).
- It never reads, returns, or stores Honcho credentials. Hermes resolves them.
- Reads never create Honcho workspaces, sessions, peers, or scopes.
- **Ask** starts a reasoning call on your Honcho server, which may use credits.
  Nothing runs until you ask.
- Writes happen only through the three confirmed actions above.

## Limits

- Honcho's default upload limit is 5 MiB. Self-hosted servers can set another
  value, and the server makes the final call. The plugin adds no limit of its own.
- Hermes cannot forward file uploads to OAuth-protected remote gateways yet.
  Uploads to those fail with an error instead of going anywhere else.
- Confirmation tickets live in the backend process for two minutes. Restarting
  Hermes in between means confirming again.
- Honcho 3.4's named-scope API keys are not supported. Honcho rejects them on
  the workspace list the plugin reads first, and on the session context options
  it uses.
- Honcho's experimental features (auto workspaces, ingest, the conclusion
  graph) are left out on purpose until Honcho marks them stable. Dream history
  (Honcho 3.6) is not shown yet.
- From Honcho 3.6, a list past the server's count limit (100,000 by default)
  reports a lower bound, shown as `100,000+`. From 3.8, estimated totals show
  as `≈`.
- Message searches stop after 15 seconds and are never repeated. Honcho 3.7
  also stops a search at its own time limit and the plugin says so.
- Exact per-reply recall, service-wide queue metrics, and fleet administration
  are out of scope.

## Troubleshooting

| What you see | What to do |
| --- | --- |
| Can't reach the Honcho plugin | Enable `hermes-honcho-plugin` in that profile and restart Hermes. |
| Honcho isn't set up for this profile | Run `hermes -p <profile> memory setup honcho`. |
| No Honcho session for this chat | The chat is a new draft. Send a message, or open a saved chat. |
| This chat isn't in Honcho yet | Hermes saves the session after the first message. |
| This chat is on another connection | Switch Hermes to that connection to read it. |
| Partial | One Honcho read failed. Status lists which one. The rest still updates. |

## Development

The Desktop file `desktop/plugin.js` is plain ESM that Hermes loads without a
build step. The backend is `dashboard/plugin_api.py`, a FastAPI router that uses
the installed Honcho provider and SDK.

```sh
./scripts/check.sh                 # JavaScript and Python tests
hermes plugins validate . --json
hermes plugins doctor --ci .
```

These need a Hermes source checkout with Desktop built
(`HERMES_SOURCE=/path/to/hermes-agent`):

```sh
node scripts/check-ui-surface.mjs   # SDK imports and shipped CSS classes exist in the host
node scripts/check-host.mjs         # real host REST bridge and profile routing, offline
node scripts/screenshots.mjs        # synthetic-data screenshots and accessibility checks
node scripts/catalog-art.mjs        # catalog banner and gallery
```

`check-host.mjs` and `screenshots.mjs` also need `SCREENSHOT_WORK_DIR` set to a
scratch directory. Every screenshot uses invented demonstration data.

More detail: [architecture](docs/architecture.md),
[compatibility](docs/compatibility.md),
[release verification](docs/release-readiness.md),
[screenshots](docs/screenshots/README.md),
[catalog submission](docs/catalogue.md).

## Affiliation and trademarks

Honcho Memory for Hermes is an independent, community-made project. It is not
affiliated with, endorsed by, sponsored by or supported by Nous Research or
Plastic Labs.

"Hermes", "Hermes Agent", "Nous Research" and the Nous Girl character are
trademarks or brand assets of Nous Research. "Honcho" is a product of Plastic
Labs. These names appear here only to say what the plugin works with.

The catalog images show new, AI-generated drawings of the Nous Girl, made with
her MIT-licensed mark from hermes-agent as a reference. The prompts and the
license notice are in [docs/catalog/art](docs/catalog/art/README.md).

## License

GPL-3.0. See [LICENSE](LICENSE). It grants no rights to the names or marks
above.
