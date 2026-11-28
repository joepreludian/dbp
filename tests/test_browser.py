"""Opt-in smoke test: the write page and its store in a real headless Chromium.

Skipped unless BP_BROWSER names a Chromium or Chrome binary.
"""
import json
import os
import signal
import subprocess
import threading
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
