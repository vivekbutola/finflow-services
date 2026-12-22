import uuid
from decimal import Decimal

import pytest
from httpx import AsyncClient

from app.providers.mock_provider import MockPaymentProvider
from tests.conftest import FakeTransactionServiceClient, FakeWalletServiceClient, auth_headers

pytestmark = pytest.mark.asyncio


def _add_money_payload(amount: str = "500.00") -> dict:
    return {"payment_type": "ADD_MONEY", "amount": amount, "currency": "INR"}


async def _confirm_via_webhook(client: AsyncClient, provider_payment_id: str, status) -> None:
    """Simulates the provider delivering a signed webhook -- the only
    legitimate way a payment reaches SUCCEEDED in this flow (never a
    client-side redirect)."""
    provider = MockPaymentProvider()
    raw_body, headers = provider.build_webhook_request(
        provider_payment_id=provider_payment_id, status=status
    )
    response = await client.post(
        "/api/v1/webhooks/mock",
        content=raw_body,
        headers={**headers, "content-type": "application/json"},
    )
    assert response.status_code == 200


# --- Scenario 1: successful add-money payment ------------------------------


async def test_successful_add_money_credits_wallet(
    client: AsyncClient, fake_wallet_client: FakeWalletServiceClient
) -> None:
    user_id = uuid.uuid4()
    headers = auth_headers(user_id)

    created = await client.post(
        "/api/v1/payments", headers=headers, json=_add_money_payload("500.00")
    )
    assert created.status_code == 201
    body = created.json()
    assert body["status"] in ("CREATED", "PENDING")
    assert body["checkout_url"] is not None

    from app.providers.mock_provider import ProviderPaymentStatus

    await _confirm_via_webhook(client, body["provider_payment_id"], ProviderPaymentStatus.SUCCEEDED)

    final = await client.get(f"/api/v1/payments/{body['id']}", headers=headers)
    assert final.status_code == 200
    assert final.json()["status"] == "SUCCEEDED"
    assert fake_wallet_client.balances[user_id] == Decimal("500.00")


async def test_successful_add_money_records_external_transaction(
    client: AsyncClient, fake_transaction_client: FakeTransactionServiceClient
) -> None:
    user_id = uuid.uuid4()
    headers = auth_headers(user_id)
    created = await client.post(
        "/api/v1/payments", headers=headers, json=_add_money_payload("100.00")
    )
    body = created.json()

    from app.providers.mock_provider import ProviderPaymentStatus

    await _confirm_via_webhook(client, body["provider_payment_id"], ProviderPaymentStatus.SUCCEEDED)

    assert len(fake_transaction_client.calls) == 1
    assert fake_transaction_client.calls[0]["direction"] == "CREDIT"


# --- Scenario 2: failed add-money payment (provider decline) ----------------


async def test_add_money_declined_by_provider(
    client: AsyncClient, fake_wallet_client: FakeWalletServiceClient
) -> None:
    user_id = uuid.uuid4()
    headers = auth_headers(user_id)

    # Last two minor-unit digits == 99 -> mock provider declines immediately.
    response = await client.post(
        "/api/v1/payments", headers=headers, json=_add_money_payload("10.99")
    )
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "FAILED"
    assert body["failure_code"] == "MOCK_DECLINED"
    assert fake_wallet_client.balances.get(user_id, Decimal("0")) == Decimal("0")


# --- Scenario 5: provider timeout -------------------------------------------


async def test_add_money_provider_timeout_remains_pending(client: AsyncClient) -> None:
    headers = auth_headers()
    # Last two minor-unit digits == 98 -> mock provider times out.
    response = await client.post(
        "/api/v1/payments", headers=headers, json=_add_money_payload("10.98")
    )
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "PENDING"
    assert body["failure_code"] is None


# --- Scenario 3: duplicate payment initiation (idempotency) -----------------


async def test_duplicate_payment_initiation_with_same_idempotency_key_replays(
    client: AsyncClient, fake_wallet_client: FakeWalletServiceClient
) -> None:
    user_id = uuid.uuid4()
    headers = {**auth_headers(user_id), "Idempotency-Key": str(uuid.uuid4())}
    payload = _add_money_payload("250.00")

    first = await client.post("/api/v1/payments", headers=headers, json=payload)
    assert first.status_code == 201
    second = await client.post("/api/v1/payments", headers=headers, json=payload)
    assert second.status_code == 201

    assert first.json()["id"] == second.json()["id"]
    assert first.json()["payment_reference"] == second.json()["payment_reference"]


async def test_same_idempotency_key_with_different_payload_is_rejected(client: AsyncClient) -> None:
    headers = {**auth_headers(), "Idempotency-Key": str(uuid.uuid4())}
    first = await client.post(
        "/api/v1/payments", headers=headers, json=_add_money_payload("250.00")
    )
    assert first.status_code == 201

    second = await client.post(
        "/api/v1/payments", headers=headers, json=_add_money_payload("999.00")
    )
    assert second.status_code == 409
    assert second.json()["type"] == "https://errors.finflow.com/idempotency_key_conflict"


# --- Scenario 6: provider success followed by Wallet Service failure --------


async def test_wallet_credit_failure_after_provider_success_leaves_payment_recoverable(
    client: AsyncClient, fake_wallet_client: FakeWalletServiceClient
) -> None:
    user_id = uuid.uuid4()
    headers = auth_headers(user_id)
    created = await client.post(
        "/api/v1/payments", headers=headers, json=_add_money_payload("300.00")
    )
    body = created.json()

    # Wallet becomes frozen between provider confirmation and wallet credit.
    fake_wallet_client.frozen_users.add(user_id)

    from app.providers.mock_provider import ProviderPaymentStatus

    # Must not 500 -- the webhook handler catches the downstream AppException
    # and acknowledges the webhook; the payment is left in a durable,
    # recoverable (non-SUCCEEDED) state rather than silently marked SUCCEEDED.
    await _confirm_via_webhook(client, body["provider_payment_id"], ProviderPaymentStatus.SUCCEEDED)

    final = await client.get(f"/api/v1/payments/{body['id']}", headers=headers)
    assert final.json()["status"] != "SUCCEEDED"
    assert fake_wallet_client.balances.get(user_id, Decimal("0")) == Decimal("0")


# --- Scenario 4 + 12: webhook duplicate delivery / invalid signature --------


async def test_duplicate_webhook_delivery_does_not_double_credit(
    client: AsyncClient, fake_wallet_client: FakeWalletServiceClient
) -> None:
    user_id = uuid.uuid4()
    headers = auth_headers(user_id)
    created = await client.post(
        "/api/v1/payments", headers=headers, json=_add_money_payload("150.00")
    )
    body = created.json()

    provider = MockPaymentProvider()
    from app.providers.mock_provider import ProviderPaymentStatus

    raw_body, hdrs = provider.build_webhook_request(
        provider_payment_id=body["provider_payment_id"],
        status=ProviderPaymentStatus.SUCCEEDED,
        event_id="evt_fixed_123",
    )
    first = await client.post(
        "/api/v1/webhooks/mock",
        content=raw_body,
        headers={**hdrs, "content-type": "application/json"},
    )
    second = await client.post(
        "/api/v1/webhooks/mock",
        content=raw_body,
        headers={**hdrs, "content-type": "application/json"},
    )
    assert first.status_code == 200
    assert second.status_code == 200

    assert fake_wallet_client.balances[user_id] == Decimal("150.00")


async def test_invalid_webhook_signature_is_rejected(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/webhooks/mock",
        content=b'{"event_id": "evt_1", "event_type": "x", "status": "SUCCEEDED"}',
        headers={"x-mock-signature": "not-a-valid-signature", "content-type": "application/json"},
    )
    assert response.status_code == 401
    assert response.json()["type"] == "https://errors.finflow.com/invalid_webhook_signature"


# --- Scenario 13: unauthorized payment access -------------------------------


async def test_user_cannot_access_another_users_payment(client: AsyncClient) -> None:
    owner_headers = auth_headers()
    created = await client.post(
        "/api/v1/payments", headers=owner_headers, json=_add_money_payload("50.00")
    )
    payment_id = created.json()["id"]

    other_user_headers = auth_headers()
    response = await client.get(f"/api/v1/payments/{payment_id}", headers=other_user_headers)
    assert response.status_code == 404
    assert response.json()["type"] == "https://errors.finflow.com/payment_not_found"


async def test_payments_require_auth(client: AsyncClient) -> None:
    response = await client.post("/api/v1/payments", json=_add_money_payload())
    assert response.status_code in (401, 403)


# --- Cancel ------------------------------------------------------------------


async def test_cancel_pending_payment(client: AsyncClient) -> None:
    headers = auth_headers()
    created = await client.post(
        "/api/v1/payments", headers=headers, json=_add_money_payload("75.00")
    )
    payment_id = created.json()["id"]

    response = await client.post(f"/api/v1/payments/{payment_id}/cancel", headers=headers)
    assert response.status_code == 200
    assert response.json()["status"] == "CANCELLED"


async def test_cannot_cancel_a_failed_payment(client: AsyncClient) -> None:
    headers = auth_headers()
    created = await client.post(
        "/api/v1/payments", headers=headers, json=_add_money_payload("10.99")
    )
    assert created.json()["status"] == "FAILED"
    payment_id = created.json()["id"]

    response = await client.post(f"/api/v1/payments/{payment_id}/cancel", headers=headers)
    assert response.status_code == 409
    assert response.json()["type"] == "https://errors.finflow.com/payment_not_cancellable"


# --- Withdrawal (no payout-capable provider configured) ----------------------


async def test_withdrawal_rejected_without_payout_capable_provider(client: AsyncClient) -> None:
    headers = auth_headers()
    payload = {"payment_type": "WITHDRAWAL", "amount": "500.00", "currency": "INR"}
    response = await client.post("/api/v1/payments", headers=headers, json=payload)
    assert response.status_code == 501
    assert response.json()["type"] == "https://errors.finflow.com/provider_does_not_support_payouts"
