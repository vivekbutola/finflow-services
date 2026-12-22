import uuid
from sqlalchemy.exc import IntegrityError

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    AppException,
    WalletOperationUnknownError,
    WalletIdempotencyConflictError,
    WalletOwnershipError,
    DuplicateTransactionReferenceError,
    ReversalFailedError,
    TransactionNotFoundError,
    TransactionNotReversibleError,
)
from app.core.logging import get_logger
from app.core.metrics import transaction_reversal_total, transaction_transfer_total
from app.db.models.transaction import Transaction, TransactionStatus
from app.repositories.audit_repository import TransactionAuditRepository
from app.repositories.transaction_repository import TransactionRepository
from app.schemas.transaction import TransferRequest
from app.services.wallet_client import WalletServiceClient

logger = get_logger(__name__)

_UNCERTAIN = (WalletOperationUnknownError, WalletIdempotencyConflictError)


def _replay(existing: Transaction, actor: uuid.UUID, payload: TransferRequest) -> Transaction:
    if (
        existing.initiated_by_user_id != actor
        or existing.amount != payload.amount
        or existing.currency != payload.currency
        or existing.from_wallet_id != payload.from_wallet_id
        or existing.to_wallet_id != payload.to_wallet_id
    ):
        raise DuplicateTransactionReferenceError()
    if existing.failure_reason == "wallet_ownership_violation":
        raise WalletOwnershipError()
    return existing


class TransactionService:
    """Orchestrates wallet-to-wallet transfers as a two-phase saga against
    wallet-service, with the local `transactions`/`transaction_audit`
    tables as the durable system of record for what was attempted and what
    happened. wallet-service's own per-wallet row lock plus ledger
    idempotency (see WalletServiceClient) is what actually guarantees a
    correct balance; this service's job is orchestration, auditability, and
    giving callers a single transaction resource to query and reverse.
    """

    def __init__(self, session: AsyncSession, wallet_client: WalletServiceClient | None = None) -> None:
        self._session = session
        self.transactions = TransactionRepository(session)
        self.audit = TransactionAuditRepository(session)
        self.wallet_client = wallet_client or WalletServiceClient()

    # ----------------------------------------------------------------
    # transfer_funds
    # ----------------------------------------------------------------

    async def transfer_funds(
        self, initiated_by_user_id: uuid.UUID, payload: TransferRequest
    ) -> Transaction:
        existing = await self.transactions.get_by_reference_id(payload.reference_id)
        if existing is not None:
            return _replay(existing, initiated_by_user_id, payload)

        try:
            transaction = await self.transactions.create(
                reference_id=payload.reference_id,
                from_wallet_id=payload.from_wallet_id,
                to_wallet_id=payload.to_wallet_id,
                amount=payload.amount,
                currency=payload.currency,
                initiated_by_user_id=initiated_by_user_id,
                status=TransactionStatus.PENDING,
            )
        except IntegrityError:
            # The unique index arbitrates concurrent first requests.
            await self._session.rollback()
            winner = await self.transactions.get_by_reference_id(payload.reference_id)
            if winner is None:
                raise
            return _replay(winner, initiated_by_user_id, payload)

        await self.audit.log(
            transaction_id=transaction.id,
            action="TRANSFER_INITIATED",
            metadata={
                "from_wallet_id": str(payload.from_wallet_id),
                "to_wallet_id": str(payload.to_wallet_id),
                "amount": str(payload.amount),
                "currency": payload.currency,
            },
        )
        await self._session.commit()

        logger.info(
            "transfer_initiated",
            extra={"transaction_id": str(transaction.id), "reference_id": transaction.reference_id},
        )

        # --- Phase 1: debit the source wallet -----------------------------
        try:
            await self.wallet_client.debit(
                payload.from_wallet_id, payload.amount, f"TX-{transaction.id}-DEBIT",
                actor_user_id=initiated_by_user_id, currency=payload.currency,
            )
        except WalletOwnershipError:
            await self._fail(transaction, action="DEBIT_DENIED", reason="wallet_ownership_violation")
            raise
        except _UNCERTAIN:
            await self._review(transaction, "DEBIT_UNCONFIRMED")
            return transaction
        except AppException as exc:
            await self._fail(transaction, action="DEBIT_FAILED", reason=str(exc.detail))
            transaction_transfer_total.labels(outcome="failed").inc()
            return transaction

        await self.audit.log(transaction_id=transaction.id, action="DEBIT_SUCCEEDED")
        await self._session.commit()

        # --- Phase 2: credit the destination wallet ------------------------
        try:
            transaction.recipient_user_id = await self.wallet_client.credit(
                payload.to_wallet_id, payload.amount, f"TX-{transaction.id}-CREDIT",
                currency=payload.currency,
            )
        except _UNCERTAIN:
            # A lost credit response is not evidence that a refund is safe.
            await self._review(transaction, "CREDIT_UNCONFIRMED")
            return transaction
        except AppException as exc:
            await self._compensate_failed_credit(transaction, original_error=str(exc.detail))
            if transaction.status == TransactionStatus.FAILED:
                transaction_transfer_total.labels(outcome="failed").inc()
            return transaction

        await self.audit.log(transaction_id=transaction.id, action="CREDIT_SUCCEEDED")
        await self.transactions.update_status(transaction, status=TransactionStatus.SUCCESS)
        await self.audit.log(transaction_id=transaction.id, action="TRANSFER_COMPLETED")
        await self._session.commit()

        transaction_transfer_total.labels(outcome="success").inc()
        logger.info(
            "transfer_completed",
            extra={"transaction_id": str(transaction.id), "reference_id": transaction.reference_id},
        )
        return transaction

    async def _compensate_failed_credit(self, transaction: Transaction, *, original_error: str) -> None:
        """The debit succeeded but the credit didn't — refund the source
        wallet so money isn't stranded mid-transfer, then mark the
        transaction FAILED only after the refund is confirmed."""
        await self.audit.log(
            transaction_id=transaction.id,
            action="CREDIT_FAILED",
            metadata={"error": original_error},
        )
        await self._session.commit()

        try:
            await self.wallet_client.credit(
                transaction.from_wallet_id,
                transaction.amount,
                f"TX-{transaction.id}-COMPENSATION",
                currency=transaction.currency,
            )
            await self.audit.log(transaction_id=transaction.id, action="DEBIT_COMPENSATED")
            await self.transactions.update_status(
                transaction,
                status=TransactionStatus.FAILED,
                failure_reason=f"credit_failed_and_compensated: {original_error}",
            )
        except _UNCERTAIN:
            await self._review(transaction, "COMPENSATION_UNCONFIRMED")
            return
        except AppException:
            await self._review(transaction, "COMPENSATION_FAILED")
            return

        await self.audit.log(transaction_id=transaction.id, action="TRANSFER_FAILED")
        await self._session.commit()

    async def _review(self, transaction: Transaction, action: str) -> None:
        await self.transactions.update_status(
            transaction, status=TransactionStatus.PENDING,
            failure_reason=f"manual_reconciliation_required: {action}",
        )
        await self.audit.log(transaction_id=transaction.id, action=action)
        await self._session.commit()
        metric = transaction_reversal_total if action.startswith("REVERSAL") else transaction_transfer_total
        metric.labels(outcome="pending_review").inc()
        logger.error(action, extra={"transaction_id": str(transaction.id)})

    async def _fail(self, transaction: Transaction, *, action: str, reason: str) -> None:
        await self.audit.log(
            transaction_id=transaction.id, action=action, metadata={"error": reason}
        )
        await self.transactions.update_status(
            transaction, status=TransactionStatus.FAILED, failure_reason=reason
        )
        await self.audit.log(transaction_id=transaction.id, action="TRANSFER_FAILED")
        await self._session.commit()

        logger.warning(
            "transfer_failed",
            extra={"transaction_id": str(transaction.id), "reference_id": transaction.reference_id, "reason": reason},
        )

    # ----------------------------------------------------------------
    # reverse_transaction
    # ----------------------------------------------------------------

    async def reverse_transaction(self, transaction_id: uuid.UUID, *, actor_id: uuid.UUID, reason: str | None) -> Transaction:
        transaction = await self.transactions.get_for_update_by_id(transaction_id)
        if transaction is None or actor_id not in (
            transaction.initiated_by_user_id, transaction.recipient_user_id
        ):
            raise TransactionNotFoundError()
        if transaction.status == TransactionStatus.REVERSED and actor_id == transaction.recipient_user_id:
            return transaction
        if not transaction.is_reversible():
            raise TransactionNotReversibleError(
                f"Transaction status is '{transaction.status.value}'; only a SUCCESS "
                "transaction that has not already been reversed can be reversed"
            )

        if transaction.recipient_user_id != actor_id:
            raise WalletOwnershipError("Only the recipient may return a transfer")

        # Claim under SELECT FOR UPDATE before releasing the lock for HTTP.
        await self.transactions.update_status(transaction, status=TransactionStatus.PENDING)
        reversal_reference = f"TX-{transaction.id}-REVERSAL"

        await self.audit.log(
            transaction_id=transaction.id,
            action="REVERSAL_INITIATED",
            metadata={"reason": reason},
        )
        await self._session.commit()

        # --- Phase 1: claw back the funds from the destination wallet -----
        try:
            await self.wallet_client.debit(
                transaction.to_wallet_id, transaction.amount, reversal_reference,
                actor_user_id=actor_id, currency=transaction.currency,
            )
        except _UNCERTAIN:
            await self._review(transaction, "REVERSAL_DEBIT_UNCONFIRMED")
            return transaction
        except AppException as exc:
            await self.transactions.update_status(transaction, status=TransactionStatus.SUCCESS)
            await self.audit.log(
                transaction_id=transaction.id,
                action="REVERSAL_FAILED",
                metadata={"error": str(exc.detail)},
            )
            await self._session.commit()
            transaction_reversal_total.labels(outcome="failed").inc()
            raise ReversalFailedError(
                f"Could not reclaim funds from destination wallet: {exc.detail}"
            ) from exc

        await self.audit.log(transaction_id=transaction.id, action="REVERSAL_DEBIT_SUCCEEDED")
        await self._session.commit()

        # --- Phase 2: return the funds to the original source wallet ------
        try:
            await self.wallet_client.credit(
                transaction.from_wallet_id, transaction.amount, reversal_reference,
                currency=transaction.currency,
            )
        except _UNCERTAIN:
            await self._review(transaction, "REVERSAL_CREDIT_UNCONFIRMED")
            return transaction
        except AppException as exc:
            await self._review(transaction, "REVERSAL_CREDIT_FAILED")
            raise ReversalFailedError("Return requires manual reconciliation") from exc

        await self.transactions.update_status(transaction, status=TransactionStatus.REVERSED)
        await self.audit.log(
            transaction_id=transaction.id,
            action="REVERSAL_COMPLETED",
            metadata={"reason": reason},
        )
        await self._session.commit()

        transaction_reversal_total.labels(outcome="success").inc()
        logger.info(
            "reversal_completed",
            extra={"transaction_id": str(transaction.id), "reference_id": transaction.reference_id},
        )
        return transaction

    # ----------------------------------------------------------------
    # Queries
    # ----------------------------------------------------------------

    async def get_transaction(self, transaction_id: uuid.UUID, *, actor_id: uuid.UUID) -> Transaction:
        transaction = await self.transactions.get_by_id(transaction_id)
        if transaction is None or actor_id not in (
            transaction.initiated_by_user_id, transaction.recipient_user_id
        ):
            raise TransactionNotFoundError()
        return transaction

    async def list_transactions(
        self,
        *,
        status: TransactionStatus | None = None,
        actor_id: uuid.UUID,
        wallet_id: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Transaction], int]:
        return await self.transactions.list_paginated(
            actor_id=actor_id, status=status, wallet_id=wallet_id, page=page, page_size=page_size
        )
