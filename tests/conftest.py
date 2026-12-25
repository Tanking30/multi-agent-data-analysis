import pytest

from studio.storage import Workspace
from studio.tasks import Job


@pytest.fixture
def ws(tmp_path):
    return Workspace(tmp_path / "test")


@pytest.fixture
def job(ws):
    return Job(ws, ws.start("scan"), "scan")
