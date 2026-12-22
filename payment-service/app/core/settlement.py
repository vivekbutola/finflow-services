"""External refund legs and financial replay checks independent of persistence."""
from app.core.exceptions import (
    AppException, IdempotencyKeyReusedWithDifferentPayloadError,
    IdempotentRequestInProgressError, WalletServiceUnavailableError,
)
from app.providers.base import ProviderRefundStatus


def require_replay(record, user_id, fingerprint):
    if record.user_id != user_id or record.request_fingerprint != fingerprint:
        raise IdempotencyKeyReusedWithDifferentPayloadError()
    # Expiry is not evidence that no money moved.
    if record.status != "COMPLETED" or record.response_body is None:
        raise IdempotentRequestInProgressError()


class ReviewRequired(Exception):
    """No further automatic balance change is safe."""


async def execute_refund(wallet, provider, payment, reference, amount, reason):
    try:
        await wallet.debit(payment.user_id, wallet_id=payment.wallet_id,
                           amount=amount, reference_id=reference)
    except WalletServiceUnavailableError as exc:
        raise ReviewRequired("REFUND_DEBIT_UNCONFIRMED") from exc
    try:
        result = await provider.initiate_refund(
            provider_payment_id=payment.provider_payment_id, refund_reference=reference,
            amount=amount, currency=payment.currency, reason=reason,
        )
    except AppException as exc:
        raise ReviewRequired("REFUND_PROVIDER_UNCONFIRMED") from exc

    if result.status == ProviderRefundStatus.FAILED:
        try:
            await wallet.credit(payment.user_id, wallet_id=payment.wallet_id,
                                amount=amount, reference_id=reference + "-RESTORE")
        except AppException as exc:
            raise ReviewRequired("REFUND_RESTORE_UNCONFIRMED") from exc
    elif result.status != ProviderRefundStatus.SUCCEEDED:
        raise ReviewRequired("REFUND_PROVIDER_UNCONFIRMED")
    return result
