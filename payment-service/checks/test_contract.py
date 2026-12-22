"""Run from payment-service with python -m unittest discover -s checks."""
import os
import secrets
import time
import unittest
import uuid
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import jwt

os.environ.update(
    JWT_SECRET_KEY=secrets.token_hex(32), JWT_ISSUER="auth-service", JWT_AUDIENCE="fintech-platform",  # gitleaks:allow
    DATABASE_URL="postgresql+asyncpg://localhost/unused", WALLET_SERVICE_BASE_URL="https://wallet.invalid",
    WALLET_SERVICE_INTERNAL_API_KEY=secrets.token_hex(32), PAYMENT_PROVIDER_WEBHOOK_SECRET=secrets.token_hex(32),
)
from app.clients.wallet_client import WalletServiceClient
from app.core.exceptions import (
    AppException, IdempotencyKeyReusedWithDifferentPayloadError, IdempotentRequestInProgressError,
    InvalidWebhookSignatureError, MalformedWebhookPayloadError, PaymentAccessDeniedError,
    ProviderTimeoutError, WalletServiceUnavailableError, InsufficientFundsError,
)
from app.core.security import decode_access_token, extract_auth_user_id
from app.core.settlement import execute_refund, require_replay, ReviewRequired
from app.providers.base import ProviderPaymentStatus, ProviderRefundStatus
from app.providers.mock_provider import MockPaymentProvider


class Contract(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.uid = uuid.uuid4()
        self.wallet = "WAL-0123456789AB"
        self.provider = MockPaymentProvider()
        self.client = WalletServiceClient("synthetic")
        self.payment = SimpleNamespace(user_id=self.uid, wallet_id=self.wallet,
                                       provider_payment_id="mock", currency="INR")
        self.amount = Decimal("10.00")

    def test_access(self):
        claims = dict(sub=str(self.uid), exp=int(time.time())+120, type="access",
                      aud="fintech-platform", iss="auth-service")
        def verify(body, key=os.environ["JWT_SECRET_KEY"]):
            return extract_auth_user_id(decode_access_token(jwt.encode(body,key,algorithm="HS256")))
        self.assertEqual(verify(claims),self.uid)
        for key in claims:
            with self.assertRaises(AppException):
                verify({k:v for k,v in claims.items() if k!=key})
        for change in [dict(exp=1),dict(type="refresh"),dict(sub="bad"),dict(iss="other"),dict(aud="other")]:
            with self.assertRaises(AppException):
                verify(claims|change)
        with self.assertRaises(AppException):
            verify(claims,secrets.token_hex(32))

    def test_signature(self):
        body, headers = self.provider.build_webhook_request(provider_payment_id="mock",status=ProviderPaymentStatus.SUCCEEDED)
        parse = self.provider.verify_and_parse_webhook
        self.assertEqual(parse(raw_body=body,headers=headers).status,ProviderPaymentStatus.SUCCEEDED)
        with self.assertRaises(InvalidWebhookSignatureError):
            parse(raw_body=body+b' ',headers=headers)
        with self.assertRaises(MalformedWebhookPayloadError):
            parse(raw_body=b'{}',headers={"x-mock-signature":self.provider.sign(b'{}')})

    def test_replay(self):
        record = SimpleNamespace(user_id=self.uid,request_fingerprint="a",status="COMPLETED",response_body={})
        require_replay(record,self.uid,"a")
        for uid,fp in [(uuid.uuid4(),"a"),(self.uid,"b")]:
            with self.assertRaises(IdempotencyKeyReusedWithDifferentPayloadError):
                require_replay(record,uid,fp)
        record.status="IN_PROGRESS"
        with self.assertRaises(IdempotentRequestInProgressError):
            require_replay(record,self.uid,"a")

    async def test_foreign_wallet(self):
        with patch.object(httpx.AsyncClient,"request",return_value=httpx.Response(200,json={"user_id":str(uuid.uuid4())})) as call:
            with self.assertRaises(PaymentAccessDeniedError):
                await self.client.get_wallet(self.uid)
            self.assertEqual(call.call_args.kwargs["headers"],{"Authorization":"Bearer synthetic"})

    async def test_wire(self):
        for op in ("credit","debit"):
            body=dict(wallet_id=self.wallet,owner_user_id=str(self.uid),currency="INR",replayed=True,
                      ledger_entry=dict(amount="10",reference_id="test",entry_type=op.upper()))
            with patch.object(httpx.AsyncClient,"request",return_value=httpx.Response(200,json=body)) as call:
                await getattr(self.client,op)(self.uid,wallet_id=self.wallet,amount=self.amount,reference_id="test")
                args=call.call_args
                self.assertEqual(args.args,("POST","https://wallet.invalid/internal/v1/wallets/"+self.wallet+"/"+op))
                self.assertEqual(list(args.kwargs["headers"]),["X-Internal-Api-Key"])
                self.assertEqual(args.kwargs["json"].get("actor_user_id"),str(self.uid) if op=="debit" else None)

    async def test_unknown(self):
        for response in (httpx.Response(200,json={}),httpx.Response(503,json={}),httpx.ReadTimeout("lost")):
            with patch.object(httpx.AsyncClient,"request",side_effect=[response]):
                with self.assertRaises(WalletServiceUnavailableError):
                    await self.client.credit(self.uid,wallet_id=self.wallet,amount=self.amount,reference_id="test")

    async def test_refund(self):
        wallet=AsyncMock()
        for amount,status in [("5.00",ProviderRefundStatus.SUCCEEDED),("1.99",ProviderRefundStatus.FAILED)]:
            result=await execute_refund(wallet,self.provider,self.payment,amount,Decimal(amount),None)
            self.assertEqual(result.status,status)
        self.assertEqual(wallet.debit.await_count,2)
        wallet.credit.assert_awaited_once_with(self.uid,wallet_id=self.wallet,amount=Decimal("1.99"),reference_id="1.99-RESTORE")

    async def test_uncertain_refund(self):
        wallet,provider=AsyncMock(),AsyncMock()
        provider.initiate_refund.side_effect=ProviderTimeoutError()
        with self.assertRaises(ReviewRequired):
            await execute_refund(wallet,provider,self.payment,"test",self.amount,None)
        wallet.credit.assert_not_awaited()
        for exc,expected in [(WalletServiceUnavailableError(),ReviewRequired),(InsufficientFundsError(),InsufficientFundsError)]:
            wallet.debit.side_effect=exc
            with self.assertRaises(expected):
                await execute_refund(wallet,provider,self.payment,"test",self.amount,None)
        self.assertEqual(provider.initiate_refund.await_count,1)

    async def test_duplicate_webhook(self):
        import json
        from sqlalchemy.exc import IntegrityError
        from app.models.webhook_event import WebhookProcessingStatus
        from app.services.webhook_service import WebhookService

        payments = AsyncMock()
        service = WebhookService(AsyncMock(), payment_service=payments)
        service.webhook_events = AsyncMock()
        service.webhook_events.create.side_effect = IntegrityError(
            None, None, Exception("ux_webhook_events_provider_name_event_id"))
        body, headers = self.provider.build_webhook_request(
            provider_payment_id="mock", status=ProviderPaymentStatus.SUCCEEDED)
        existing = SimpleNamespace(raw_payload=json.loads(body),
                                   processing_status=WebhookProcessingStatus.PROCESSED)
        service.webhook_events.get_by_provider_event_id.return_value = existing
        args = dict(provider=self.provider, raw_body=body, headers=headers)
        self.assertIs(await service.process_webhook(**args), existing)
        existing.raw_payload["provider_payment_id"] = "other"
        with self.assertRaises(MalformedWebhookPayloadError):
            await service.process_webhook(**args)
        payments.confirm_add_money_success.assert_not_awaited()

    async def test_unknown_restoration(self):
        wallet = AsyncMock()
        wallet.credit.side_effect = WalletServiceUnavailableError()
        with self.assertRaisesRegex(ReviewRequired, "REFUND_RESTORE_UNCONFIRMED"):
            await execute_refund(wallet, self.provider, self.payment, "decline", Decimal("1.99"), None)
        wallet.debit.assert_awaited_once()
        wallet.credit.assert_awaited_once()
