"""Reconciliation sweep: safely resolves payments stuck in PENDING/PROCESSING
past a staleness threshold (`settings.RECONCILIATION_STALE_AFTER_MINUTES`).

This exists specifically because this platform does not run Kafka/RabbitMQ/
Celery (per the spec): there is no guaranteed-delivery event bus, so a
webhook can be lost, delayed, or never sent at all, and the only durable
record of "what actually happened" is PostgreSQL. A payment left in that
state forever would be a silent correctness bug (did the money move or
not?), so this sweep is how incomplete operations get resolved without
guessing.

The one rule this module exists to enforce: **never assume a timeout means
failure, and never blindly re-trigger a side effect**. For every stale
payment, it actively asks the provider for the current status
(`get_payment_status`) and only then applies whatever the provider says
through the same state-machine-checked `PaymentService` methods a webhook
uses -- so reconciliation can never move a payment anywhere a webhook
couldn't have.

Run it with `python -m app.workers.reconciliation` (see README
"Reconciliation and Recovery" for the exact command and how to run it
periodically without Celery/cron being assumed present).
"""

import asyncio
from datetime import UTC

from app.clients.transaction_client import TransactionServiceClient
from app.clients.wallet_client import WalletServiceClient
from app.core.config import settings
from app.core.exceptions import AppException
from app.core.logging import configure_logging, get_logger
from app.core.metrics import reconciliation_payment_resolved_total, reconciliation_run_total
from app.db.session import AsyncSessionLocal
from app.models.payment import PaymentType
from app.providers import get_configured_payment_provider
from app.providers.base import ProviderPaymentStatus
from app.repositories.payment_repository import PaymentRepository
from app.services.payment_service import PaymentService

logger = get_logger(__name__)


async def run_reconciliation_sweep() -> dict[str, int]:
    """Runs one reconciliation pass and returns a summary dict (useful for
    both the CLI entrypoint and for exercising this deterministically in
    tests). Safe to run concurrently with normal request traffic and with
    itself (each payment is processed under its own row lock via
    PaymentService/PaymentRepository.get_for_update_by_id, reached
    indirectly through confirm_add_money_success/_failure's callers)."""
    from datetime import datetime, timedelta

    stale_before = datetime.now(UTC) - timedelta(
        minutes=settings.RECONCILIATION_STALE_AFTER_MINUTES
    )

    summary = {
        "inspected": 0,
        "resolved_succeeded": 0,
        "resolved_failed": 0,
        "still_pending": 0,
        "errors": 0,
    }
    provider = get_configured_payment_provider()

    async with AsyncSessionLocal() as session:
        payments_repo = PaymentRepository(session)
        stale_payments = await payments_repo.list_stale_processing(older_than=stale_before)

        for payment in stale_payments:
            summary["inspected"] += 1

            if payment.payment_type != PaymentType.ADD_MONEY or payment.provider_payment_id is None:
                # Withdrawals settle synchronously today (see
                # PaymentService.initiate_withdrawal module docs) and a
                # payment with no provider_payment_id yet never reached the
                # provider, so there is nothing to ask it about.
                summary["still_pending"] += 1
                continue

            payment_service = PaymentService(
                session,
                provider=provider,
                wallet_client=WalletServiceClient(),
                transaction_client=TransactionServiceClient(),
            )

            try:
                # Actively verify with the provider rather than assuming
                # anything from the local timeout -- this is the core
                # "never assume a timeout means failure" requirement.
                status_response = await provider.get_payment_status(payment.provider_payment_id)
            except AppException as exc:
                summary["errors"] += 1
                logger.error(
                    "reconciliation_status_check_failed",
                    extra={"payment_id": str(payment.id), "error": str(exc.detail)},
                )
                continue

            try:
                if status_response.status == ProviderPaymentStatus.SUCCEEDED:
                    await payment_service.confirm_add_money_success(
                        payment, event_source="reconciliation"
                    )
                    summary["resolved_succeeded"] += 1
                    reconciliation_payment_resolved_total.labels(resolution="succeeded").inc()
                elif status_response.status == ProviderPaymentStatus.FAILED:
                    checked = await payment_service.confirm_add_money_failure(
                        payment,
                        failure_code=status_response.failure_code
                        or "reconciliation_resolved_failed",
                        failure_message=status_response.failure_message
                        or "Resolved FAILED by reconciliation sweep",
                        event_source="reconciliation",
                    )
                    if checked.status.value != "FAILED":
                        summary["still_pending"] += 1
                        continue
                    summary["resolved_failed"] += 1
                    reconciliation_payment_resolved_total.labels(resolution="failed").inc()
                else:
                    summary["still_pending"] += 1
            except AppException as exc:
                summary["errors"] += 1
                logger.error(
                    "reconciliation_apply_failed",
                    extra={"payment_id": str(payment.id), "error": str(exc.detail)},
                )

    reconciliation_run_total.labels(
        outcome="completed" if summary["errors"] == 0 else "completed_with_errors"
    ).inc()
    logger.info("reconciliation_sweep_completed", extra=summary)
    return summary


async def _main() -> None:
    configure_logging()
    summary = await run_reconciliation_sweep()
    logger.info("reconciliation_cli_summary", extra=summary)


if __name__ == "__main__":
    asyncio.run(_main())
