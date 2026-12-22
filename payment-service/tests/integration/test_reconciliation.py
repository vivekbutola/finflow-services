import uuid
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.providers.mock_provider import MockPaymentProvider, ProviderPaymentStatus
from tests.conftest import TEST_DATABASE_URL, FakeWalletServiceClient, auth_headers

pytestmark = pytest.mark.asyncio


async def test_reconciliation_completes_payment_whose_webhook_was_lost(
    client: AsyncClient, fake_wallet_client: FakeWalletServiceClient, monkeypatch
) -> None:
    user_id = uuid.uuid4()
    headers = auth_headers(user_id)
    created = await client.post(
        "/api/v1/payments",
        headers=headers,
        json={"payment_type": "ADD_MONEY", "amount": "400.00", "currency": "INR"},
    )
    body = created.json()
    assert body["status"] == "PENDING"

    # The provider settles on its side, but its webhook never reaches us:
    # we advance the mock gateway's state directly, bypassing our endpoint.
    provider = MockPaymentProvider()
    raw, hdrs = provider.build_webhook_request(
        provider_payment_id=body["provider_payment_id"], status=ProviderPaymentStatus.SUCCEEDED
    )
    provider.record_settlement(provider.verify_and_parse_webhook(raw_body=raw, headers=hdrs))

    engine = create_async_engine(TEST_DATABASE_URL)
    factory = async_sessionmaker(bind=engine, expire_on_commit=False)

    import app.workers.reconciliation as recon

    monkeypatch.setattr(recon, "AsyncSessionLocal", factory)
    monkeypatch.setattr(recon, "WalletServiceClient", lambda: fake_wallet_client)
    monkeypatch.setattr(settings, "RECONCILIATION_STALE_AFTER_MINUTES", -1)

    summary = await recon.run_reconciliation_sweep()
    await engine.dispose()

    assert summary["resolved_succeeded"] == 1
    assert fake_wallet_client.balances[user_id] == Decimal("400.00")

    final = await client.get(f"/api/v1/payments/{body['id']}", headers=headers)
    assert final.json()["status"] == "SUCCEEDED"

    # Running it again is a safe no-op: no double credit.
    engine = create_async_engine(TEST_DATABASE_URL)
    monkeypatch.setattr(
        recon, "AsyncSessionLocal", async_sessionmaker(bind=engine, expire_on_commit=False)
    )
    await recon.run_reconciliation_sweep()
    await engine.dispose()
    assert fake_wallet_client.balances[user_id] == Decimal("400.00")
