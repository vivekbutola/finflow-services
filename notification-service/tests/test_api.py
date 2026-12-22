from unittest.mock import AsyncMock
from uuid import uuid4

from tests.conftest import headers


def test_probes(client):
    for path in ("/health", "/health/ready", "/metrics"):
        assert client.get(path).status_code == 200


def test_inbox(client, monkeypatch):
    path = "/api/v1/notifications"
    assert client.get(path).status_code == 401
    owner = headers()
    key = str(uuid4())
    tx = dict(id=key, amount="5", initiated_by_user_id=str(uuid4()), status="SUCCESS",
              currency="INR", updated_at="2026-12-01T00:00:00Z")
    monkeypatch.setattr("app.routes.fetch", AsyncMock(return_value={"items": [tx]}))
    assert client.post(path + "/sync", headers=owner).status_code == 200
    assert client.patch(f"{path}/{key}/read", headers=headers()).status_code == 404
    assert client.patch(f"{path}/{key}/read", headers=owner).status_code == 200
    client.post(path + "/sync", headers=owner)
    assert client.get(path, headers=owner).json()[0]["is_read"]
    assert client.get(path, headers=headers()).json() == []
