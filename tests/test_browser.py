"""Opt-in smoke test: the write page and its unsent prompts in a real headless Chromium.

Skipped unless BP_BROWSER names a Chromium or Chrome binary.
"""
import fcntl
import json
import os
import select
import signal
import subprocess
import time
from pathlib import Path

import pytest

from tests.test_e2e import finish, post, start

BROWSER = os.environ.get("BP_BROWSER")
pytestmark = pytest.mark.skipif(not BROWSER, reason="set BP_BROWSER to a Chromium binary to run")

def seed(drafts):
    folder = Path(os.environ["XDG_STATE_HOME"]) / "beautiful-prompter" / "drafts"
    folder.mkdir(parents=True, exist_ok=True)
    for draft_id, text in drafts:
        (folder / f"{draft_id}.json").write_text(
            json.dumps({"v": 1, "text": text, "updated": 1795970536000, "origin": {"host": "seed"}}), encoding="utf-8")
    return folder


def stored(folder):
    """The texts of the prompt files in the folder."""
    return sorted(json.loads(p.read_text(encoding="utf-8"))["text"] for p in folder.glob("*.json"))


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
    return [("old-11111111", "# First prompt\nbody"), ("old-22222222", "Second prompt")]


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
        tab = Tab(self, session, target)
        tab.until(LOADED)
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


LOADED = 'typeof ready !== "undefined" && ready'  # the page has its first list


class Tab:
    def __init__(self, browser, session, target):
        self.browser, self.session, self.target = browser, session, target

    def close(self):
        self.browser.call("Target.closeTarget", {"targetId": self.target})

    def reload(self):
        self.browser.call("Page.reload", session=self.session)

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
                # the page was still loading or reloading: its document went away under us
                if not ("context" in str(exc) or "navigated" in str(exc)) or time.monotonic() > deadline:
                    raise
                time.sleep(0.1)
        assert ok, f"timed out waiting for {condition}"

    def type(self, text):
        """Replaces the editor's text as typing would, and waits for the process to confirm it."""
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


def assert_lists_both(tab):
    assert tab.ev('return document.getElementById("tab-unsent").hidden;') is False
    assert tab.ev('return document.getElementById("tab-unsent").getAttribute("aria-selected");') == "true"
    assert tab.ev('return document.getElementById("unsent-count").textContent;') == "2"
    html = tab.ev("return document.documentElement.outerHTML;")
    assert "First prompt" in html and "Second prompt" in html
    assert "# First prompt" not in html


def test_unsent_prompts_from_an_earlier_session_are_listed(browser, session):
    proc, url, port, token = session
    seed(old_drafts())
    assert_lists_both(browser.open(url))
    cancel(proc, port, token)


def test_another_host_name_shows_the_same_list(browser, session):
    proc, url, port, token = session
    seed(old_drafts())
    assert "localhost" in url
    assert_lists_both(browser.open(url.replace("localhost", "127.0.0.1")))
    cancel(proc, port, token)


def test_reload_restores_the_text(browser, session):
    proc, url, port, token = session
    tab = browser.open(url)
    tab.type("restored text")
    tab.ev("window.beforeReload = true; return 1;")
    tab.reload()
    tab.until('typeof beforeReload === "undefined" && ' + LOADED
              + ' && document.getElementById("editor").value === "restored text"')
    assert tab.ev('return document.getElementById("tab-unsent").hidden;') is True
    cancel(proc, port, token)


def test_a_row_loads_into_the_editor_and_leaves_the_list(browser, session):
    proc, url, port, token = session
    folder = seed([("old-11111111", "ROW TEXT\nwith a second line")])
    tab = browser.open(url)
    assert tab.ev('return document.getElementById("tab-unsent").getAttribute("aria-selected");') == "true"
    tab.ev('document.querySelector("#unsent-list button").click(); return 1;')
    tab.until('document.getElementById("editor").value === "ROW TEXT\\nwith a second line"')
    assert tab.ev('return document.getElementById("tab-write").getAttribute("aria-selected");') == "true"
    assert tab.ev('return document.getElementById("tab-unsent").hidden;') is True
    assert stored(folder) == ["ROW TEXT\nwith a second line"]
    cancel(proc, port, token)


def test_a_closed_tabs_prompt_can_be_picked_while_its_process_waits(browser, session):
    proc, url, port, token = session
    left = browser.open(url)
    left.type("LEFT BEHIND")
    other, other_url, _, other_port, other_token = start("write")
    try:
        tab = browser.open(other_url)
        row = 'document.querySelector("#unsent-list button")'
        tab.until(f"{row} && {row}.disabled")
        assert "Open in another tab" in tab.ev('return document.getElementById("unsent-list").textContent;')
        left.close()
        tab.until(f'(window.dispatchEvent(new Event("focus")), {row} && !{row}.disabled)')
        tab.ev(f"{row}.click(); return 1;")
        tab.until('document.getElementById("editor").value === "LEFT BEHIND"')
        assert proc.poll() is None  # the first run is still waiting for its answer
        cancel(other, other_port, other_token)
    finally:
        if other.poll() is None:
            other.send_signal(signal.SIGINT)
            finish(other)


def test_the_caret_stays_put_when_the_window_regains_focus(browser, session):
    proc, url, port, token = session
    tab = browser.open(url)
    tab.type("0123456789 abcdefghij klmnopqrst")
    result = tab.ev("""
        var ed = document.getElementById("editor");
        ed.focus(); ed.setSelectionRange(3, 3);
        var real = api, listed = false;
        api = function (path, body) {
          var p = real(path, body);
          if (path === "/drafts") p.then(function () { listed = true; });
          return p;
        };
        window.dispatchEvent(new Event("focus"));
        for (const end = Date.now() + 4000; Date.now() < end && !listed;) await sleep(50);
        await sleep(0);
        api = real;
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


def test_a_late_mirrored_text_does_not_undo_a_newer_save(browser, session):
    proc, url, port, token = session
    tab = browser.open(url)
    tab.type("newer text")                                    # the first change of this run: number 1
    tab.ev('onMirror("", 1); return 1;')                      # another tab's older text, arriving late
    assert tab.editor() == "newer text"
    tab.ev('onMirror("from the other tab", 2); return 1;')    # positive control: a newer one is followed
    assert tab.editor() == "from the other tab"
    cancel(proc, port, token)


def test_a_take_in_one_tab_shows_in_the_other(browser, session):
    proc, url, port, token = session
    folder = seed([("old-11111111", "ROW TEXT")])
    one, two = browser.open(url), browser.open(url)
    two.ev('showTab("write"); return 1;')
    two.type("typed before")
    one.until('document.getElementById("editor").value === "typed before"')
    two.ev('showTab("unsent"); document.querySelector("#unsent-list button").click(); return 1;')
    two.until('document.getElementById("editor").value === "ROW TEXT"')
    one.until('document.getElementById("editor").value === "ROW TEXT"')
    one.type("ROW TEXT, continued")
    assert stored(folder) == ["ROW TEXT, continued", "typed before"]
    cancel(proc, port, token)


def test_a_tab_that_missed_a_save_does_not_wipe_it(browser, session):
    proc, url, port, token = session
    one, two = browser.open(url), browser.open(url)
    one.type("version 1")
    two.until('document.getElementById("editor").value === "version 1"')
    two.ev("events.close(); return 1;")                       # tab two's stream breaks
    one.type("version 2, a long paragraph")
    assert two.editor() == "version 1"                         # it never heard of version 2
    two.type("version 1!")                                     # one key into the old text
    one.until('document.getElementById("editor").value === "version 1!"')
    folder = Path(os.environ["XDG_STATE_HOME"]) / "beautiful-prompter" / "drafts"
    assert stored(folder) == ["version 1!", "version 2, a long paragraph"]
    assert two.ev('return document.getElementById("unsent-count").textContent;') == "1"
    two.ev("connectPresence(); return 1;")                     # and a new stream catches a tab up
    one.type("version 3")
    two.until('document.getElementById("editor").value === "version 3"')
    cancel(proc, port, token)


def test_a_row_clicked_while_sending_is_not_lost(browser, session):
    proc, url, port, token = session
    folder = seed([("old-11111111", "ROW TEXT that was never sent")])
    tab = browser.open(url)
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
    assert stored(folder) == ["ROW TEXT that was never sent"]
