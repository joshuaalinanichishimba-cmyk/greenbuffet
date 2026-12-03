# Codebase guide

## System shape

- `frontend/` is the browser application. `frontend/src/services/api.ts` centralizes HTTP requests and authentication headers; page/components live under `frontend/src/`. The service worker and web manifest provide the PWA shell; API responses are not intended to be cached offline.
- `backend/app/main.py` builds the FastAPI application and mounts routers. `backend/app/api/` contains route handlers; `backend/app/models/` contains SQLAlchemy table definitions; `backend/app/schemas/` defines request/response validation; `backend/app/services/` holds business operations such as posting.
- `backend/app/core/config.py` loads settings; `database.py` creates the SQLAlchemy engine/session; `security.py` holds password/token primitives; `permissions.py` defines role permissions. Authentication/session enforcement is shared across the API rather than implemented independently in each screen.
- `scripts/` contains Windows operational scripts for update, backup/restore, startup, and account setup. Treat scripts that connect to databases as privileged operational code and inspect their targets before execution.
- `documentation/` contains historical stage reports and current planning/audit material. Stage reports describe intent and past claims; implementation status must be verified in code and tests.

## Request and data path

1. A frontend screen calls the API helper in `frontend/src/services/api.ts`.
2. FastAPI routes validate payloads using Pydantic schemas and call model/service logic.
3. SQLAlchemy sessions persist records in PostgreSQL. Money posting should preserve balanced ledger entries and use database uniqueness/transactions for retries.
4. Shared authentication validates a signed token, active session/version, account state, and role permission before protected work.

## Important areas to inspect by feature

- Schema and initialization: `backend/app/models/`, `backend/app/seed.py`, `backend/app/core/schema_update.py`, `scripts/update.ps1`.
- Auth and access: `backend/app/core/security.py`, `backend/app/core/config.py`, auth-related API routes and `backend/tests/test_security.py`, `test_email.py`, `test_it.py`.
- Money: order/payment/shift/accounting models, corresponding routers/services, `backend/tests/test_money_flows.py`.
- Offline cash synchronization: offline API and frontend service-worker/offline queue code; test idempotency and ownership rules before changing it.
- Accounting recovery: `backend/app/services/recovery.py` (`post_safely`, `retry`), `AccountingTask` in `models/ops.py`, routes under `/books/accounting-tasks` in `api/v1/expenses.py`; `tests/test_critical.py`.
- Dual-owner approval: `backend/app/services/dual.py`, `models/approvals.py`, `api/v1/owner.py`; actions registered with `dual.register` in `expenses.py`, `admin.py`, `team.py`, `settings_api.py`, `sales.py`, `books.py`, `people.py`. Frontend: a 202 answer becomes `PendingApproval` in `services/api.ts`; `views/OwnerApprovalsView.vue`. `tests/test_dual.py`.
- Hours: `api/v1/hours.py`, `models/hours.py`, overtime pay in `people.py` (`overtime_policy`, `overtime_pay`, `prepare_run`); `views/HoursView.vue`; `tests/test_hours.py`.
- Bank reconciliation: `api/v1/banking.py`, `models/banking.py`; `views/BankView.vue`; `tests/test_banking.py`.
- Lenco (off by default): `services/lenco.py`, `api/v1/lenco.py`, `models/lenco.py`, settings in `core/config.py`; `tests/test_lenco.py`. Plan: `LENCO-INTEGRATION-PLAN.md`.
- Business analytics (read-only): `backend/app/services/analytics/` (metrics, periods, figures, sections_a/b, forecast, targets, insights, alerts, drill, export), routes in `api/v1/analytics.py`, tables in `models/analytics.py`; screen `views/BusinessAnalyticsView.vue` with `components/analytics/`; `tests/test_analytics.py`. Guide: `BUSINESS-ANALYTICS-GUIDE.md`.
- Integrations/deployment: `docker-compose.yml`/deployment files, `.env.example`, frontend production environment, email and payment integration modules. Local configuration does not establish a Vercel/Render production deployment, and Lenco is `off` unless configured.

## Safe local verification

Run pytest only with the guard variables and disposable loopback resources described in `backend/tests/safety.py`; pytest now refuses unsafe execution. Do not copy production credentials into test settings. Frontend build is `npm run build` from `frontend/`. Do not run seed/update/restore scripts against a business database during ordinary development.

On the isolated stack: `tests/prepare_test_db.py` builds the synthetic database (it refuses any database not named `greenbuffet_test_*`), then `python -m pytest -q -p no:cacheprovider` from `backend/` with the test settings loaded.


## Scale and load tooling (1.35.0)

- `backend/tests/scale/`: `make_dataset.py` (synthetic history by cloning a real sale; refuses non-test databases), `time_endpoints.py` (every GET screen, timed), `snapshot.py` (answers before and after a change must match), `locustfile.py` and `load_users.py` (load test), `monitor.py` (CPU, memory, database connections during a test). Isolated scale stack only.
- `backend/app/services/ledger.py`: `account_sums` reads the daily ledger totals; `check_against_journal` compares them with the journal.
- `backend/tests/test_event_loop.py`: every async function in the app, reviewed.
