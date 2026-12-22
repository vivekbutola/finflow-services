# FinFlow project instructions

FinFlow uses simulated INR and synthetic data for DevOps, SRE, platform engineering and DevSecOps practice. Keep backend changes small and follow each FastAPI service's existing structure. Auth issues tokens. Wallet owns balances and ledger entries. Transaction coordinates transfers through authenticated internal HTTP calls. Use public wallet IDs and decimal amounts. Never trust a client-supplied actor.

Read PROJECT_STATUS.md and inspect git status before editing. Preserve local changes. Update the status file after each milestone with verification and remaining work. Work independently within the requested milestone. Never expose secrets or commit local environment files. Do not start Docker or database services, run migrations, provision infrastructure or push without explicit authorization. Distinguish static checks, isolated tests and live integration results. Check fixtures before running tests because some create and drop database tables.

## Integration boundaries and checks

- Keep each service independently installable. Run tests from its own directory because each package is named app. Never connect the development database to tests.
- Read PROJECT_STATUS.md for ports and prerequisites. Keep credentials server-side. Only public /api/v1 routes belong behind the browser gateway. Never forward internal Wallet routes or internal keys to the frontend.
- Wallet authorizes every debit with the verified Auth subject. Only the recipient can return funds. Reuse a transfer reference for the same intent. Treat unknown outcomes, partial reversals and failed refunds as pending manual review. Do not invent new payment routes or bypass Wallet with public credits.
- Use the original Payment ZIP when available. Inspect archive paths and avoid importing secrets, virtual environments or generated caches. Verify ownership, provider simulation, webhook authentication and deduplication, idempotent refunds and uncertain outcomes before enabling payment UI.
- For isolated checks use FINFLOW_TEST_POSTGRES=0 in Transaction. Wallet's safe selection is tests/test_internal_auth.py, tests/test_internal_wallet_service.py, tests/test_public_endpoint_security.py and tests/test_ledger_view.py. Notification, Reporting and Audit tests use SQLite in memory. Inspect any changed fixtures first.


## FinFlow Payment integration | 2026-12-18

Preserve uncommitted changes. Never start Docker, database services, migrations or deployments or commit/push without authorization. Treat all amounts as simulated INR. Payment reads GET /api/v1/wallet with the caller's JWT and uses Wallet internal API credentials only on server-side writes. Never expose internal keys, webhook signing material or real personal data to the browser. Only development/test may opt into authenticated simulated checkout. The user must own the payment. Never credit on a redirect. Reuse the same Idempotency-Key for a retried financial request. Do not automatically clear an expired in-progress operation. Review the Wallet ledger and provider state before resolving a pending payment or refund.

Run isolated checks from payment-service with python -m unittest discover -s checks and from frontend with node --experimental-strip-types --test tests/payments.test.mjs. Do not run database-backed pytest fixtures or migration tests without checking authorization. Update PROJECT_STATUS.md after each milestone.

Payment and the Add Money / Payment History panel are integrated. The earlier ZIP search instruction is historical. Keep Payment on 8005 and use the shared Auth and Wallet settings plus a separate webhook secret. Keep mock checkout off outside synthetic development/test and use one worker. The local milestone passed 10 Payment, 35 selected Wallet and 6 frontend checks plus a standalone Node 24 production build. Live settlement and concurrent database behavior remain unverified. Before Compose work read the latest PROJECT_STATUS.md entry for private DNS, isolated databases, health probes, migration gates and frontend npm ci requirements.
