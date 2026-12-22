import uuid
from decimal import Decimal

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    ConcurrencyConflictError,
    IdempotencyConflictError,
    InsufficientBalanceError,
    WalletAlreadyExistsError,
    WalletCloseBalanceNotZeroError,
    WalletClosedError,
    WalletFrozenError,
    WalletNotFoundError,
    WalletNotFrozenError,
    WalletOwnershipError,
    UnsupportedCurrencyError,
)
from app.core.financial_validation import (
    validate_amount,
    validate_currency,
    validate_reference_id,
    validate_resulting_balance,
)
from app.core.logging import get_logger
from app.core.metrics import (
    wallet_balance_operations_total,
    wallet_credit_total,
    wallet_debit_total,
    wallet_freeze_total,
    wallet_unfreeze_total,
)
from app.db.models.wallet import Wallet, WalletStatus
from app.db.models.wallet_ledger import LedgerEntryType, WalletLedger
from app.repositories.wallet_ledger_repository import WalletLedgerRepository
from app.repositories.wallet_repository import WalletRepository

logger = get_logger(__name__)


class WalletService:
    """Orchestrates wallet lifecycle and money-movement use-cases. Every
    balance mutation runs inside a single DB transaction, guarded by a
    pessimistic row lock (`SELECT ... FOR UPDATE`) plus the ORM's optimistic
    `version` column, and is recorded as an immutable wallet_ledger entry.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self.wallets = WalletRepository(session)
        self.ledger = WalletLedgerRepository(session)

    # ----------------------------------------------------------------
    # Lifecycle
    # ----------------------------------------------------------------

    async def get_wallet(self, user_id: uuid.UUID) -> Wallet:
        wallet = await self.wallets.get_by_user_id(user_id)
        if wallet is None:
            raise WalletNotFoundError()
        return wallet

    async def create_wallet(self, user_id: uuid.UUID) -> Wallet:
        existing = await self.wallets.get_by_user_id(user_id)
        if existing is not None:
            raise WalletAlreadyExistsError()

        # The pre-check above is inherently a check-then-act race: two
        # concurrent create requests for the same user can both observe
        # "no wallet yet" before either commits. The unique index on
        # wallets.user_id is the real source of truth that prevents two
        # wallets ever existing; here we translate the resulting
        # IntegrityError into the same domain error the pre-check raises,
        # instead of letting it surface as an unhandled 500.
        try:
            wallet = await self.wallets.create(user_id=user_id)
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            if "ux_wallets_user_id" in str(exc.orig):
                raise WalletAlreadyExistsError(
                    "A wallet already exists for this user"
                ) from exc
            raise

        logger.info("wallet_created", extra={"user_id": str(user_id), "wallet_id": wallet.wallet_id})
        return wallet

    async def freeze_wallet(self, user_id: uuid.UUID) -> Wallet:
        wallet = await self.wallets.get_for_update_by_user_id(user_id)
        if wallet is None:
            raise WalletNotFoundError()
        if wallet.status == WalletStatus.CLOSED:
            raise WalletClosedError()

        wallet.status = WalletStatus.FROZEN
        await self.wallets.save(wallet)
        await self._session.commit()

        wallet_freeze_total.inc()
        logger.info("wallet_frozen", extra={"user_id": str(user_id), "wallet_id": wallet.wallet_id})
        return wallet

    async def unfreeze_wallet(self, user_id: uuid.UUID) -> Wallet:
        wallet = await self.wallets.get_for_update_by_user_id(user_id)
        if wallet is None:
            raise WalletNotFoundError()
        if wallet.status == WalletStatus.CLOSED:
            raise WalletClosedError()
        if wallet.status != WalletStatus.FROZEN:
            raise WalletNotFrozenError()

        wallet.status = WalletStatus.ACTIVE
        await self.wallets.save(wallet)
        await self._session.commit()

        wallet_unfreeze_total.inc()
        logger.info("wallet_unfrozen", extra={"user_id": str(user_id), "wallet_id": wallet.wallet_id})
        return wallet

    async def close_wallet(self, user_id: uuid.UUID) -> Wallet:
        wallet = await self.wallets.get_for_update_by_user_id(user_id)
        if wallet is None:
            raise WalletNotFoundError()
        if wallet.status == WalletStatus.CLOSED:
            raise WalletClosedError()
        if wallet.status == WalletStatus.FROZEN:
            raise WalletFrozenError("A frozen wallet cannot be closed; unfreeze it first")
        if wallet.balance != Decimal("0.0000"):
            raise WalletCloseBalanceNotZeroError()

        wallet.status = WalletStatus.CLOSED
        await self.wallets.save(wallet)
        await self._session.commit()

        logger.info("wallet_closed", extra={"user_id": str(user_id), "wallet_id": wallet.wallet_id})
        return wallet

    # ----------------------------------------------------------------
    # Money movement
    # ----------------------------------------------------------------

    async def credit(
        self,
        wallet_id: str,
        *,
        amount: Decimal,
        currency: str,
        reference_id: str,
    ) -> tuple[Wallet, WalletLedger, bool]:
        """Credit a wallet through a trusted internal service."""

        return await self._apply_balance_operation(
            wallet_id=wallet_id,
            amount=amount,
            currency=currency,
            reference_id=reference_id,
            entry_type=LedgerEntryType.CREDIT,
        )

    async def debit(
        self,
        wallet_id: str,
        *,
        actor_user_id: uuid.UUID,
        amount: Decimal,
        currency: str,
        reference_id: str,
    ) -> tuple[Wallet, WalletLedger, bool]:
        """Debit a wallet owned by the transaction initiator."""

        return await self._apply_balance_operation(
            wallet_id=wallet_id,
            actor_user_id=actor_user_id,
            amount=amount,
            currency=currency,
            reference_id=reference_id,
            entry_type=LedgerEntryType.DEBIT,
        )

    async def _apply_balance_operation(
        self,
        *,
        wallet_id: str,
        amount: Decimal,
        currency: str,
        reference_id: str,
        entry_type: LedgerEntryType,
        actor_user_id: uuid.UUID | None = None,
    ) -> tuple[Wallet, WalletLedger, bool]:
        """Apply an atomic and idempotent financial operation."""

        operation = entry_type.value.lower()

        amount = validate_amount(amount)
        currency = validate_currency(currency)
        reference_id = validate_reference_id(reference_id)

        try:
            wallet = await self.wallets.get_for_update_by_wallet_id(
                wallet_id
            )

            if wallet is None:
                raise WalletNotFoundError()

            if entry_type == LedgerEntryType.DEBIT:
                if (
                    not isinstance(actor_user_id, uuid.UUID)
                    or wallet.user_id != actor_user_id
                ):
                    raise WalletOwnershipError()

            if wallet.currency != currency:
                raise UnsupportedCurrencyError(
                    "Requested currency does not match wallet currency."
                )

            existing_entry = await self.ledger.get_by_wallet_and_reference(
                wallet.id,
                reference_id,
            )

            if existing_entry is not None:
                if (
                    existing_entry.entry_type != entry_type
                    or existing_entry.amount != amount
                ):
                    raise IdempotencyConflictError()

                # Release the row lock without expiring ORM attributes.
                await self._session.commit()

                logger.info(
                    "wallet_operation_idempotent_replay",
                    extra={
                        "wallet_id": wallet.wallet_id,
                        "reference_id": reference_id,
                        "operation": operation,
                    },
                )

                wallet_balance_operations_total.labels(
                    operation=operation,
                    outcome="replayed",
                ).inc()

                return wallet, existing_entry, True

            self._assert_operable(wallet, operation=operation)

            balance_before = validate_resulting_balance(wallet.balance)

            if entry_type == LedgerEntryType.DEBIT:
                if balance_before < amount:
                    wallet_balance_operations_total.labels(
                        operation=operation,
                        outcome="insufficient_funds",
                    ).inc()

                    raise InsufficientBalanceError()

                balance_after = balance_before - amount

            else:
                balance_after = balance_before + amount

            balance_after = validate_resulting_balance(balance_after)

            wallet.balance = balance_after

            await self.wallets.save(wallet)

            entry = await self.ledger.create(
                wallet_id=wallet.id,
                entry_type=entry_type,
                amount=amount,
                balance_before=balance_before,
                balance_after=balance_after,
                reference_id=reference_id,
            )

            await self._session.commit()

        except StaleDataError as exc:
            await self._session.rollback()

            raise ConcurrencyConflictError(
                "Wallet was modified concurrently; please retry the request"
            ) from exc

        except Exception:
            await self._session.rollback()
            raise

        if entry_type == LedgerEntryType.CREDIT:
            wallet_credit_total.inc()
        else:
            wallet_debit_total.inc()

        wallet_balance_operations_total.labels(
            operation=operation,
            outcome="success",
        ).inc()

        logger.info(
            "wallet_balance_operation_completed",
            extra={
                "wallet_id": wallet.wallet_id,
                "operation": operation,
                "amount": str(amount),
                "reference_id": reference_id,
            },
        )

        return wallet, entry, False

    # ----------------------------------------------------------------
    # Internal helpers
    # ----------------------------------------------------------------

    @staticmethod
    def _assert_operable(wallet: Wallet, *, operation: str) -> None:
        if wallet.status == WalletStatus.CLOSED:
            wallet_balance_operations_total.labels(operation=operation, outcome="wallet_closed").inc()
            raise WalletClosedError()
        if wallet.status == WalletStatus.FROZEN:
            wallet_balance_operations_total.labels(operation=operation, outcome="wallet_frozen").inc()
            raise WalletFrozenError()
