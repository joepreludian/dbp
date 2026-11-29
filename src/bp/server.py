"""A token-gated HTTP server that serves one page and accepts one answer."""

from __future__ import annotations

import json
import queue
import select
import threading
import time
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from bp.drafts import DraftError, Drafts
from bp.httpd import NoLookupHTTPServer
from bp.page import render_page

MAX_BODY_BYTES = 64 * 1024 * 1024
DRAFT_POSTS = ("/draft", "/drafts/take", "/drafts/park", "/drafts/remove")
PRESENCE_TICK = 0.1  # seconds between looks at a presence connection
PRESENCE_PING = 15.0  # seconds of silence before a keep-alive comment


@dataclass(frozen=True)
class Outcome:
    kind: Literal["answer", "cancel", "timeout"]
    text: str | None = None
    keep_draft: bool = False  # the stored prompt is another text than this answer: it stays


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
            reply = {"ok": True, "own": drafts.own(), "others": drafts.others(), "seq": self.server.changes}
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
                # "base" is the number of the change the page's text was built on. When
                # the file holds a newer one, a tab missed it: the newer text is set
                # aside as a prompt of its own instead of being overwritten.
                base = body.get("base")
                stale = path == "/draft" and type(base) is int and base < self.server.changes
                status, reply = HTTPStatus.OK, self._drafts_op(drafts, path, body, stale)
                if reply["ok"] and path in ("/draft", "/drafts/take"):
                    # The own text changed. The other tabs on this URL get it, with
                    # a number: the reply and the stream are two connections, so a
                    # page needs the number to tell which of two texts is newer.
                    text = body["text"] if path == "/draft" else reply["own"]["text"]
                    tab = body.get("tab")
                    reply["seq"] = self.server.mirror(text if text.strip() else "", tab if isinstance(tab, str) else None)
        self._send_json(status, reply)

    def _presence(self, tab: str | None) -> None:
        """A stream that stays open while the tab is: it is what holds the prompt.

        It ends when the tab goes away or the server closes, and carries the text
        other tabs on this URL save.
        """
        server = self.server
        if server.drafts is None:
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not found"})
            return
        with server.guard:  # no save between reading the text and joining
            own = server.drafts.own()
            joined = server.join(tab, own["text"] if own else "")
        if joined is None:
            self._send_json(HTTPStatus.CONFLICT, {"ok": False, "error": "already answered"})
            return
        key, events = joined
        self.close_connection = True
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b": open\n\n")
            self.wfile.flush()
            last = time.monotonic()
            while not server.closing.is_set():
                if select.select([self.connection], [], [], PRESENCE_TICK)[0] and not self.connection.recv(4096):
                    break  # end of file: the tab is gone
                wrote = False
                while True:
                    try:
                        seq, text = events.get_nowait()
                    except queue.Empty:
                        break
                    self.wfile.write(b"data: " + json.dumps({"own": text, "seq": seq}).encode("ascii") + b"\n\n")
                    wrote = True
                if not wrote and time.monotonic() - last >= PRESENCE_PING:
                    self.wfile.write(b": ping\n\n")
                    wrote = True
                if wrote:
                    self.wfile.flush()
                    last = time.monotonic()
        except (OSError, ValueError):
            pass  # the connection broke, or was closed under us
        finally:
            server.leave(key)

    @staticmethod
    def _drafts_op(drafts: Drafts, path: str, body: dict, stale: bool = False) -> dict:
        """One operation on the folder. A refusal is a reply too: {"ok": false, "error": code}."""
        try:
            if path == "/draft":
                parked = drafts.park() if stale else None
                drafts.save(body["text"])
                return {"ok": True, "others": drafts.others()} if parked else {"ok": True}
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
        if parts.path == "/presence":
            self._presence(parse_qs(parts.query).get("tab", [None])[0])
            return
        if parts.path != "/":
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not found"})
            return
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
            # "draft": false comes from a page that answered before it knew, or had
            # set aside, what the run's file holds.
            outcome = Outcome("answer", text, keep_draft=body.get("draft") is False)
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
        drafts: Drafts | None = None,
    ) -> None:
        super().__init__(address, _Handler)
        self.drafts = drafts
        self.token = token
        self.page = page
        self.done = threading.Event()
        self.outcome: Outcome | None = None
        self.guard = threading.Lock()  # the outcome and every change to the drafts folder
        self.closing = threading.Event()
        self._presence_lock = threading.Lock()
        self._presence: dict[int, tuple[str | None, queue.Queue]] = {}
        self._presence_seq = 0
        self._changes = 0  # how many times the own text changed through this server

    @property
    def changes(self) -> int:
        """The number of the newest change of the own text."""
        with self._presence_lock:
            return self._changes

    def join(self, tab: str | None, text: str = "") -> tuple[int, queue.Queue] | None:
        """Register one open tab; the first one makes the prompt held. None once closing.

        ``text`` is the own text as it is now. It is the stream's first message, so a
        tab that reconnects learns what it missed.
        """
        with self._presence_lock:
            if self.closing.is_set():
                return None
            self._presence_seq += 1
            events: queue.Queue = queue.Queue()
            events.put((self._changes, text))
            self._presence[self._presence_seq] = (tab, events)
            if len(self._presence) == 1 and self.drafts is not None:
                self.drafts.hold()
            return self._presence_seq, events

    def leave(self, key: int) -> None:
        """Forget one tab; when it was the last, the prompt is free again."""
        with self._presence_lock:
            self._presence.pop(key, None)
            if not self._presence and self.drafts is not None:
                self.drafts.release()

    def mirror(self, text: str, tab: str | None) -> int:
        """Number a change of the own text and hand it to every open tab but the one that made it."""
        with self._presence_lock:
            self._changes += 1
            for other, events in self._presence.values():
                if tab is None or other != tab:
                    events.put((self._changes, text))
            return self._changes

    def resolve(self, outcome: Outcome) -> bool:
        """Record the outcome if none is recorded yet. First caller wins.

        From here on nothing is written to the drafts folder through this server.
        The file of an answered run is removed by its caller, once the answer is
        delivered.
        """
        with self.guard:
            if self.outcome is not None:
                return False
            self.outcome = outcome
            return True


class PrompterServer:
    """Serve the page on ``bind:port`` and wait for exactly one answer or cancel."""

    def __init__(
        self,
        config: dict,
        bind: str,
        port: int,
        drafts: Drafts | None = None,
    ) -> None:
        self.token: str = config["token"]
        page = render_page(config).encode("utf-8")
        self._drafts = drafts
        self._server = _Server((bind, port), self.token, page, drafts)
        self.port: int = self._server.server_address[1]
        self._thread: threading.Thread | None = None
        self._closed = False

    def start(self) -> None:
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def wait(self, timeout: float | None) -> Outcome:
        self._server.done.wait(timeout)
        self.close()
        assert self._server.outcome is not None
        return self._server.outcome

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        # A request still on its way must be refused from now on, not told "sent".
        self._server.resolve(Outcome("timeout", None))
        self._server.closing.set()  # open presence streams end by themselves
        if self._thread is not None:
            self._server.shutdown()
            self._thread.join()
        self._server.server_close()
        if self._drafts is not None:
            self._drafts.close()
