class AppException(Exception):
    """Base class for all payment-service domain exceptions."""

    status_code: int = 500
    error_type: str = "internal_error"

    def __init__(self, detail: str | None = None) -> None:
        self.detail = detail or self.__class__.__doc__ or "An error occurred"
        super().__init__(self.detail)


# --- Authentication / token errors -----------------------------------------


class InvalidTokenError(AppException):
    """The provided access token is invalid, malformed, or has an unexpected signature."""

    status_code = 401
    error_type = "invalid_token"


class TokenExpiredError(AppException):
    """The provided access token has expired."""

    status_code = 401
    error_type = "token_expired"


# --- Payment validation errors -----------------------------------------------


class InvalidAmountError(AppException):
    """The supplied amount is not a valid positive monetary value."""

    status_code = 422
    error_type = "invalid_amount"


class InvalidCurrencyError(AppException):
    """The supplied currency is not a supported currency code."""

    status_code = 422
    error_type = "invalid_currency"


class AmountLimitExceededError(AppException):
    """The supplied amount exceeds the configured per-payment limit."""

    status_code = 422
    error_type = "amount_limit_exceeded"


# --- Payment lifecycle errors --------------------------------------------------


class PaymentNotFoundError(AppException):
    """No payment exists with this id."""

    status_code = 404
    error_type = "payment_not_found"


class PaymentAccessDeniedError(AppException):
    """This payment does not belong to the authenticated user."""

    status_code = 404
    error_type = "payment_not_found"


class InvalidPaymentStateTransitionError(AppException):
    """This operation is not valid for the payment's current status."""

    status_code = 409
    error_type = "invalid_payment_state_transition"


class PaymentNotCancellableError(AppException):
    """Only a payment in CREATED or PENDING status can be cancelled."""

    status_code = 409
    error_type = "payment_not_cancellable"


# --- Refund errors ------------------------------------------------------------


class RefundNotFoundError(AppException):
    """No refund exists with this id."""

    status_code = 404
    error_type = "refund_not_found"


class PaymentNotRefundableError(AppException):
    """Only a SUCCEEDED (or already partially refunded) payment can be refunded."""

    status_code = 409
    error_type = "payment_not_refundable"


class RefundAmountExceedsPaymentError(AppException):
    """The requested refund amount, combined with any prior refunds, would exceed the original payment amount."""

    status_code = 422
    error_type = "refund_amount_exceeds_payment"


class DuplicateRefundError(AppException):
    """A refund with this idempotency key has already been processed with a different payload."""

    status_code = 409
    error_type = "duplicate_refund"


# --- Idempotency errors ---------------------------------------------------------


class IdempotencyKeyReusedWithDifferentPayloadError(AppException):
    """This Idempotency-Key was already used with a different request payload."""

    status_code = 409
    error_type = "idempotency_key_conflict"


class IdempotentRequestInProgressError(AppException):
    """A request with this Idempotency-Key is already being processed."""

    status_code = 409
    error_type = "idempotent_request_in_progress"


# --- Webhook errors ------------------------------------------------------------


class InvalidWebhookSignatureError(AppException):
    """The webhook signature could not be verified."""

    status_code = 401
    error_type = "invalid_webhook_signature"


class UnknownProviderError(AppException):
    """No payment provider is configured with this name."""

    status_code = 404
    error_type = "unknown_provider"


class MalformedWebhookPayloadError(AppException):
    """The webhook payload is missing required fields or is not well-formed."""

    status_code = 400
    error_type = "malformed_webhook_payload"


# --- Downstream wallet-service errors ---------------------------------------


class WalletNotFoundError(AppException):
    """The user does not have a wallet."""

    status_code = 404
    error_type = "wallet_not_found"


class WalletNotOperableError(AppException):
    """The wallet is frozen or closed and cannot accept this operation."""

    status_code = 400
    error_type = "wallet_not_operable"


class InsufficientFundsError(AppException):
    """The wallet does not have sufficient balance for this withdrawal."""

    status_code = 400
    error_type = "insufficient_funds"


class WalletServiceUnavailableError(AppException):
    """wallet-service could not be reached or did not respond in time."""

    status_code = 503
    error_type = "wallet_service_unavailable"


# --- Payment provider errors ---------------------------------------------------


class ProviderTimeoutError(AppException):
    """The payment provider did not respond in time."""

    status_code = 504
    error_type = "provider_timeout"


class ProviderUnavailableError(AppException):
    """The payment provider could not be reached."""

    status_code = 503
    error_type = "provider_unavailable"


class ProviderRejectedRequestError(AppException):
    """The payment provider rejected the request."""

    status_code = 502
    error_type = "provider_rejected_request"


class ProviderDoesNotSupportPayoutsError(AppException):
    """The configured payment provider does not support payouts/withdrawals."""

    status_code = 501
    error_type = "provider_does_not_support_payouts"


# --- Withdrawal errors -----------------------------------------------------


class WithdrawalBelowMinimumError(AppException):
    """The withdrawal amount is below the configured minimum."""

    status_code = 422
    error_type = "withdrawal_below_minimum"
