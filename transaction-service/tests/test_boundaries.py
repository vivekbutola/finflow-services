import uuid
from decimal import Decimal
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy.exc import IntegrityError

from app.core.exceptions import WalletOperationUnknownError, WalletOwnershipError
from app.repositories.transaction_repository import TransactionRepository
from app.services.wallet_client import WalletServiceClient
from tests.conftest import RECIPIENT, SENDER, auth_headers

URL = "/api/v1/transactions"
PAYLOAD = dict(reference_id="r" * 100, from_wallet_id="WAL-111111111111",
               to_wallet_id="WAL-222222222222", currency="INR", amount="10.00")


async def send(client, actor=SENDER):
    return await client.post(URL + "/transfer", headers=auth_headers(actor), json=PAYLOAD)


async def test_participant_visibility_and_reversal(client, fake_wallet_client):
    fake_wallet_client.seed(PAYLOAD["from_wallet_id"], Decimal("20"))
    tx = (await send(client)).json()
    path = URL + "/" + tx["id"]
    stranger = uuid.uuid4()
    assert (await send(client, stranger)).status_code == 409
    for actor, total in [(SENDER, 1), (RECIPIENT, 1), (stranger, 0)]:
        headers = auth_headers(actor)
        result = await client.get(URL, headers=headers, params={"wallet_id": PAYLOAD["to_wallet_id"]})
        assert result.json()["total"] == len(result.json()["items"]) == total
        assert (await client.get(path, headers=headers)).status_code == (200 if total else 404)
    for actor, code in [(stranger, 404), (SENDER, 403), (RECIPIENT, 200)]:
        result = await client.post(path + "/reverse", headers=auth_headers(actor))
        assert result.status_code == code
    assert len(fake_wallet_client.calls) == 4


@pytest.mark.parametrize("operation", ["debit", "credit"])
async def test_unknown_never_refunds_or_reexecutes(client, fake_wallet_client, operation):
    wallet = fake_wallet_client
    wallet.seed(PAYLOAD["from_wallet_id"], Decimal("20"))
    failing = AsyncMock(side_effect=WalletOperationUnknownError())
    setattr(wallet, operation, failing)
    for _ in range(2):
        tx = (await send(client)).json()
        assert tx["status"] == "PENDING"
        assert "manual_reconciliation" in tx["failure_reason"]
    failing.assert_awaited_once()
    assert len(wallet.calls) == (1 if operation == "credit" else 0)


async def test_wrong_owner_denied_on_replay(client, fake_wallet_client):
    fake_wallet_client.debit = AsyncMock(side_effect=WalletOwnershipError())
    for _ in range(2):
        assert (await send(client)).status_code == 403
    fake_wallet_client.debit.assert_awaited_once()


async def test_concurrent_insert_loser_reloads_winner(client, fake_wallet_client, monkeypatch):
    fake_wallet_client.seed(PAYLOAD["from_wallet_id"], Decimal("20"))
    winner = (await send(client)).json()
    original = TransactionRepository.get_by_reference_id
    reads = 0

    async def read(repo, key):
        nonlocal reads
        reads += 1
        return None if reads == 1 else await original(repo, key)

    monkeypatch.setattr(TransactionRepository, "get_by_reference_id", read)
    monkeypatch.setattr(TransactionRepository, "create", AsyncMock(
        side_effect=IntegrityError("insert", {}, Exception())))
    assert (await send(client)).json()["id"] == winner["id"]
    assert len(fake_wallet_client.calls) == 2


@pytest.mark.parametrize("mode", ["success", "bad_owner", "timeout", "mismatch", "denied"])
async def test_wallet_wire_contract(monkeypatch, mode):
    client = WalletServiceClient()
    client._base_url = "https://wallet.invalid"
    client._api_key = "synthetic"
    source = PAYLOAD["from_wallet_id"]

    async def post(self, url, json, headers):
        assert url == f"https://wallet.invalid/internal/v1/wallets/{source}/debit"
        assert headers["X-Internal-Api-Key"] == "synthetic"
        assert json == dict(actor_user_id=str(SENDER), amount="10.00", currency="INR", reference_id="tx")
        if mode == "timeout":
            raise httpx.ReadTimeout("synthetic")
        if mode == "denied":
            return httpx.Response(403, json={"type": "https://errors.finflow.com/wallet_ownership_violation"})
        return httpx.Response(200, json={
            "owner_user_id": str(RECIPIENT if mode == "bad_owner" else SENDER),
            "wallet_id": source, "currency": "INR", "replayed": True,
            "ledger_entry": {"reference_id": "tx", "entry_type": "DEBIT",
                             "amount": "12" if mode == "mismatch" else "10"},
        })

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    request = client.debit(source, Decimal("10.00"), "tx", actor_user_id=SENDER)
    if mode == "success":
        await request
    else:
        with pytest.raises(WalletOwnershipError if mode == "denied" else WalletOperationUnknownError):
            await request


async def test_credit_uses_internal_recipient_identity(monkeypatch):
    client = WalletServiceClient()
    client._base_url = "https://wallet.invalid"
    client._api_key = "synthetic"
    dest = PAYLOAD["to_wallet_id"]

    async def post(self, url, json, headers):
        assert url.endswith(f"/internal/v1/wallets/{dest}/credit")
        assert json == dict(amount="10.00", currency="INR", reference_id="tx")
        return httpx.Response(200, json={
            "owner_user_id": str(RECIPIENT), "wallet_id": dest,
            "currency": "INR", "replayed": False,
            "ledger_entry": {"reference_id": "tx", "entry_type": "CREDIT", "amount": "10"},
        })

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    assert await client.credit(dest, Decimal("10.00"), "tx") == RECIPIENT


async def test_uncertain_return_cannot_debit_twice(client, fake_wallet_client):
    fake_wallet_client.seed(PAYLOAD["from_wallet_id"], Decimal("20"))
    tx = (await send(client)).json()
    fake_wallet_client.credit = AsyncMock(side_effect=WalletOperationUnknownError())
    path = f"{URL}/{tx['id']}/reverse"
    first = await client.post(path, headers=auth_headers(RECIPIENT))
    assert first.json()["status"] == "PENDING"
    second = await client.post(path, headers=auth_headers(RECIPIENT))
    assert second.status_code == 409
    assert len(fake_wallet_client.calls) == 3


async def test_event_history_is_scoped_and_redacted(client, fake_wallet_client):
    fake_wallet_client.seed(PAYLOAD["from_wallet_id"], Decimal("20"))
    tx = (await send(client)).json()
    path = URL + "/" + tx["id"] + "/events"
    assert (await client.get(path, headers=auth_headers(uuid.uuid4()))).status_code == 404
    events = (await client.get(path, headers=auth_headers(RECIPIENT))).json()
    assert events[-1]["action"] == "TRANSFER_COMPLETED"
    assert all(set(entry) == {"id", "action", "timestamp"} for entry in events)
