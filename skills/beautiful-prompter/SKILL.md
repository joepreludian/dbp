---
name: beautiful-prompter
description: Use when the user says "open bp", "open in bp", "open in the beautiful prompter", "let me write this in bp", wants to write a long or structured prompt somewhere better than the terminal, or when a generated document (a spec, a plan, a long report) should be reviewed in the browser with the answer returned to the agent, or right after producing a document the user will want to read in full: offer to show it there. Also when the user says "always" to that offer ("always open in bp") or "stop opening documents in bp": it switches auto-show on or off.
---

# Beautiful Prompter

`bp` opens a tiny local web page, blocks until the user sends one answer,
writes that answer to a file, and exits. Two modes:

| Mode | Command | The user sees | You get back |
|------|---------|---------------|--------------|
| write | `bp write` | a centered markdown editor with a Preview tab | the prompt they wrote |
| show | `bp show FILE` | FILE rendered, with Preview and Raw tabs, Copy raw and Download buttons, and an answer box below | their answer about FILE |

The executable is `${CLAUDE_PLUGIN_ROOT}/bin/bp.pyz`. It needs only `python3`.

## Running it

"Open in bp" with no file named means write mode. A file named, or a
document you just wrote that the user wants to review, means show mode.

The user may take longer than a foreground shell call allows, so the process
runs in the background and you wait for its exit notification. Always pass
`--output` with a literal path you choose before running (the scratchpad
plus a timestamped name). Write the path into the command itself, not into a
shell variable: the shell is gone when the process exits, and you must still
know the path. The answer file is the reliable channel; the background
capture merges stdout and stderr and is not.

```bash
# write mode (answer path chosen up front, written literally)
python3 "${CLAUDE_PLUGIN_ROOT}/bin/bp.pyz" write --output /path/to/scratchpad/bp-answer-1763600000.md

# show mode (absolute path to the file)
python3 "${CLAUDE_PLUGIN_ROOT}/bin/bp.pyz" show /path/to/project/docs/specs/design.md --output /path/to/scratchpad/bp-answer-1763600000.md
```

Run the command with `run_in_background: true`. Then:

1. Read the background command's output file (the Bash tool returns its
   path). Its first line is
   `Beautiful Prompter is waiting at http://HOST:PORT/?k=TOKEN`.
   If the line is not there yet, read the file once more; if it is still
   missing, say so and end your turn anyway. The exit notification will
   report a failed start.
   Relay that URL to the user verbatim, with the token: copy it from the
   file into your message, never retype it (one dropped character means a
   "forbidden" page). Tell them to open it in their browser and come back
   when they have sent their answer.
   When the URL host is local, the tool opens a browser tab itself, so the
   tab may already be open when the user reads your message.
2. End your turn and wait for the exit notification. Do not poll.
3. On exit code 0, read the answer file and treat its content as the user's
   next message (write mode) or as their answer about the file (show mode).

Optional flags: `--timeout SECONDS` (exit 124 when it expires; without it
the process waits indefinitely), `--title TEXT` (heading in the page),
`--no-open` (skip opening a local browser).

## Exit codes

| Code | Meaning | What to do |
|------|---------|------------|
| 0 | answered; the answer file holds the text | continue with it |
| 1 | user pressed Cancel; no file | say so, ask how to proceed |
| 2 | usage error; message on stderr | fix the invocation (missing file, bad port) |
| 124 | `--timeout` expired; no file | say so, ask whether to open it again |
| 130 | process was killed (Ctrl-C, SIGTERM); no file | say so, ask whether to open it again |

Never re-run `bp` on your own after 1, 124 or 130. The user made that choice or
walked away; ask.

In write mode the user's text is saved by bp as they type, in a file on the
machine that runs it. After exit code 1, 124 or 130 it is kept and shows up
under "Unsent" the next time BP opens on that machine, so never tell the user
their text was lost.

## Remote browsers

Never pass `--bind` or `--url-host` yourself. When the browser is not on the
machine running the process, the environment sets `BP_BIND` and
`BP_URL_HOST` (and optionally `BP_PORT`), and the printed URL is already the
right one. Relay it as printed.

## Offering and auto-show

A startup hook gives you these rules at the start of a session, and says
whether auto-show is on. Without the hook, auto-show is off.

**What counts as a document:** something you wrote for the user to read or
to copy elsewhere: a spec, a plan, a report, notes, a long text they asked
for. Source code, configuration and small edits to existing files do not
count. A long text meant to be pasted elsewhere is written to a file first
(in the scratchpad when it does not belong in the project), so that it can
be shown.

**Auto-show off: offer.** End the message that reports the document with
one line, such as "Want to read it in bp?". The first offer of a session
adds that they can say "always" to have documents opened without asking. It
is only an offer: do not wait for an answer, do not offer twice for the same
document, and carry on. Run `show` only after a yes.

**"Always":** run, in the foreground,

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/bin/bp.pyz" auto-show on
```

Say in one line that documents now open in BP without a question on this
machine and that "stop opening documents in bp" undoes it, then open the
current document.

**"Stop":** run the same command with `off`
(`python3 "${CLAUDE_PLUGIN_ROOT}/bin/bp.pyz" auto-show off`) and confirm in
one line.

Both print `auto-show is on` or `auto-show is off`. Exit code 2 means the
setting could not be saved: tell the user, with the message bp printed. The
setting reaches later sessions through the hook; in the session where it
changed, follow what the user just said.

**Auto-show on: open.** Right after writing a document, run `show` on it as
in "Running it", relay the URL, and say in one line that you opened it.
When work is left that does not need the user's reading, carry on and
handle the answer when the exit notification arrives. When nothing is left,
end your turn.

**One page at a time; the newest document wins.**
- When you have a new document while a page that auto-show opened is still
  waiting, stop that page's background task (bp exits 130) and open the new
  document. Say in one line that the new page replaces the old one.
- A page the user asked for, and every write-mode page, is never replaced.
  While one of those waits, name the new file in a line and open nothing.

**Exit codes of a page that auto-show opened** (they replace the table
above for such a page):
- 0: their answer, as usual.
- 1 (Cancel) means "not now": carry on without asking.
- 130 after you replaced the page: say nothing. 130 for another reason:
  say so in one line, without asking whether to open it again.
- Never open the same document again by yourself. Opening the next new
  document is not a re-run.
