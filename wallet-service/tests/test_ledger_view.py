from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.api.v1.endpoints.wallet import ledger


@pytest.mark.asyncio
async def test_statement_by_authenticated_wallet_and_date():
    user, wallet = uuid4(), uuid4()
    service, db = AsyncMock(), AsyncMock()
    service.get_wallet.return_value = SimpleNamespace(id=wallet)
    db.scalars.return_value = []
    assert await ledger(date(2026, 1, 1), date(2026, 1, 31), user, service, db) == []
    service.get_wallet.assert_awaited_once_with(user)
    params = db.scalars.await_args.args[0].compile().params
    assert wallet in params.values()
    assert any(str(v).startswith("2026-02-01") for v in params.values())


@pytest.mark.asyncio
async def test_large_statement_cannot_silently_truncate():
    service, db = AsyncMock(), AsyncMock()
    service.get_wallet.return_value = SimpleNamespace(id=uuid4())
    db.scalars.return_value = [None] * 501
    with pytest.raises(HTTPException) as exc:
        await ledger(None, None, uuid4(), service, db)
    assert exc.value.status_code == 422
