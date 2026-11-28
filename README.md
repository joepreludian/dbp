# Beautiful Prompter

A Claude Code plugin with a tiny command-line tool, `bp`, that opens a local
web page, blocks until you answer, prints the answer and exits. Two modes:
`bp write` gives you a centered markdown editor with a Preview tab to compose a prompt;
`bp show FILE` renders a markdown file for review with an answer box below.
One process per call, standard library only, Python 3.10 or newer. The header
shows the folder, repository and branch the process was started in.

Say "open in bp" in Claude Code and the agent opens the editor for you. After
the agent writes a long document, it offers to show it there for review.

## Install

As a Claude Code plugin, from GitHub:

```
/plugin marketplace add joepreludian/dbp
/plugin install beautiful-prompter@joepreludian
```

To try a local checkout for one session without installing:

```
claude --plugin-dir /path/to/dbp
```

The plugin runs `bin/bp.pyz` with your `python3`. Nothing else to install.

## Usage

```
python3 bin/bp.pyz write [--output FILE] [--timeout SECONDS] [--no-open] [--title TEXT] [--store-port PORT]
python3 bin/bp.pyz show FILE [--output FILE] [--timeout SECONDS] [--no-open] [--title TEXT] [--store-port PORT]
```

The URL is printed on stderr. The answer goes to stdout, and to `--output`
when given. Exit codes: 0 answer, 1 cancelled, 2 usage error, 124 timeout,
130 interrupted.

### Unsent prompts

In write mode every keystroke is saved in your browser's `localStorage`.
Reopen BP and the text comes back. The Unsent tab lists prompts written on
this machine and never sent, with where and when each was written; a row
loads the prompt. Sending removes the stored prompt, cancelling keeps it, so
it shows up under Unsent the next time.

The list is per machine, and per host name in the address bar: `localhost`
and `127.0.0.1` are separate lists, each Lima VM is its own host name, and
nothing is shared across machines. Each run serves its page from its own
port; the list lives in a small store page that every bp on a machine
serves from one shared store port, so they all see one list: 27182 by
default, set with `--store-port` or `BP_STORE_PORT`. In write mode it must
differ from `--port`. Changing it starts a fresh list.

bp never stores prompt text; it only keeps a key at
`~/.local/state/beautiful-prompter/store.key` (under `XDG_STATE_HOME` when
set; directory mode 0700, file 0600). Only pages holding the key can use the
store, and bp gives it only to its own pages. If the key cannot be created,
the page says the prompt is not being saved, and bp still works.

Limits:

- A prompt open in another tab is listed but locked until that tab is
  closed, including a tab whose bp process has died.
- The browser may clear the storage: clearing site data does, and Safari
  does after seven days without a visit to that site.

### Remote browsers

When Claude Code runs on a machine other than the one with your browser (a
VM, a remote dev box), set `BP_BIND=0.0.0.0` and `BP_URL_HOST=<reachable host
or IP>` in that environment. `BP_PORT` fixes the port if your network setup
needs it. The store port must be reachable too, and every bp on one machine
should use the same `BP_BIND`. The skill never sets these itself; the
printed URL is already the one to open.

## Development

```
sudo apt-get install python3-pytest   # or: python3 -m pip install pytest
python3 -m pytest
bash scripts/build.sh                 # rebuilds bin/bp.pyz deterministically
```

CI runs the suite on Linux and macOS, Python 3.10 and 3.14, and fails if the
committed `bin/bp.pyz` does not match a fresh build.

The JS suites run with Node 20 or newer through pytest and are skipped
without it. Set `BP_BROWSER=/path/to/chromium` to enable the browser smoke
test (`tests/test_browser.py`).

## Releasing

1. Move the `[Unreleased]` entries in `CHANGELOG.md` under `## [X.Y.Z] - <date>`
   and commit.
2. Run `bash scripts/release.sh X.Y.Z`. It bumps the version in
   `src/bp/__init__.py` and `.claude-plugin/plugin.json`, rebuilds, tests,
   commits `chore: release X.Y.Z` and tags `vX.Y.Z`.
3. Push `main` and the tag. The release workflow verifies the tag against the
   version, rebuilds and checks the artifact, and publishes a GitHub Release
   with `bp.pyz`, `SHA256SUMS` and the changelog section as notes.

## License

GPL-3.0-or-later. See `LICENSE`.
