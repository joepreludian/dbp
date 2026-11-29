# Changelog

All notable changes to Beautiful Prompter are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.7.0] - 2026-11-29

### Added
- A `SessionStart` hook (`bp hook`). When a session starts and after
  `/clear` it shows `Say "open bp" to write your prompt in Beautiful
  Prompter.`, and it tells Claude to offer BP after writing a document.
- `bp auto-show [on|off]`: say "always" to the offer and documents open in
  BP without asking, on that machine, until you say to stop. The setting is
  kept in `~/.local/state/beautiful-prompter/settings.json`.
- The show page has Preview and Raw tabs, a Copy raw button (with a fallback
  for plain-http addresses) and a Download button.

### Changed
- The skill offers BP in one line after a document and never waits for an
  answer. With auto-show on it opens the document itself, and a newer
  document replaces a page it opened that is still waiting.
- The show page's file path is a fixed line under the tabs.

## [0.6.0] - 2026-11-29

Upgrading from 0.5.1: prompts saved by 0.5.1 stay in the browser's storage
and are not shown by this version. Send or copy them before updating.

### Changed
- Unsent prompts are saved by the bp process to files in
  `~/.local/state/beautiful-prompter/drafts` (under `XDG_STATE_HOME` when
  set) instead of the browser's storage. The list no longer depends on the
  browser, the host name in the address bar or a fixed port: there is one
  per machine and user.
- A new BP opens on the Unsent list when there is a prompt to pick up, and
  the list has a "New prompt" button.
- A prompt whose tab was closed can be picked from another BP at once, even
  while its bp process is still waiting.

### Removed
- `--store-port` is now a usage error and `BP_STORE_PORT` is ignored.
- The store page, its port 27182 and the key file
  `~/.local/state/beautiful-prompter/store.key`, which can be deleted.

### Fixed
- bp no longer sits for many seconds before printing its URL on machines that
  are slow to look up the name of the listening address, such as GitHub's
  macOS runners.
- An answer that ends in half an emoji (a lone surrogate) no longer crashes
  bp; the broken character is written as `?`.
- A Send that reaches bp just as its timeout or a signal ends the wait is
  refused, instead of being told "sent" while bp exits without the answer.

## [0.5.1] - 2026-11-28

### Added
- Write mode saves the prompt in the browser on every keystroke and brings it
  back when the same page is reopened.
- An "Unsent" tab lists prompts that were written on this machine and never
  sent, with where and when each was written and its size. A row loads the
  prompt; each can be deleted after a confirm.
- `--store-port` / `BP_STORE_PORT` (default 27182): the port of the store
  page that every bp on a machine shares, so that their pages see one list.
  Each run still serves its own page from its own port.

### Changed
- Cancel keeps the text: it shows up under Unsent the next time.
- The header context and each unsent prompt record the machine's host name.
- CI names each test as it runs, fails a test stuck for two minutes and stops
  the test step after six.

## [0.4.0] - 2026-11-21

### Changed
- Show mode puts the document and the answer in two centered boxes on the
  page background, matching the write screen; the header pill truncates
  long file names.

### Added
- The footer and the sent/cancelled screens show the Beautiful Prompter
  version.

## [0.3.0] - 2026-11-21

### Changed
- Write mode is one centered markdown editor with Write and Preview tabs
  instead of a side-by-side editor and live preview.

### Added
- The header shows the folder, git repository (from `origin`) and branch the
  process was started in; outside a repository only the folder is shown.

## [0.2.0] - 2026-11-20

### Added
- Installable as a Claude Code plugin from GitHub: `.claude-plugin/marketplace.json`
  with install instructions in the README.
- GPLv3 license.
- CI workflow: tests on Linux and macOS, Python 3.10 and 3.14, with a check
  that the committed `bin/bp.pyz` matches the source.
- Release workflow: a `v*` tag publishes a GitHub Release with `bp.pyz`,
  `SHA256SUMS` and this changelog's section as notes.
- `scripts/release.sh X.Y.Z` to bump, rebuild, test, commit and tag.
- The skill offers show mode right after producing a document, documents exit
  code 130, notes that the tool opens a browser tab itself, and uses absolute
  paths in its examples.

### Changed
- `bin/bp.pyz` is built deterministically (sorted entries, fixed timestamps
  and modes, stored compression), so rebuilds are byte-identical.
- Show mode's meta line shows the file path as given, not just its name.
- A fixed `BP_PORT` can be reused immediately after a run exits.
- The answer box in show mode is vertically resizable.

### Fixed
- `--port` outside 0..65535 is a usage error (exit 2) instead of a traceback.
- The "already answered" error no longer suggests retrying.
- Send and Cancel share one in-flight flag, so neither can race the other.

## [0.1.1] - 2026-11-20

### Fixed
- An unwritable `--output` path no longer loses the answer or exits as a
  cancel: the directory is created up front and stdout is written first.
- A missing markdown renderer shows a message and falls back to plain text
  instead of a dead page.
- The theme choice is remembered in a cookie, so it survives the per-run port.
- Browser auto-open runs in a thread and cannot block the process.
- Oversized or missing `Content-Length` is rejected before the body is read;
  stalled clients are dropped after 30 seconds.
- The Python 3.10 floor is stated and checked at startup.

## [0.1.0] - 2026-11-20

### Added
- `bp write`: a markdown editor with live preview that returns the composed
  prompt to the agent.
- `bp show FILE`: renders a markdown file with an answer box below it and
  returns the answer.
- One process per call, token-gated local HTTP server, exit codes 0/1/2/124/130,
  atomic `--output` file, `BP_BIND` / `BP_URL_HOST` / `BP_PORT` for remote
  browsers.
- Paper (light) and Ink (dark) themes with a toggle.
- The `beautiful-prompter` Claude Code skill and the single-file `bin/bp.pyz`.
