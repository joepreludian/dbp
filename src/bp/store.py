"""Per-machine store key and (later) the store page listener."""
from __future__ import annotations

import os
import re
import secrets
from collections.abc import Mapping
from pathlib import Path

_KEY_RE = re.compile(r"[A-Za-z0-9_-]{32,}")


def key_path(env: Mapping[str, str]) -> Path:
    state = env.get("XDG_STATE_HOME")
    if state:
        base = Path(state)
    else:
        base = Path(env.get("HOME") or Path.home()) / ".local" / "state"
    return base / "beautiful-prompter" / "store.key"


def _read_usable(path: Path) -> str | None:
    try:
        text = path.read_text().strip()
    except (OSError, UnicodeDecodeError):
        return None
    return text if _KEY_RE.fullmatch(text) else None


def load_or_create_key(env: Mapping[str, str]) -> str | None:
    try:
        path = key_path(env)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        existing = _read_usable(path)
        if existing:
            return existing
        key = secrets.token_urlsafe(32)
        tmp = path.parent / f".store.key.{os.getpid()}.{secrets.token_hex(4)}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w") as f:
                f.write(key + "\n")
            if path.exists() or path.is_symlink():
                # An unusable file is in the way: replace it, unless someone fixed it meanwhile.
                existing = _read_usable(path)
                if existing:
                    return existing
                os.replace(tmp, path)
                return key
            try:
                os.link(tmp, path)
            except FileExistsError:
                return _read_usable(path) or _replace(tmp, path, key)
            return key
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    except (OSError, RuntimeError, ValueError):
        return None


def _replace(tmp: Path, path: Path, key: str) -> str:
    os.replace(tmp, path)
    return key
