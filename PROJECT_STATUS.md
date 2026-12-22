# FinFlow status | 2026-12-16

## Repository assessment

Branch security/wallet-internal-api. Initial state had 13 modified and 7 untracked files in Wallet and Transaction. Preserve this work. Auth, User, Wallet and Transaction are present. No Payment source directory at the root. Project instructions and this log were created during assessment.

## Sequence

Transaction completion, essential Auth/User/Wallet review, Payment integration, Notification, Reporting, Audit, React/TypeScript UI, verification and containerization preparation. Locate the existing Payment source before implementing that milestone. Request it if unavailable.

## Transaction milestone | implemented and isolated tests passed

- Public WAL IDs throughout, INR only. Authenticated sender supplies the debit identity through JWT. Wallet internal responses now include owner_user_id. Store the confirmed credit recipient privately. Only participants can read or list transfers. Only the recipient can initiate a return. Update both services together.
- Unique global reference, same actor and payload replay existing result, conflicting reuse returns 409. Separate bounded Wallet ledger references per operation. Reversals claim PENDING under row lock. Confirmed credit rejection triggers compensation. Failed compensation is FAILED with an explicit reason. Unknown outcomes and partial returns stay PENDING for manual review. Interrupted operations require reconciliation. No automated recovery worker.
- Static revision chain 0001 → 0002 → 0003 checked. 0002 temporarily removes the distinct-wallet constraint and blocks nonempty tables in both directions. Existing UUID records need an explicit mapping. 0003 adds nullable recipient and index. No migration executed.
- Transaction: FINFLOW_TEST_POSTGRES=0 .venv/bin/python -m pytest -q from transaction-service passed 46 tests using SQLite in memory and mocked HTTP. JWT dependency emitted deprecation warnings. PostgreSQL fixtures remain opt-in and create/drop tables. Wallet: 33 passed across test_internal_auth, test_internal_wallet_service and test_public_endpoint_security (isolated). Python syntax and git diff --check passed. PostgreSQL locking, migration execution and live service integration unverified.
- Next: Auth/User/Wallet compatibility review. Auth has .env.example but no local .env. Verify runtime JWT configuration without printing secrets. No Docker, database services, deployment or Git push performed.

## Compatibility review

Aligned Auth/User SQLAlchemy enum storage with lowercase PostgreSQL labels, mandatory JWT claims, bcrypt byte limits, escaped Alembic URL interpolation and Wallet internal key length. Successful recipient reversal replays return REVERSED without further debits. Auth .env.example specifies required settings. Keep actual configuration outside source control. All services use Auth subject UUID, not User profile UUID. Wallet public IDs stay WAL- plus 12 uppercase hexadecimal characters.

## Payment source

No Payment source in repository or Git history. Saved payment-service.zip identified but DNS prevented local transfer. Requested original ZIP. Do not recreate provider, webhook or refund contracts. Integration pending.

## Notification, Reporting and Audit services

Added independent FastAPI services, each with a PostgreSQL model, Alembic 0001, JWT, structured request logs, Prometheus /metrics and /health plus /health/ready. Six isolated API tests passed with SQLite and stubbed HTTP. Notification sync reads the latest 100 participant transfers and keeps read state. Audit sync copies participant-visible events without private metadata, on demand and append-only through the API. Reporting stores UTC statements from an owner-only Wallet ledger query, up to 366 days and 500 entries, with exact INR totals. These are user-triggered views, not background event delivery. No broker or shared database.

## Web application

Added frontend with Vite, React, strict TypeScript and Material UI. Sign up, sign in/out, open a wallet, edit profile, submit simulated KYC, review and send INR, paginate transfers, inspect audit activity, return incoming funds, read notifications and generate printable statements. Bearer tokens and pending transfer drafts stay in memory. Sign in again after reload or expiry. If a response is lost, retry with the same reference. After reload check history before submitting another transfer. Payment controls are disabled until the original service is available. No simulated balance fallback or funding bypass.

## Readiness and verification

Latest handling supersedes the initial Transaction note. Failed compensation now stays PENDING with manual_reconciliation_required. A duplicate completed recipient reversal returns REVERSED. Auth validation errors omit submitted values. A lost response or service crash can require manual ledger review. There is no automatic reconciliation.

- 47 Transaction, 35 selected Wallet, 2 Notification, 2 Reporting and 2 Audit tests passed. 3 frontend helper tests passed under the Node 24 runtime bundled with VS Code. Total 91 isolated tests. Deprecation warnings remain.
- All seven ORM mappings configured and 15 table definitions compiled for the PostgreSQL dialect. Column names and enum labels compared with migration sources. OpenAPI generation succeeded for the six non-Auth services. Synthetic access-token checks passed for these six consumers, including missing claims. No live service or PostgreSQL interoperability test.
- Auth import blocked by missing passlib in the available virtual environment. Auth requirements also need bcrypt and email-validator. Auth and User full suites not run. No local Auth .env needed for static preparation.
- Local TypeScript transpilation passed for API helpers, TSX and Vite config. Standalone API helper type check passed. Missing npm, React and Material UI packages and DNS failure prevent dependency installation, lockfile generation, full type check, Vite build and visual/browser verification.
- Payment ZIP is still required locally. Wallet funding, payment history, simulated provider, webhook processing and refunds remain unverified and unintegrated. Do not describe the application as end-to-end ready.

## Deployment prerequisites for a later authorized session

Use isolated Python 3.12 environments per service and install each requirements.txt. Allocate one PostgreSQL database and role per service. Review extensions, connectivity and backups before separately authorizing migrations. Each Alembic history starts at 0001. Transaction targets 0003 and needs a mapping plan for nonempty legacy data. Keep DB_ECHO and DEBUG off. Never use example passwords or signing keys.

Use each .env.example for variable names. Supply distinct DATABASE_URL values with the postgresql+asyncpg driver. Use the same strong JWT_SECRET_KEY (at least 32 characters), HS256, auth-service issuer and fintech-platform audience. Configure a separate matching WALLET_SERVICE_INTERNAL_API_KEY of at least 32 characters for Wallet and Transaction. Use trusted service origins without URL paths. Configure WALLET_SERVICE_BASE_URL in Transaction and Reporting, TRANSACTION_SERVICE_BASE_URL in Notification and Audit. Use internal service DNS when containerized. Audit and Notification forward the user's bearer token to Transaction. Reporting forwards it to Wallet.

| Service | Suggested local port | Browser route prefix |
| --- | ---: | --- |
| Auth | 8001 | /gateway/auth |
| User | 8002 | /gateway/user |
| Wallet | 8003 | /gateway/wallet |
| Transaction | 8004 | /gateway/transaction |
| Payment (mock) | 8005 | /gateway/payment |
| Notification | 8006 | /gateway/notification |
| Reporting | 8007 | /gateway/reporting |
| Audit | 8008 | /gateway/audit |

Start each API from its own directory with ASGI target app.main:app when authorized. For frontend use Node 24 with npm, install dependencies, retain a reviewed lockfile, run npm test and npm run build. Vite development port is 3000. Outside Vite, configure an HTTPS same-origin proxy stripping only /gateway/{service} while retaining /api/v1. Keep /internal, metrics, database and management endpoints private. Verify two synthetic users, token expiry, funding, duplicate requests, timeout recovery, refunds, notifications, report totals and ownership against live services before containerization sign-off.

## Local Payment integration | 2026-12-18

This entry supersedes the missing Payment and disabled UI notes above. Integrated FinFlow-Payment-Integration.zip after a path review and conflict dry run. The legacy standalone container files used conflicting ports and were excluded. Payment uses the same asyncpg 0.29.0 pin tested here and declared by the other services.

- Add Money, paginated Payment History and owned mock confirmation use /gateway/payment/api/v1/payments on the existing Vite gateway. An unresolved submission keeps its key and amount in tab session storage per subject. Retry the same intent. Refresh Overview after settlement.
- Payment verifies the Auth UUID and looks up the active INR wallet with the caller token. Writes use the server-only Wallet credential and stable references. Refund debits include the owner. Signed mock events drive settlement. PostgreSQL unique indexes guard event IDs and endpoint/key pairs. A blocked key or uncertain credit, debit, provider result or restoration needs ledger and provider review. A definitive refund decline triggers a separate restoration credit. No real money or withdrawal provider.
- Local isolated results include 10 Payment unittest checks (mocked Wallet and duplicate insert), 35 selected Wallet tests and 6 Node helper tests. Auth and Payment OpenAPI generation and a synthetic Auth-issued token decoded by Payment passed. Used Python 3.12 with existing libraries plus temporary PyJWT and Redis client for Payment and passlib, bcrypt, email-validator and python-multipart for Auth. Auth requirements already declare these. Install each service independently before deployment. No full Auth suite or clean Python install verified.
- No live browser, PostgreSQL, Redis, migrations, service startup or cross-service HTTP verification. Payment pytest fixtures create and drop tables. Review legacy integration tests before separately authorized disposable database runs. Exercise two users, duplicate callbacks, competing refunds, timeout recovery and ledger reconciliation before rollout.

### Docker and Compose preparation

Use the port table and deployment prerequisites above for eight APIs. Build separate Python 3.12 images with app.main:app and isolated PostgreSQL roles and databases. Payment listens on 8005, checks /health/live and /health/ready and has revision 0001. Plan migrations as separately authorized jobs. Configure DATABASE_URL, WALLET_SERVICE_BASE_URL using private Wallet DNS on 8003, shared JWT and Wallet settings above and a distinct PAYMENT_PROVIDER_WEBHOOK_SECRET of at least 32 random characters. Redis is optional for Payment correctness. Set REDIS_URL to private DNS if used. Supply secrets at runtime. Keep local environment files out of build contexts.

Set PAYMENT_PROVIDER=mock and explicitly set APP_ENV. Only synthetic development/test may set ENABLE_MOCK_CHECKOUT=true. Use one worker because mock state is process-local and lost on restart. Serve frontend dist behind a same-origin proxy with the public prefixes above. Keep internal calls and probes private. Compose, container builds and runtime validation remain outstanding.

Frontend verification passed with temporary standalone Node 24.24.0 and npm 11.6.2. Generated frontend/package-lock.json and checked registry origins and integrity fields. npm run build passed strict TypeScript and Vite 6.4.6. Use npm ci, npm test and npm run build in the frontend build stage. App-bundled Node runtimes rejected Rollup native module signing on this Mac. No global installs.
