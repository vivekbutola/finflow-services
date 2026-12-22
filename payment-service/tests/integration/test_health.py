import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio


async def test_health(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_liveness(client: AsyncClient) -> None:
    response = await client.get("/health/live")
    assert response.status_code == 200


async def test_readiness_checks_db(client: AsyncClient) -> None:
    response = await client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


async def test_metrics_endpoint_exposes_payment_metrics(client: AsyncClient) -> None:
    response = await client.get("/metrics")
    assert response.status_code == 200
    assert "payment_initiated_total" in response.text
    assert "payment_outcome_total" in response.text
    assert "webhook_received_total" in response.text


async def test_request_id_is_echoed(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert "x-request-id" in response.headers
