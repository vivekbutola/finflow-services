from unittest.mock import AsyncMock
from uuid import uuid4

from tests.conftest import headers


def test_probes(client):
    for path in ("/health", "/health/ready", "/metrics"):
        assert client.get(path).status_code == 200


def test_report(client, monkeypatch):
    path = "/api/v1/reports/statements"
    assert client.get(path).status_code == 401
    owner = headers()
    monkeypatch.setattr("app.routes.fetch", AsyncMock(return_value=[
        dict(entry_type="CREDIT", amount="0.10"), dict(entry_type="CREDIT", amount="0.20")]))
    dates = {"start": "2026-01-01", "end": "2026-01-31"}
    report = client.post(path, headers=owner, json=dates).json()
    assert report["credits"] == "0.30"
    assert client.get(path + "/" + report["id"], headers=headers()).status_code == 404
    assert client.get(path, headers=owner).json()[0]["id"] == report["id"]
    dates["end"] = "2025-01-01"
    assert client.post(path, headers=owner, json=dates).status_code == 422
