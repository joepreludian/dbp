"""Opt-in smoke test: the write page and its store in a real headless Chromium.

Skipped unless BP_BROWSER names a Chromium or Chrome binary.
"""
import fcntl
import json
import os
import select
import signal
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tests.test_e2e import finish, page_config, post, start

BROWSER = os.environ.get("BP_BROWSER")
pytestmark = pytest.mark.skipif(not BROWSER, reason="set BP_BROWSER to a Chromium binary to run")

SEED_PAGE = """<!doctype html>
<html><body><iframe id="f" src="http://localhost:%(store_port)d/"></iframe>
<script>
var KEY = %(key)s, DRAFTS = %(drafts)s, ORIGIN = "http://localhost:%(store_port)d";
var frame = document.getElementById("f"), seq = 0, waiting = null, started = false;
function done(text) { document.body.textContent = text; }
var timer = setTimeout(function () { done("NOANSWER"); }, 3000);
function call(op, args) {
  return new Promise(function (resolve) {
    var msg = Object.assign({bp: "store", key: KEY, seq: ++seq, op: op}, args);
    waiting = {seq: msg.seq, resolve: resolve};
    frame.contentWindow.postMessage(msg, ORIGIN);
  });
}
async function run() {
  for (var i = 0; i < DRAFTS.length; i++) {
    await call("open", {id: DRAFTS[i][0]});
    await call("save", {text: DRAFTS[i][1], origin: "seed"});
    await call("release", {});
  }
  clearTimeout(timer);
  done("SEEDED");
}
window.addEventListener("message", function (e) {
  var m = e.data;
  if (e.origin !== ORIGIN || !m || m.bp !== "store") return;
  if (m.type === "ready" && !started) { started = true; run(); }
  else if (m.type === "reply" && waiting && waiting.seq === m.seq) waiting.resolve(m);
});
</script></body></html>
"""


def dump(url, profile):
    out = subprocess.run(
        [BROWSER, "--headless=new", "--disable-gpu", f"--user-data-dir={profile}",
         "--virtual-time-budget=8000", "--dump-dom", url],
        capture_output=True, timeout=60, check=True,
    )
    return out.stdout.decode()


def seed(store_port, key, drafts, profile):
    page = SEED_PAGE % {
        "store_port": store_port, "key": json.dumps(key), "drafts": json.dumps(drafts),
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = page.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        return dump(f"http://localhost:{server.server_port}/", profile)
    finally:
        server.shutdown()
        server.server_close()


def tag(dom, element_id):
    """The opening tag of the element with this id."""
    start_at = dom.index(f'id="{element_id}"')
    begin = dom.rfind("<", 0, start_at)
    return dom[begin:dom.index(">", start_at) + 1]


def is_hidden(dom, element_id):
    return any(a == "hidden" or a.startswith("hidden=") for a in tag(dom, element_id).split())


def element(dom, element_id):
    begin = dom.index(f'id="{element_id}"')
    begin = dom.index(">", begin) + 1
    return dom[begin:dom.index("</", begin)]


def cancel(proc, port, token):
    assert post(port, "/cancel", {"k": token}) == 200
    code, _, _ = finish(proc)
    assert code == 1


@pytest.fixture
def session():
    proc, url, host, port, token = start("write")
    try:
        yield proc, url, port, token
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            finish(proc)


def old_drafts():
    return [("old1", "# First prompt\nbody"), ("old2", "Second prompt")]


def test_unsent_prompts_from_an_earlier_session_are_listed(tmp_path, session):
    proc, url, port, token = session
    cfg = page_config(port, token)
    profile = tmp_path / "profile"
    assert "SEEDED" in seed(int(os.environ["BP_STORE_PORT"]), cfg["store_key"], old_drafts(), profile)
    dom = dump(url, profile)
    tab = tag(dom, "tab-unsent")
    assert not is_hidden(dom, "tab-unsent")
    assert 'aria-selected="true"' in tab
    assert "2" in element(dom, "unsent-count")
    assert "First prompt" in dom and "Second prompt" in dom
    assert "# First prompt" not in dom
    cancel(proc, port, token)


def test_own_prompt_is_restored(tmp_path, session):
    proc, url, port, token = session
    cfg = page_config(port, token)
    profile = tmp_path / "profile"
    drafts = [(cfg["draft_id"], "restored text")]
    assert "SEEDED" in seed(int(os.environ["BP_STORE_PORT"]), cfg["store_key"], drafts, profile)
    dom = dump(url, profile)
    assert "13 chars" in element(dom, "count")
    assert is_hidden(dom, "tab-unsent")
    cancel(proc, port, token)


def test_another_host_name_sees_nothing(tmp_path, session):
    proc, url, port, token = session
    cfg = page_config(port, token)
    profile = tmp_path / "profile"
    assert "SEEDED" in seed(int(os.environ["BP_STORE_PORT"]), cfg["store_key"], old_drafts(), profile)
    dom = dump(url.replace("localhost", "127.0.0.1"), profile)
    assert is_hidden(dom, "tab-unsent")
    # positive control: the same profile through localhost does list them
    assert not is_hidden(dump(url, profile), "tab-unsent")
    cancel(proc, port, token)


def test_a_page_without_the_key_gets_no_answer(tmp_path, session):
    proc, url, port, token = session
    cfg = page_config(port, token)
    store_port = int(os.environ["BP_STORE_PORT"])
    # positive control: the right key is answered by this same store
    assert "SEEDED" in seed(store_port, cfg["store_key"], old_drafts(), tmp_path / "control")
    dom = seed(store_port, "WRONG" * 9, old_drafts(), tmp_path / "profile")
    assert "NOANSWER" in dom
    cancel(proc, port, token)


class Browser:
    """Headless Chromium driven over the DevTools protocol on a pipe (fds 3 and 4)."""

    def __init__(self, profile):
        to_chrome_r, self._to_chrome = os.pipe()
        self._from_chrome, from_chrome_w = os.pipe()
        # out of the way of 3 and 4, so the child's dup2 cannot clobber them
        hi_r = fcntl.fcntl(to_chrome_r, fcntl.F_DUPFD, 10)
        hi_w = fcntl.fcntl(from_chrome_w, fcntl.F_DUPFD, 10)
        os.close(to_chrome_r)
        os.close(from_chrome_w)

        def wire():
            os.dup2(hi_r, 3)
            os.dup2(hi_w, 4)

        self.proc = subprocess.Popen(
            [BROWSER, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
             "--remote-debugging-pipe", "about:blank"],
            preexec_fn=wire, pass_fds=(3, 4), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        os.close(hi_r)
        os.close(hi_w)
        self._buf = b""
        self._seq = 0

    def call(self, method, params=None, session=None, timeout=20):
        self._seq += 1
        msg = {"id": self._seq, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        os.write(self._to_chrome, json.dumps(msg).encode() + b"\0")
        deadline = time.monotonic() + timeout
        while True:
            while b"\0" in self._buf:
                raw, self._buf = self._buf.split(b"\0", 1)
                reply = json.loads(raw)
                if reply.get("id") == self._seq:
                    assert "error" not in reply, reply
                    return reply["result"]
            left = deadline - time.monotonic()
            assert left > 0 and select.select([self._from_chrome], [], [], left)[0], f"no answer to {method}"
            chunk = os.read(self._from_chrome, 65536)
            assert chunk, "browser closed the pipe"
            self._buf += chunk

    def open(self, url):
        target = self.call("Target.createTarget", {"url": url})["targetId"]
        session = self.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        tab = Tab(self, session)
        tab.until('typeof store !== "undefined" && store.state === "ready"')
        return tab

    def open_raw(self, url):
        target = self.call("Target.createTarget", {"url": url})["targetId"]
        session = self.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        tab = Tab(self, session)
        tab.until('document.readyState === "complete"')
        return tab

    def close(self):
        try:
            self.call("Browser.close", timeout=5)
        except (AssertionError, OSError):
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        os.close(self._to_chrome)
        os.close(self._from_chrome)


class Tab:
    def __init__(self, browser, session):
        self.browser, self.session = browser, session

    def ev(self, body):
        """Runs `body` as the inside of an async function in the page; returns its value."""
        expression = ("(async () => { const sleep = (ms) => new Promise((r) => setTimeout(r, ms)); "
                      + body + " })()")
        result = self.browser.call("Runtime.evaluate", {
            "expression": expression, "awaitPromise": True, "returnByValue": True,
        }, session=self.session)
        assert "exceptionDetails" not in result, result["exceptionDetails"]
        return result["result"].get("value")

    def until(self, condition, timeout_ms=6000):
        deadline = time.monotonic() + timeout_ms / 1000
        while True:
            try:
                # wall time, not a count of sleeps: timers in a background tab are throttled
                ok = self.ev(f"for (const end = Date.now() + {timeout_ms}; Date.now() < end; await sleep(50)) "
                             f"{{ if ({condition}) return true; }} return ({condition});")
                break
            except AssertionError as exc:
                # the page was still loading: its first document went away under us
                if "context" not in str(exc) or time.monotonic() > deadline:
                    raise
                time.sleep(0.1)
        assert ok, f"timed out waiting for {condition}"

    def type(self, text):
        """Replaces the editor's text as typing would, and waits for the store to confirm it."""
        self.ev(f'var ed = document.getElementById("editor"); ed.value = {json.dumps(text)};'
                ' ed.dispatchEvent(new Event("input", {bubbles: true})); return 1;')
        self.until(f'saved === ({json.dumps(text)}.trim() ? {json.dumps(text)} : "")')

    def editor(self):
        return self.ev('return document.getElementById("editor").value;')


@pytest.fixture
def browser(tmp_path):
    b = Browser(tmp_path / "cdp-profile")
    try:
        yield b
    finally:
        b.close()


def test_the_caret_stays_put_when_the_window_regains_focus(browser, session):
    proc, url, port, token = session
    tab = browser.open(url)
    tab.type("0123456789 abcdefghij klmnopqrst")
    result = tab.ev("""
        var ed = document.getElementById("editor");
        ed.focus(); ed.setSelectionRange(3, 3);
        var real = storeCall, listed = false;
        storeCall = function (op, args) {
          var p = real(op, args);
          if (op === "list") p.then(function () { listed = true; });
          return p;
        };
        window.dispatchEvent(new Event("focus"));
        for (const end = Date.now() + 4000; Date.now() < end && !listed;) await sleep(50);
        await sleep(0);
        storeCall = real;
        return {listed: listed, caret: ed.selectionStart, end: ed.selectionEnd, same: saved === ed.value};
    """)
    assert result == {"listed": True, "caret": 3, "end": 3, "same": True}
    cancel(proc, port, token)


def test_a_whitespace_only_tab_follows_the_other_tab(browser, session):
    proc, url, port, token = session
    one, two = browser.open(url), browser.open(url)
    # positive control: an empty tab follows the other one
    two.type("first")
    one.until('document.getElementById("editor").value === "first"')
    two.type("")
    one.until('document.getElementById("editor").value === ""')
    one.type("\n\n")
    two.type("LONG PROMPT WRITTEN IN TAB TWO")
    one.until('document.getElementById("editor").value === "LONG PROMPT WRITTEN IN TAB TWO"')
    # one key in the first tab now extends that prompt instead of replacing it
    one.type("LONG PROMPT WRITTEN IN TAB TWO!")
    two.until('document.getElementById("editor").value === "LONG PROMPT WRITTEN IN TAB TWO!"')
    cancel(proc, port, token)


def test_a_row_clicked_while_sending_is_not_lost(tmp_path, session):
    proc, url, port, token = session
    cfg = page_config(port, token)
    store_port = int(os.environ["BP_STORE_PORT"])
    profile = tmp_path / "profile"
    assert "SEEDED" in seed(store_port, cfg["store_key"], [("old1", "ROW TEXT that was never sent")], profile)
    b = Browser(profile)
    other = None
    try:
        tab = b.open(url)
        tab.ev('showTab("write"); return 1;')
        tab.type("SENT TEXT")
        tab.ev("""
            var real = window.fetch;
            window.fetch = function (u, o) { return new Promise((r) => setTimeout(r, 1500)).then(() => real(u, o)); };
            window.confirm = function () { return true; };
            showTab("unsent"); await sleep(400);
            send();
            document.querySelector("#unsent-list button").click();
            return 1;
        """)
        tab.until('!document.getElementById("idle").hidden')
        code, out, _ = finish(proc)
        assert (code, out) == (0, b"SENT TEXT")
        # a second run takes over the freed store port, so its storage can be read
        other, _, _, port2, token2 = start("write")
        page_config(port2, token2)
        store = b.open_raw(f"http://localhost:{store_port}/")
        texts = store.ev("return Object.keys(localStorage).map((k) => JSON.parse(localStorage.getItem(k)).text);")
        assert texts == ["ROW TEXT that was never sent"]
    finally:
        b.close()
        if other is not None:
            other.send_signal(signal.SIGINT)
            finish(other)
