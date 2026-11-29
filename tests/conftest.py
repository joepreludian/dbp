import pytest


@pytest.fixture(autouse=True)
def _isolated_bp_state(monkeypatch, tmp_path_factory):
    """No test may touch the real state folder."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))
