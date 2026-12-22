import uuid

import pytest
from httpx import AsyncClient

from app.providers.mock_provider import MockPaymentProvider, ProviderPaymentStatus
from tests.conftest import auth_headers

pytestmark = pytest.mark.asyncio


async def _succeeded_payment(
    client: AsyncClient, user_id: uuid.UUID, amount: str = "1000.00"
) -> dict:
    headers = auth_headers(user_id)
    created = await client.post(
        "/api/v1/payments",
        headers=headers,
        json={"payment_type": "ADD_MONEY", "amount": amount, "currency": "INR"},
    )
    body = created.json()
    raw_body, hdrs = MockPaymentProvider().build_webhook_request(
        provider_payment_id=body["provider_payment_id"], status=ProviderPaymentStatus.SUCCEEDED
    )
    resp = await client.post(
        "/api/v1/webhooks/mock",
        content=raw_body,
        headers={**hdrs, "content-type": "application/json"},
    )
    assert resp.status_code == 200
    final = await client.get(f"/api/v1/payments/{body['id']}", headers=headers)
    assert final.json()["status"] == "SUCCEEDED"
    return final.json()


async def test_full_refund(client: AsyncClient) -> None:
    user_id = uuid.uuid4()
    payment = await _succeeded_payment(client, user_id, "1000.00")
    headers = auth_headers(user_id)

    response = await client.post(
        f"/api/v1/payments/{payment['id']}/refunds", headers=headers, json={}
    )
    assert response.status_code == 201
    assert response.json()["status"] == "SUCCEEDED"
    assert response.json()["amount"] == "1000.00"

    status = await client.get(f"/api/v1/payments/{payment['id']}", headers=headers)
    assert status.json()["status"] == "REFUNDED"


async def test_partial_refund_then_remainder(client: AsyncClient) -> None:
    user_id = uuid.uuid4()
    payment = await _succeeded_payment(client, user_id, "1000.00")
    headers = auth_headers(user_id)

    first = await client.post(
        f"/api/v1/payments/{payment['id']}/refunds",
        headers=headers,
        json={"amount": "300.00", "reason": "partial"},
    )
    assert first.status_code == 201
    mid = await client.get(f"/api/v1/payments/{payment['id']}", headers=headers)
    assert mid.json()["status"] == "PARTIALLY_REFUNDED"

    second = await client.post(
        f"/api/v1/payments/{payment['id']}/refunds", headers=headers, json={}
    )
    assert second.status_code == 201
    assert second.json()["amount"] == "700.00"
    end = await client.get(f"/api/v1/payments/{payment['id']}", headers=headers)
    assert end.json()["status"] == "REFUNDED"

    listing = await client.get(f"/api/v1/payments/{payment['id']}/refunds", headers=headers)
    assert len(listing.json()["items"]) == 2


async def test_refund_exceeding_payment_amount_rejected(client: AsyncClient) -> None:
    user_id = uuid.uuid4()
    payment = await _succeeded_payment(client, user_id, "1000.00")
    headers = auth_headers(user_id)

    response = await client.post(
        f"/api/v1/payments/{payment['id']}/refunds", headers=headers, json={"amount": "1000.50"}
    )
    assert response.status_code == 422
    assert response.json()["type"] == "https://errors.finflow.com/refund_amount_exceeds_payment"


async def test_cumulative_refunds_cannot_exceed_payment(client: AsyncClient) -> None:
    user_id = uuid.uuid4()
    payment = await _succeeded_payment(client, user_id, "1000.00")
    headers = auth_headers(user_id)

    await client.post(
        f"/api/v1/payments/{payment['id']}/refunds", headers=headers, json={"amount": "800.00"}
    )
    response = await client.post(
        f"/api/v1/payments/{payment['id']}/refunds", headers=headers, json={"amount": "300.00"}
    )
    assert response.status_code == 422


async def test_refund_provider_decline_restores_payment_status(client: AsyncClient) -> None:
    user_id = uuid.uuid4()
    payment = await _succeeded_payment(client, user_id, "1000.00")
    headers = auth_headers(user_id)

    # 100.99 -> provider refund decline sentinel (...99).
    response = await client.post(
        f"/api/v1/payments/{payment['id']}/refunds", headers=headers, json={"amount": "100.99"}
    )
    assert response.status_code == 201
    assert response.json()["status"] == "FAILED"

    status = await client.get(f"/api/v1/payments/{payment['id']}", headers=headers)
    assert status.json()["status"] == "SUCCEEDED"


async def test_cannot_refund_unsucceeded_payment(client: AsyncClient) -> None:
    headers = auth_headers()
    created = await client.post(
        "/api/v1/payments",
        headers=headers,
        json={"payment_type": "ADD_MONEY", "amount": "50.00", "currency": "INR"},
    )
    response = await client.post(
        f"/api/v1/payments/{created.json()['id']}/refunds", headers=headers, json={}
    )
    assert response.status_code == 409
    assert response.json()["type"] == "https://errors.finflow.com/payment_not_refundable"


async def test_other_user_cannot_refund_payment(client: AsyncClient) -> None:
    owner = uuid.uuid4()
    payment = await _succeeded_payment(client, owner)
    response = await client.post(
        f"/api/v1/payments/{payment['id']}/refunds", headers=auth_headers(), json={}
    )
    assert response.status_code == 404


async def test_get_refund_by_id(client: AsyncClient) -> None:
    user_id = uuid.uuid4()
    payment = await _succeeded_payment(client, user_id)
    headers = auth_headers(user_id)
    refund = (
        await client.post(f"/api/v1/payments/{payment['id']}/refunds", headers=headers, json={})
    ).json()

    fetched = await client.get(f"/api/v1/refunds/{refund['id']}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == refund["id"]

    other = await client.get(f"/api/v1/refunds/{refund['id']}", headers=auth_headers())
    assert other.status_code == 404
