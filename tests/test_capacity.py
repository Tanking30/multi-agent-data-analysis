"""Cheap boundary tests. evaluation.capacity streams a full-size example separately."""

import pytest
from fastapi.testclient import TestClient

from studio import api, ingest
from studio.provider import Config, Provider
from studio.storage import UserError


def test_capacity_limits():
    assert ingest.MAX_BYTES == api.MAX_BYTES == 1_048_576_000
    assert ingest.MAX_ROWS == 50_000_000
    names = [f"col{i}" for i in range(200)]
    assert ingest._header(names) == names
    with pytest.raises(UserError, match="200"):
        ingest._header([*names, "extra"])


def test_upload_size_guard_and_cleanup(tmp_path, monkeypatch):
    data = b"key,qty\nA,1\n"
    app = api.create_app(tmp_path, Provider(Config()))
    with TestClient(app, base_url="http://127.0.0.1", headers={"x-workbench": "1"}) as client:
        endpoint = "/api/files?name=abc.csv"
        too_big = client.post(endpoint, content=data, headers={"content-length": "1048576001"})
        assert too_big.status_code == 400 and "1000 MiB" in too_big.json()["error"]
        monkeypatch.setattr(api, "MAX_BYTES", len(data))
        monkeypatch.setattr(ingest, "MAX_BYTES", len(data))
        req = client.build_request("POST", endpoint, content=data + b"x")
        del req.headers["content-length"]
        assert client.send(req).status_code == 400
        assert not list((tmp_path / "files").iterdir())
        result = client.post(endpoint, content=data)
        assert result.status_code == 200
        assert client.post(endpoint, content=data).json() == result.json()
        stored = tmp_path / "files" / result.json()["file"]
        assert list(stored.parent.iterdir()) == [stored]
        assert stored.read_bytes() == data


def test_csv_row_limits_do_not_truncate(job, monkeypatch):
    monkeypatch.setattr(ingest, "MAX_ROWS", 2)
    path = job.ws.home / "table.csv"
    path.write_bytes(b"val\nA\nB\n")
    assert ingest.scan(job, ingest.stage(job.ws, path))["rows"] == 2
    path.write_bytes(b"val\nA\nB\nC\n")
    with pytest.raises(UserError, match="5000 万行"):
        ingest.scan(job, ingest.stage(job.ws, path))
    assert len(list(job.ws.tables.glob("*.duckdb"))) == 1
