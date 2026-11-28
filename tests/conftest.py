import socket

import pytest


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def free_port():
    return _free_port


@pytest.fixture(autouse=True)
def _isolated_bp_state(monkeypatch, tmp_path_factory):
    """No test may touch the real key file or the default store port."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))
    monkeypatch.setenv("BP_STORE_PORT", str(_free_port()))
