from unittest.mock import AsyncMock
from uuid import uuid4

from tests.conftest import headers


def test_probes(client):
    for path in ("/health", "/health/ready", "/metrics"):
        assert client.get(path).status_code == 200


def test_events(client, monkeypatch):
    path = "/api/v1/audit/transactions/" + str(uuid4())
    assert client.get(path).status_code == 401
    owner = headers()
    event = dict(id=str(uuid4()), timestamp="2026-12-01T00:00:00Z", action="TRANSFER_INITIATED")
    monkeypatch.setattr("app.routes.fetch", AsyncMock(return_value=[event]))
    for _ in range(2):
        assert client.post(path + "/sync", headers=owner).status_code == 200
    assert len(client.get(path, headers=owner).json()) == 1
    assert client.get(path, headers=headers()).json() == []
