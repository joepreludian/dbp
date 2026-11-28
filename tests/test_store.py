import json
import re
import socket
import stat
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from bp.page import render_store
from bp.store import StoreListener, key_path, load_or_create_key

KEY_RE = re.compile(r"[A-Za-z0-9_-]{43}")


def test_key_path_uses_xdg_state_home_then_home():
    assert key_path({"XDG_STATE_HOME": "/s", "HOME": "/h"}) == Path("/s/beautiful-prompter/store.key")
    assert key_path({"HOME": "/h"}) == Path("/h/.local/state/beautiful-prompter/store.key")


def test_key_is_created_private_and_reused(tmp_path):
    env = {"XDG_STATE_HOME": str(tmp_path)}
    key = load_or_create_key(env)
    assert KEY_RE.fullmatch(key)
    path = key_path(env)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert load_or_create_key(env) == key
    assert [p.name for p in path.parent.iterdir()] == ["store.key"]  # no temp file left behind


def test_key_file_with_trailing_newline_is_accepted(tmp_path):
    env = {"XDG_STATE_HOME": str(tmp_path)}
    path = key_path(env)
    path.parent.mkdir(parents=True)
    path.write_text("A" * 43 + "\n")
    assert load_or_create_key(env) == "A" * 43


@pytest.mark.parametrize("content", ["", "short", "has spaces " * 5, "x" * 43 + "\nsecond line"])
def test_unusable_key_file_is_replaced(tmp_path, content):
    env = {"XDG_STATE_HOME": str(tmp_path)}
    path = key_path(env)
    path.parent.mkdir(parents=True)
    path.write_text(content)
    key = load_or_create_key(env)
    assert KEY_RE.fullmatch(key) and path.read_text().strip() == key
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_racing_first_runs_agree(tmp_path):
    env = {"XDG_STATE_HOME": str(tmp_path)}
    got = []
    threads = [threading.Thread(target=lambda: got.append(load_or_create_key(env))) for _ in range(16)]
    for t in threads: t.start()
    for t in threads: t.join()
    assert len(got) == 16 and len(set(got)) == 1 and KEY_RE.fullmatch(got[0])


def test_no_key_when_the_state_dir_cannot_be_used(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert load_or_create_key({"XDG_STATE_HOME": str(blocker)}) is None


def test_no_key_when_home_cannot_be_resolved(monkeypatch):
    def boom():
        raise RuntimeError("no home")
    monkeypatch.setattr(Path, "home", staticmethod(boom))
    assert load_or_create_key({}) is None


def test_existing_directory_is_tightened_to_private(tmp_path):
    env = {"XDG_STATE_HOME": str(tmp_path)}
    path = key_path(env)
    path.parent.mkdir(parents=True)
    path.parent.chmod(0o755)
    assert load_or_create_key(env)
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


K = "K" * 43


def fetch(port, path="/"):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as res:
            return res.status, dict(res.headers), res.read().decode()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), err.read().decode()


def refused(port):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        return False
    except OSError:
        return True


def test_render_store_embeds_key_and_loads_nothing_external():
    html = render_store(K)
    start = html.index('id="bp-store-config">') + len('id="bp-store-config">')
    assert json.loads(html[start:html.index("</script>", start)]) == {"key": K, "v": 1}
    assert "http://" not in html and "https://" not in html and " src=" not in html and " href=" not in html


def test_listener_serves_the_store_page(free_port):
    port = free_port()
    s = StoreListener("127.0.0.1", port, K)
    assert s.ensure() is True and s.holding is True
    status, headers, body = fetch(port)
    assert status == 200 and K in body and 'id="bp-store-config"' in body
    assert headers["Cache-Control"] == "no-store"
    assert headers["Content-Security-Policy"] == "default-src 'none'; script-src 'unsafe-inline'"
    assert fetch(port, "/?x=1")[0] == 200 and fetch(port, "/nope")[0] == 404
    s.close(); s.close()
    assert s.holding is False and refused(port)


def test_listener_binds_without_a_name_lookup(free_port, monkeypatch):
    def lookup(*args):
        raise AssertionError(f"name lookup while binding: {args!r}")
    monkeypatch.setattr(socket, "getfqdn", lookup)
    s = StoreListener("127.0.0.1", free_port(), K)
    try:
        assert s.ensure() is True and s.holding is True
    finally:
        s.close()


def test_second_listener_stays_out_then_takes_over(free_port):
    port = free_port()
    a, b = StoreListener("127.0.0.1", port, K), StoreListener("127.0.0.1", port, K)
    assert a.ensure() is True and b.ensure() is False and b.holding is False
    fetch(port)  # leaves a just-closed connection behind, as a real page load does
    a.close()
    assert b.ensure() is True and fetch(port)[0] == 200
    b.close()


def test_foreign_listener_is_left_alone_and_never_hangs(free_port):
    port = free_port()
    foreign = socket.socket()
    foreign.bind(("127.0.0.1", port)); foreign.listen(1)  # accepts at TCP level, never answers
    try:
        s = StoreListener("127.0.0.1", port, K)
        started = time.monotonic()
        assert s.ensure() is False and s.holding is False
        assert time.monotonic() - started < 1.5
        s.close()
    finally:
        foreign.close()
