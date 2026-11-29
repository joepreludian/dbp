"""A token-gated HTTP server that serves one page and accepts one answer."""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from bp.drafts import DraftError, Drafts
from bp.httpd import NoLookupHTTPServer
from bp.page import render_page
from bp.store import StoreListener

MAX_BODY_BYTES = 64 * 1024 * 1024
DRAFT_POSTS = ("/draft", "/drafts/take", "/drafts/park", "/drafts/remove")


@dataclass(frozen=True)
class Outcome:
    kind: Literal["answer", "cancel", "timeout"]
    text: str | None = None


class _Handler(BaseHTTPRequestHandler):
    server: "_Server"
    timeout = 30  # seconds of socket inactivity before a stalled client is dropped

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib signature
        pass

    # --- helpers -----------------------------------------------------------

    def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def _send_json(self, status: HTTPStatus, obj: dict) -> None:
        self._send(status, json.dumps(obj).encode("utf-8"), "application/json")

    def _content_length(self) -> int | None:
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return None
        return length if length >= 0 else None

    def _read_json(self, length: int) -> dict | None:
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        return payload if isinstance(payload, dict) else None

    # --- unsent prompts ----------------------------------------------------

    def _drafts_list(self) -> None:
        drafts = self.server.drafts
        if drafts is None:
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not found"})
            return
        with self.server.guard:
            reply = {"ok": True, "own": drafts.own(), "others": drafts.others()}
        self._send_json(HTTPStatus.OK, reply)

    def _drafts_post(self, path: str, body: dict) -> None:
        drafts = self.server.drafts
        if drafts is None:
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not found"})
            return
        # One lock for the outcome and the files: once an answer or a cancel is
        # recorded nothing is written any more, so a late keystroke cannot bring
        # a sent prompt back.
        with self.server.guard:
            if self.server.outcome is not None:
                status, reply = HTTPStatus.CONFLICT, {"ok": False, "error": "already answered"}
            elif path == "/draft" and not isinstance(body.get("text"), str):
                status, reply = HTTPStatus.BAD_REQUEST, {"ok": False, "error": "text must be a string"}
            else:
                status, reply = HTTPStatus.OK, self._drafts_op(drafts, path, body)
        self._send_json(status, reply)

    @staticmethod
    def _drafts_op(drafts: Drafts, path: str, body: dict) -> dict:
        """One operation on the folder. A refusal is a reply too: {"ok": false, "error": code}."""
        try:
            if path == "/draft":
                drafts.save(body["text"])
                return {"ok": True}
            if path == "/drafts/take":
                own = drafts.take(body.get("from"))
                return {"ok": True, "own": own, "others": drafts.others()}
            if path == "/drafts/park":
                return {"ok": True, "parked": drafts.park(), "others": drafts.others()}
            removed = drafts.remove(body.get("ids"))
            return {"ok": True, "removed": removed, "others": drafts.others()}
        except DraftError as exc:
            reply: dict = {"ok": False, "error": exc.code}
            if exc.code == "io":
                reply["reason"] = exc.reason
            if path != "/draft":
                reply["others"] = drafts.others()
            return reply

    # --- routes ------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        parts = urlsplit(self.path)
        token = parse_qs(parts.query).get("k", [None])[0]
        if token != self.server.token:
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "forbidden"})
            return
        if parts.path == "/drafts":
            self._drafts_list()
            return
        if parts.path != "/":
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not found"})
            return
        if self.server.store is not None:
            self.server.store.ensure()
        self._send(HTTPStatus.OK, self.server.page, "text/html; charset=utf-8")

    def do_POST(self) -> None:  # noqa: N802 - stdlib naming
        path = urlsplit(self.path).path
        if path not in ("/answer", "/cancel") and path not in DRAFT_POSTS:
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not found"})
            return
        length = self._content_length()
        if length is None:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "missing or invalid Content-Length"})
            return
        if length > MAX_BODY_BYTES:
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"ok": False, "error": "body too large"})
            return
        body = self._read_json(length)
        if body is None:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "malformed JSON body"})
            return
        if body.get("k") != self.server.token:
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "forbidden"})
            return
        if path in DRAFT_POSTS:
            self._drafts_post(path, body)
            return
        if path == "/answer":
            text = body.get("text")
            if not isinstance(text, str):
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "text must be a string"})
                return
            outcome = Outcome("answer", text)
        else:
            outcome = Outcome("cancel", None)
        if not self.server.resolve(outcome):
            self._send_json(HTTPStatus.CONFLICT, {"ok": False, "error": "already answered"})
            return
        self._send_json(HTTPStatus.OK, {"ok": True})
        self.server.done.set()


class _Server(NoLookupHTTPServer):
    daemon_threads = True
    allow_reuse_address = True  # a fixed BP_PORT must work again right after a run exits

    def __init__(
        self,
        address: tuple[str, int],
        token: str,
        page: bytes,
        store: StoreListener | None = None,
        drafts: Drafts | None = None,
    ) -> None:
        super().__init__(address, _Handler)
        self.store = store
        self.drafts = drafts
        self.token = token
        self.page = page
        self.done = threading.Event()
        self.outcome: Outcome | None = None
        self.guard = threading.Lock()  # the outcome and every change to the drafts folder

    def resolve(self, outcome: Outcome) -> bool:
        """Record the outcome if none is recorded yet. First caller wins.

        An accepted answer removes the run's unsent prompt in the same step.
        """
        with self.guard:
            if self.outcome is not None:
                return False
            self.outcome = outcome
            if outcome.kind == "answer" and self.drafts is not None:
                self.drafts.discard()
            return True


class PrompterServer:
    """Serve the page on ``bind:port`` and wait for exactly one answer or cancel."""

    def __init__(
        self,
        config: dict,
        bind: str,
        port: int,
        store: StoreListener | None = None,
        drafts: Drafts | None = None,
    ) -> None:
        self.token: str = config["token"]
        page = render_page(config).encode("utf-8")
        self._store = store
        self._drafts = drafts
        self._server = _Server((bind, port), self.token, page, store, drafts)
        self.port: int = self._server.server_address[1]
        self._thread: threading.Thread | None = None
        self._closed = False

    def start(self) -> None:
        if self._store is not None:
            self._store.ensure()
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def wait(self, timeout: float | None) -> Outcome:
        self._server.done.wait(timeout)
        self.close()
        return self._server.outcome or Outcome("timeout", None)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._thread is not None:
            self._server.shutdown()
            self._thread.join()
        self._server.server_close()
        if self._store is not None:
            self._store.close()
        if self._drafts is not None:
            self._drafts.close()
