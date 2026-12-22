import uuid
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.exceptions import (
    WalletOwnershipError,
    InsufficientBalanceError,
    IdempotencyConflictError,
)
from app.db.models.wallet import WalletStatus
from app.db.models.wallet_ledger import LedgerEntryType
from app.services.wallet_service import WalletService


@pytest.fixture
def context():
    session = AsyncMock()
    service = WalletService(session)

    wallet = SimpleNamespace(
        id=uuid.uuid4(),
        wallet_id="WAL-ABCDEF123456",
        user_id=uuid.uuid4(),
        balance=Decimal("1000.00"),
        currency="INR",
        status=WalletStatus.ACTIVE,
    )

    service.wallets = AsyncMock()
    service.ledger = AsyncMock()

    service.wallets.get_for_update_by_wallet_id.return_value = wallet
    service.ledger.get_by_wallet_and_reference.return_value = None

    return service, session, wallet


@pytest.mark.asyncio
async def test_credit(context):
    service, session, wallet = context

    result, _, replayed = await service.credit(
        wallet.wallet_id,
        amount=Decimal("500.00"),
        currency="INR",
        reference_id="TX:CREDIT",
    )

    assert result.balance == Decimal("1500.00")
    assert replayed is False
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_debit(context):
    service, session, wallet = context

    result, _, replayed = await service.debit(
        wallet.wallet_id,
        actor_user_id=wallet.user_id,
        amount=Decimal("500.00"),
        currency="INR",
        reference_id="TX:DEBIT",
    )

    assert result.balance == Decimal("500.00")
    assert replayed is False
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_unauthorized_debit(context):
    service, session, wallet = context

    with pytest.raises(WalletOwnershipError):
        await service.debit(
            wallet.wallet_id,
            actor_user_id=uuid.uuid4(),
            amount=Decimal("500.00"),
            currency="INR",
            reference_id="TX:DEBIT",
        )

    assert wallet.balance == Decimal("1000.00")
    session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_insufficient_balance(context):
    service, session, wallet = context

    with pytest.raises(InsufficientBalanceError):
        await service.debit(
            wallet.wallet_id,
            actor_user_id=wallet.user_id,
            amount=Decimal("1500.00"),
            currency="INR",
            reference_id="TX:DEBIT",
        )

    assert wallet.balance == Decimal("1000.00")
    session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_idempotent_replay(context):
    service, session, wallet = context

    service.ledger.get_by_wallet_and_reference.return_value = (
        SimpleNamespace(
            entry_type=LedgerEntryType.CREDIT,
            amount=Decimal("500.00"),
        )
    )

    result, _, replayed = await service.credit(
        wallet.wallet_id,
        amount=Decimal("500.00"),
        currency="INR",
        reference_id="TX:CREDIT",
    )

    assert result.balance == Decimal("1000.00")
    assert replayed is True
    service.ledger.create.assert_not_awaited()
    service.wallets.save.assert_not_awaited()


@pytest.mark.asyncio
async def test_idempotency_conflict(context):
    service, session, wallet = context

    service.ledger.get_by_wallet_and_reference.return_value = (
        SimpleNamespace(
            entry_type=LedgerEntryType.CREDIT,
            amount=Decimal("500.00"),
        )
    )

    with pytest.raises(IdempotencyConflictError):
        await service.credit(
            wallet.wallet_id,
            amount=Decimal("700.00"),
            currency="INR",
            reference_id="TX:CREDIT",
        )

    assert wallet.balance == Decimal("1000.00")
    session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()
