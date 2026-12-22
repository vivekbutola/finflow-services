# FinFlow Payment Service

This version adapts the uploaded service for synthetic INR payments. Use the package PROJECT_STATUS.md for configuration and test limits. The Python ASGI target is app.main:app. The public base is /api/v1. The local frontend expects port 8005. Root probes are /health, /health/ready and /metrics.

| Method and path | Contract |
| --- | --- |
| POST /payments | Auth bearer, unique Idempotency-Key, JSON payment_type ADD_MONEY, amount as decimal string and currency INR |
| GET /payments | Authenticated history, page and page_size |
| GET /payments/{id} | Owner-only payment |
| POST /payments/{id}/simulate-success | Owner-only development mock checkout, disabled by default |
| POST /webhooks/mock | Raw JSON signed using HMAC SHA-256 in X-Mock-Signature. Restrict ingress and keep signing credentials private |
| POST /payments/{id}/refunds | Auth bearer and unique Idempotency-Key. Empty JSON for remaining amount or decimal amount for partial refund |
| GET /payments/{id}/refunds | Owner-only refund history |

The mock simulates a timeout for amounts ending in .98 on creation and declines amounts ending in .99. Do not use actual money or personal data. Pending means unconfirmed. Never create a second intent to solve a timeout. The ledger reference is the payment or refund reference. Failed refund compensation uses the refund reference followed by -RESTORE. The reconciliation sweep is not a durable queue. Never infer failure from a missing in-memory record.

Isolated check from this directory: python -m unittest discover -s checks. The original tests directory uses database fixtures and includes migration tests. Do not run those against an existing environment.
