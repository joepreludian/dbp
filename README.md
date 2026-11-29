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
python3 bin/bp.pyz write [--output FILE] [--timeout SECONDS] [--no-open] [--title TEXT]
python3 bin/bp.pyz show FILE [--output FILE] [--timeout SECONDS] [--no-open] [--title TEXT]
```

The URL is printed on stderr. The answer goes to stdout, and to `--output`
when given. Exit codes: 0 answer, 1 cancelled, 2 usage error, 124 timeout,
130 interrupted.

### Unsent prompts

In write mode the bp process saves every keystroke to a file in
`~/.local/state/beautiful-prompter/drafts` (under `XDG_STATE_HOME` when set;
the folder is mode 0700, each file 0600). Nothing is kept in the browser.

- Reload the page, or close the tab and open the same URL again: the text is
  back.
- Start another BP while there is something to pick up and it opens on the
  Unsent list, with where and when each prompt was written and its size.
  Click a row to continue that prompt, the bin to delete it, or "New prompt"
  to start an empty one.
- Sending removes the file. Cancelling, a timeout or a killed process keeps
  it, so the prompt shows up under Unsent the next time.

There is one list per machine and user, whatever browser or host name opens
the page. Machines do not share it: your Mac and each VM have their own.

Limits:

- A prompt that is open in another tab is listed but locked until that tab
  is closed. If its bp process was killed, the lock goes away by itself
  after about ten seconds.
- Nothing typed after the bp process has exited is saved. The page says so
  as soon as it notices.
- If the folder cannot be written, the page says the prompt is not being
  saved, and bp still works.

### Remote browsers

When Claude Code runs on a machine other than the one with your browser (a
VM, a remote dev box), set `BP_BIND=0.0.0.0` and `BP_URL_HOST=<reachable host
or IP>` in that environment. `BP_PORT` fixes the port if your network setup
needs it. The skill never sets these itself; the printed URL is already the
one to open.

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
