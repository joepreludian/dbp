"""bp's settings: one small JSON file in the state folder, next to the drafts."""

from __future__ import annotations

import json
import os
import secrets
from collections.abc import Mapping
from pathlib import Path

SETTINGS_NAME = "settings.json"


def state_dir(env: Mapping[str, str]) -> Path:
    """``<state>/beautiful-prompter``, where ``<state>`` is XDG_STATE_HOME or ~/.local/state.

    Raises RuntimeError when there is neither and no home directory can be found.
    """
    state = env.get("XDG_STATE_HOME")
    if state:
        base = Path(state)
    else:
        base = Path(env.get("HOME") or Path.home()) / ".local" / "state"
    return base / "beautiful-prompter"


def settings_path(env: Mapping[str, str]) -> Path:
    return state_dir(env) / SETTINGS_NAME


def auto_show(env: Mapping[str, str]) -> bool:
    """Whether documents open in bp without asking. Anything unexpected means no. Never raises."""
    try:
        with open(settings_path(env), encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:  # noqa: BLE001 - missing, unreadable, not JSON, no home: all mean off
        return False
    return isinstance(data, dict) and data.get("auto_show") is True


def set_auto_show(env: Mapping[str, str], on: bool) -> None:
    """Store the setting. Turning it off when nothing is stored writes nothing. Raises OSError."""
    try:
        path = settings_path(env)
    except RuntimeError as exc:
        raise OSError(str(exc)) from exc
    if not on and not os.path.lexists(path):
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(f".{SETTINGS_NAME}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    data = json.dumps({"v": 1, "auto_show": on}).encode("utf-8")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
