"""Playground tests: every endpoint in mock and live mode (live with stub models: no weights, no GPU, no network),
the provider adapters against recorded responses (no paid call), the keys never in a response, event or log.

  .venv/Scripts/python.exe -m pytest playground/tests -q
"""
import os
import sys
import tempfile

DATA = tempfile.mkdtemp(prefix="pg-test-")
os.environ["PG_DATA_DIR"] = DATA          # before core.state is imported: config, keys and minimal's data go here
os.environ["PG_DISK_GUARD"] = ""          # the live tests never load a model
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import pytest  # noqa: E402

SECRET = "sk-test-PLAYGROUND-0123456789abcdefXYZ"


@pytest.fixture()
def fresh():
    """A clean config, no keys, an empty event backlog and counters."""
    from core import state
    state.reset_config()
    for p in state.PROVIDERS:
        state.delete_key(p)
    state.BUS.clear()
    state.TALLY.reset()
    yield state
    for p in state.PROVIDERS:
        state.delete_key(p)


@pytest.fixture()
def mock_client(fresh):
    import server
    from fastapi.testclient import TestClient
    server.MOCK = True
    with TestClient(server.app) as c:
        yield c
    from core import mock
    mock.PLAYER.stop()
