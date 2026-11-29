import json
import os
import stat
from pathlib import Path

import pytest

from bp.settings import auto_show, set_auto_show, settings_path, state_dir


def env(tmp_path):
    return {"XDG_STATE_HOME": str(tmp_path)}


def test_paths():
    assert state_dir({"XDG_STATE_HOME": "/s"}) == Path("/s/beautiful-prompter")
    assert settings_path({"HOME": "/h"}) == Path("/h/.local/state/beautiful-prompter/settings.json")


def test_missing_file_is_off(tmp_path):
    assert auto_show(env(tmp_path)) is False


def test_round_trip_and_modes(tmp_path):
    set_auto_show(env(tmp_path), True)
    path = settings_path(env(tmp_path))
    assert auto_show(env(tmp_path)) is True
    assert json.loads(path.read_text()) == {"v": 1, "auto_show": True}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert [p.name for p in path.parent.iterdir()] == ["settings.json"]  # no temp file left
    set_auto_show(env(tmp_path), False)
    assert auto_show(env(tmp_path)) is False


def test_existing_folder_mode_is_left_alone(tmp_path):
    folder = tmp_path / "beautiful-prompter"
    folder.mkdir()
    os.chmod(folder, 0o755)
    set_auto_show(env(tmp_path), True)
    assert stat.S_IMODE(folder.stat().st_mode) == 0o755


def test_off_without_a_file_writes_none(tmp_path):
    set_auto_show(env(tmp_path), False)
    assert not settings_path(env(tmp_path)).exists()


@pytest.mark.parametrize("content", [b"", b"not json", b"[]", b'{"auto_show": "yes"}', b'{"auto_show": 1}', b"\xff\xfe"])
def test_anything_else_is_off(tmp_path, content):
    path = settings_path(env(tmp_path))
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    assert auto_show(env(tmp_path)) is False


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_an_unreadable_file_is_off(tmp_path):
    path = settings_path(env(tmp_path))
    path.parent.mkdir(parents=True)
    path.write_text('{"v": 1, "auto_show": true}')
    os.chmod(path, 0)
    try:
        assert auto_show(env(tmp_path)) is False
    finally:
        os.chmod(path, 0o600)


def test_a_directory_in_its_place_is_off(tmp_path):
    settings_path(env(tmp_path)).mkdir(parents=True)
    assert auto_show(env(tmp_path)) is False


def test_no_home_is_off_and_saving_raises_oserror(monkeypatch):
    def no_home():
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(Path, "home", staticmethod(no_home))
    assert auto_show({}) is False
    with pytest.raises(OSError):
        set_auto_show({}, True)
