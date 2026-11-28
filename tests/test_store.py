import re
import stat
import threading
from pathlib import Path

import pytest

from bp.store import key_path, load_or_create_key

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
