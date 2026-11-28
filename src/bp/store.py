"""Per-machine store key and the store page listener."""
from __future__ import annotations

import os
import re
import secrets
import socket
import threading
from collections.abc import Mapping
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit

from bp.httpd import NoLookupHTTPServer
from bp.page import render_store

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


class _StoreHandler(BaseHTTPRequestHandler):
    timeout = 30  # seconds of socket inactivity before a stalled client is dropped

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib signature
        pass

    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        if urlsplit(self.path).path != "/":
            body, status, ctype = b'{"ok": false, "error": "not found"}', HTTPStatus.NOT_FOUND, "application/json"
        else:
            body, status, ctype = self.server.page, HTTPStatus.OK, "text/html; charset=utf-8"  # type: ignore[attr-defined]
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()


class _StoreServer(NoLookupHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], page: bytes) -> None:
        super().__init__(address, _StoreHandler)
        self.page = page


class StoreListener:
    """Serves the store page on the shared store port while no other process does."""

    def __init__(self, bind: str, port: int, key: str) -> None:
        self._bind = bind
        self._port = port
        self._key = key
        self._lock = threading.Lock()
        self._server: _StoreServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def holding(self) -> bool:
        return self._server is not None

    def _probe_host(self) -> str:
        if self._bind in ("0.0.0.0", ""):
            return "127.0.0.1"
        if self._bind == "::":
            return "::1"
        return self._bind

    def ensure(self) -> bool:
        with self._lock:
            if self._server is not None:
                return True
            try:
                try:
                    socket.create_connection((self._probe_host(), self._port), timeout=0.25).close()
                    return False  # something is already listening
                except OSError:
                    pass
                server = _StoreServer((self._bind, self._port), render_store(self._key).encode("utf-8"))
            except (OSError, ValueError, OverflowError):
                return False
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self._server, self._thread = server, thread
            return True

    def close(self) -> None:
        with self._lock:
            server, thread = self._server, self._thread
            self._server = self._thread = None
        if server is None:
            return
        server.shutdown()
        if thread is not None:
            thread.join()
        server.server_close()
