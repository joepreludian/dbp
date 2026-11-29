"""`bp hook`: what Claude Code prints and tells Claude when a session starts.

Every text here is fixed. The settings file contributes one boolean.
"""

from __future__ import annotations

import json
from collections.abc import Mapping

MAX_EVENT = 1024 * 1024  # bytes of the event read from stdin; a real event is a few hundred
TIP_SOURCES = ("startup", "clear")  # when a first prompt is about to be written

TIP = 'Say "open bp" to write your prompt in Beautiful Prompter.'

_INTRO = (
    "Beautiful Prompter (bp) is installed in this session: a local web page where\n"
    "the user writes prompts and reads documents. The user has already been shown\n"
    'a tip that saying "open bp" opens the editor; do not repeat it.\n'
)

RULES_OFF = _INTRO + (
    "\n"
    "When you write a document for the user to read or to copy elsewhere (a spec,\n"
    "a plan, a report, notes, a long text they asked for), end that message with a\n"
    "one-line offer to view it in bp, such as: Want to read it in bp? The first\n"
    'time you offer in a session, add that they can say "always" to have documents\n'
    "opened without asking. It is only an offer: do not wait for an answer, do not\n"
    "offer twice for the same document, and carry on with your work. Source code,\n"
    "configuration and small edits to existing files do not count.\n"
    "\n"
    'When they accept, say "open bp", or say "always", use the beautiful-prompter\n'
    "skill: it has the commands."
)

RULES_ON = _INTRO + (
    "\n"
    "The user asked for documents to be opened in bp without being asked first\n"
    "(auto-show is on). When you write a document for the user to read or to copy\n"
    "elsewhere (a spec, a plan, a report, notes, a long text they asked for), open\n"
    "it in bp's show mode right away with the beautiful-prompter skill and say in\n"
    "one line that you did. Source code, configuration and small edits to existing\n"
    "files do not count. If they tell you to stop opening documents in bp, use the\n"
    "same skill to turn auto-show off."
)


def _source(event: str | bytes) -> object:
    try:
        data = json.loads(event)
    except Exception:  # noqa: BLE001 - not JSON, not UTF-8, nested too deep: no source
        return None
    return data.get("source") if isinstance(data, dict) else None


def hook_output(event: str | bytes, auto: bool) -> dict:
    """The JSON object for Claude Code: the tip on startup and /clear, the rules always."""
    out: dict = {}
    if _source(event) in TIP_SOURCES:
        out["systemMessage"] = TIP
    out["hookSpecificOutput"] = {
        "hookEventName": "SessionStart",
        "additionalContext": RULES_ON if auto else RULES_OFF,
    }
    return out


def _read_event(stdin) -> bytes | str:
    """The event as bytes when stdin has them, so the locale's encoding never matters."""
    if stdin is None or stdin.isatty():
        return b""
    raw = getattr(stdin, "buffer", stdin)
    return raw.read(MAX_EVENT)


def run(stdin, stdout, env: Mapping[str, str]) -> int:
    """Print the hook's output. Always exit 0 and never write to stderr.

    The event and the setting are read apart: a broken stdin must not turn auto-show off.
    """
    try:
        event = _read_event(stdin)
    except Exception:  # noqa: BLE001 - a hook must never break a session start
        event = b""
    try:
        from bp.settings import auto_show

        auto = auto_show(env)
    except Exception:  # noqa: BLE001
        auto = False
    out = hook_output(event, auto)
    stdout.write(json.dumps(out) + "\n")
    stdout.flush()
    return 0
