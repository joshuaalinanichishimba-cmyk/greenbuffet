# Requirements traceability

**Authoritative input pending.** The user has stated that a complete 114-section specification follows, but the specification text has not been received in the conversation or found in the project. Therefore this file does not invent requirement identifiers, acceptance criteria, or completed statuses. The historical 110-section `MASTER-SPEC-STATUS.md` is not authoritative for new work.

When received, save the complete text verbatim to `MASTER-PRODUCTION-SPECIFICATION.md` and add one row per requirement in the matrix below. Preserve specification section and requirement identifiers exactly. Cite code and test evidence separately: implemented does not mean tested.

| Requirement ID | Specification section | Status | Frontend evidence | API / service evidence | Model / constraint evidence | Test evidence | Verified behavior | Gap / risk | Dependencies | Acceptance criteria |
|---|---|---|---|---|---|---|---|---|---|---|
| Pending specification | Pending | Not assessed | — | — | — | — | — | — | — | — |

## Preliminary source inventory (not a requirements verdict)

This index helps locate implementation during reconciliation. It is not a claim that every behavior satisfies the forthcoming specification.

| Domain | Located implementation | Existing test evidence | Audit note |
|---|---|---|---|
| Authentication and sessions | `backend/app/api/v1/auth.py`; `backend/app/core/security.py`; `backend/app/services/accounts.py`; `backend/app/models/access.py`; frontend session store and API service | `backend/tests/test_security.py`, `test_profiles.py`, `test_email.py` | Argon2, HS256 JWT and server-side session/version checks exist. `JWT_SECRET` has a weak fallback. Test/demo gates need production fail-closed review. |
| Sales and payments | `backend/app/api/v1/sales.py`; `backend/app/services/ordering.py`; `backend/app/models/sales.py` | `backend/tests/test_money_flows.py`, `test_it.py` | Server pricing, cash/split payments, idempotency, manual electronic-payment confirmation and refunds exist. No Lenco webhook integration was located. |
| Accounting | `backend/app/services/posting.py`; `backend/app/api/v1/books.py`; `backend/app/models/books.py` | `test_money_flows.py`, `test_security.py`, `test_it.py` | Journal writer validates debit/credit equality in application logic. Validate database-level guarantees, concurrent posting, reversal rules and report reconciliation against the full specification. |
| Offline cash | `backend/app/api/v1/offline.py`; `frontend/src/services/offline.ts`; service worker/PWA assets | `backend/tests/test_offline.py` | Server reprices and records cash-only offline sales; database unique index supports deduplication. Browser/device and concurrent-sync coverage remains to be verified. |
| Stock, purchases and kitchen | `backend/app/api/v1/stock.py`; `backend/app/api/v1/kitchen.py`; `backend/app/models/stock.py`, `kitchen.py` | Existing coverage is distributed; map after spec | Inspect concurrency, historical records, and accounting integration per requirement. |
| Deployment and operations | `deploy/docker-compose.yml`, `deploy/DEPLOY.md`, `deploy/Caddyfile`, `backend/run_server.py` | Compose could not be run because Docker is unavailable | Local configuration does not establish a Vercel/Render production deployment. No Lenco configuration identified. |
| Schema lifecycle | `backend/app/seed.py`; `backend/app/core/schema_update.py`; `scripts/update.ps1`; `scripts/restore.ps1` | No isolated legacy migration suite found | Seed path invokes destructive retired-schema cleanup. See `DATABASE-MIGRATION-REVIEW.md`. |

## Stage 28B directive (30 November 2026)

Traced against the Stage 28B directive, not the 114-section specification (still not received). "Tested" means an automated test on the isolated stack exercises it; see TEST_REPORT.md for the run.

| Directive item | Status | Code | Tests | Gap |
|---|---|---|---|---|
| A. No automatic deletion of historical data | Implemented, tested | `schema_update.keep_retired`, `seed.py` | `test_critical.py` (2) | Alembic baseline still open |
| B. Fail closed on secrets, test sign-in, unsafe settings | Implemented, tested | `config.Settings._safe_for_environment`, `test_sign_in_allowed` | `test_critical.py` (5+) | Not yet seen on a real staging host |
| C. Accounting recovery queue, no silent financial errors | Implemented, tested | `services/recovery.py`, `expenses.py` routes, Month end panel | `test_critical.py` (5) | — |
| D. Refund locking and idempotency | Implemented, tested | `sales.refund`, `_give_refund` | `test_critical.py` (5, incl. 4 simultaneous) | No unique index on `idempotency_keys` yet (see migration review) |
| E. Safe testing | Implemented | `tests/safety.py`, `conftest.py`, `pytest.ini`, `testenv.py`, `prepare_test_db.py` | Guard runs before every session | — |
| F. Don't lose work | Done | Branch `stage-28b`; Codex documents merged | — | Not pushed (needs approval) |
| Dual-owner approval: no self-approval, no duplicate, no early or expired execution, no change to pending | Implemented, tested | `services/dual.py`, `api/v1/owner.py`, `OwnerApprovalsView.vue` | `test_dual.py` (12) | — |
| Clocking corrections without self-approval or changing final payroll | Implemented, tested | `api/v1/hours.py`, `models/hours.py`, `HoursView.vue` | `test_hours.py` | — |
| Overtime with configurable, owner-approved policy; no invented rates | Implemented, tested | `people.overtime_policy`, `overtime_pay`, Settings | `test_hours.py` | Owners have not set the policy |
| Bank reconciliation | Implemented, tested | `api/v1/banking.py`, `BankView.vue` | `test_banking.py` (9) | CSV only; no bank API |
| Lenco foundation, disabled without keys, no PIN, server-side confirmation | Implemented, tested against a fake | `services/lenco.py`, `api/v1/lenco.py`, `config._lenco_safe` | `test_lenco.py` (11) | No sandbox test; no till button yet |
| Integer money for authoritative totals | Kept | ngwee integers throughout; Decimal at the CSV and Lenco boundaries | covered by the suites above | — |
| Offline electronic payments never marked confirmed | Kept from Stage 27 | `offline.py` accepts cash only | `test_offline.py` | — |
| Stage 29 infrastructure | Prepared as a plan | POST-AUDIT-DEVELOPMENT-STATE.md | — | Nothing bought or deployed |

## Business analytics directive (1 December 2026)

| Directive section | Status | Code | Tests | Gap |
|---|---|---|---|---|
| 2 Inspect and reuse | Done | Reuses `books._balances`, `exports` styles, notifications, permissions | — | — |
| 3-4 Structure, executive overview | Implemented, tested | `sections_a.overview`, `BusinessAnalyticsView.vue` | `test_analytics.py` | — |
| 5 Filters and comparisons | Implemented, tested | `periods.py` | `test_periods`, every-section test | Shift and category comparisons are tables, not a separate comparison mode |
| 6 Sales | Implemented, tested | `sections_a.sales` | known-week tests | — |
| 7 Profitability | Implemented, tested | `sections_a.profitability` | journal and P&L cross-checks | Product profit uses today's ingredient costs |
| 8 Menu engineering | Implemented, tested | `sections_a.menu` | menu test | Packaging per item not recorded |
| 9 Inventory and food cost | Implemented | `sections_a.inventory` | every-section test | Expiry is from use-by labels only (no batch expiry in stock) |
| 10 Expenses | Implemented | `sections_a.expenses` | every-section test | Departments not recorded on spending |
| 11 Financial intelligence | Implemented | `sections_b.finance` | every-section test | — |
| 12 Employee and payroll | Implemented | `sections_b.people` | every-section test | — |
| 13 Kitchen | Implemented | `sections_b.kitchen` | every-section test | — |
| 14 Customers | Implemented, tested (privacy) | `sections_b.customers` | names hidden test | — |
| 15 Suppliers | Implemented | `sections_b.suppliers` | every-section test | Promised delivery dates not recorded, so reliability cannot be measured |
| 16 Loss prevention | Implemented, tested | `sections_b.loss` | loss test | — |
| 17 Forecasting | Implemented, tested | `forecast.py` | forecast test | Thin history in the test database |
| 18 Targets | Implemented, tested | `targets.py` | back-dating test | — |
| 19 Insights | Implemented | `insights.py` | every-section test | Rules only, by design |
| 20 Alerts | Implemented, tested | `alerts.py` | raised-once test | No background scheduler: checks run on opening or on demand |
| 21 Business analyst role | Implemented, tested | `permissions.py` (`analyst`) | permissions test | Owners decide who holds it |
| 22 Reports and exports | Implemented, tested | `export.py`, 14 reports | export test | Scheduled emailed summaries not available (no scheduler) |
| 23 Personalisation | Implemented | `/analytics/layout` | — (browser checked) | — |
| 24 Interface | Implemented | `components/analytics/` | browser sweep | — |
| 25 Architecture | Implemented | read-only sessions, indexes, 60-second cache | read-only test, 20,000-order test | No materialised views (not yet needed) |
| 26 Previous mistakes | Kept | — | full suite | — |
| 27 Testing | Done on synthetic data | `test_analytics.py` (18) | — | Not run on real data |
| 28 Documentation | Done | `BUSINESS-ANALYTICS-GUIDE.md` | — | — |
