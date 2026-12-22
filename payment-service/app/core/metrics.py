from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
)

registry = CollectorRegistry()

# --- Generic HTTP metrics (driven by PrometheusMiddleware) -----------------

http_requests_total = Counter(
    "http_requests_total",
    "Total number of HTTP requests processed",
    ["method", "endpoint", "status_code"],
    registry=registry,
)

http_request_duration_seconds = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "endpoint"],
    registry=registry,
)

# --- Payment domain metrics ---------------------------------------------------

payment_initiated_total = Counter(
    "payment_initiated_total",
    "Total number of payments initiated, labeled by payment_type",
    ["payment_type"],
    registry=registry,
)

payment_outcome_total = Counter(
    "payment_outcome_total",
    "Total number of payments reaching a terminal outcome, labeled by payment_type and outcome",
    ["payment_type", "outcome"],
    registry=registry,
)

refund_outcome_total = Counter(
    "refund_outcome_total",
    "Total number of refunds reaching a terminal outcome, labeled by outcome",
    ["outcome"],
    registry=registry,
)

webhook_received_total = Counter(
    "webhook_received_total",
    "Total number of provider webhooks received, labeled by provider and outcome",
    ["provider_name", "outcome"],
    registry=registry,
)

idempotency_replay_total = Counter(
    "idempotency_replay_total",
    "Total number of requests served from an idempotency replay, labeled by endpoint",
    ["endpoint"],
    registry=registry,
)

reconciliation_run_total = Counter(
    "reconciliation_run_total",
    "Total number of reconciliation sweep runs, labeled by outcome",
    ["outcome"],
    registry=registry,
)

reconciliation_payment_resolved_total = Counter(
    "reconciliation_payment_resolved_total",
    "Total number of stale payments resolved by reconciliation, labeled by resolution",
    ["resolution"],
    registry=registry,
)

# --- Outbound service call metrics --------------------------------------------

wallet_service_call_total = Counter(
    "wallet_service_call_total",
    "Total number of outbound calls to wallet-service, labeled by operation and outcome",
    ["operation", "outcome"],
    registry=registry,
)

transaction_service_call_total = Counter(
    "transaction_service_call_total",
    "Total number of outbound calls to transaction-service, labeled by outcome",
    ["outcome"],
    registry=registry,
)

payment_provider_call_total = Counter(
    "payment_provider_call_total",
    "Total number of outbound calls to the payment provider, labeled by operation and outcome",
    ["operation", "outcome"],
    registry=registry,
)


def render_metrics() -> tuple[bytes, str]:
    return generate_latest(registry), CONTENT_TYPE_LATEST
