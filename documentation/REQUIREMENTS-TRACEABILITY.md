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

## Commercial readiness and scalability directive (3 December 2026)

Classification per directive section 5. Evidence names a file, a test or a measurement. "Not applicable" means the section asks for a decision or a physical step that code cannot satisfy; the document that prepares it is named. Details of each measurement: PERFORMANCE-TEST-REPORT.md and DATABASE-PERFORMANCE-REPORT.md.

| § | Requirement | Status | Evidence | Remaining |
|---|---|---|---|---|
| 4 | Inspect existing implementation | PASS | git state cf33918 + working tree; this table | — |
| 6 | Keep the approved stack | PASS | FastAPI, PostgreSQL, Vue, Vercel/Render unchanged; no new runtime services | — |
| 7 | Architecture review | PASS | SYSTEM-ARCHITECTURE-GUIDE.md, INFRASTRUCTURE-ARCHITECTURE.md | — |
| 8 | Growth scenarios | PASS (plan) | FUTURE-GROWTH-ROADMAP.md, CAPACITY-PLANNING.md | — |
| 9 | Vertical and horizontal scalability | PARTIAL | one vs two workers measured; multi-worker safety reviewed (kitchen poll fallback, per-process caches) | multiple instances not tested |
| 10 | PostgreSQL scalability | PASS at 1M orders | DATABASE-PERFORMANCE-REPORT.md | Render hardware not measured |
| 11 | Large datasets | PASS | `tests/scale/make_dataset.py`; 1,002,001 orders, 5M stock moves, 5M journal lines | 5M orders not generated (disk and time); 1M is about seven years at 400/day |
| 12 | Query optimisation with before/after | PASS | 15 screens measured before/after, answers compared by `snapshot.py` | — |
| 13 | Connection management | PASS | pool limits, 10 s connect and pool timeouts, 30 s statement limit; pool exhaustion no longer freezes the server (SEC-01) | — |
| 14 | Partitioning, archiving, retention | PASS (plan) | FUTURE-GROWTH-ROADMAP.md steps 9 to 10; nothing deleted automatically | owners' retention decision |
| 15 | Read replicas, analytics isolation | PARTIAL | analytics read-only transactions with time limit; replica plan with trigger | no replica (not needed) |
| 16 | Backend performance | PASS | SQL aggregation, profile under load (py-spy), cashier home rewritten | — |
| 17 | Caching | PASS | analytics 60 s cache, controls 3 s cache, `ledger_day_totals` as a maintained summary; no Redis (not needed) | — |
| 18 | Background jobs | NOT IMPLEMENTED (by choice) | email in-request; plan in roadmap step 5 | add when a trigger is hit |
| 19 | Multi-branch readiness | NOT IMPLEMENTED | no branch column; design in roadmap step 6 | large project when owners open a branch |
| 20 | HA and failure resilience | PARTIAL | offline tills, health check, statement limit, recovery from overload measured | Render HA not configured (cost) |
| 21 | Real-time scalability | PARTIAL | WebSocket per process, 10 s poll fallback across workers | shared channel (LISTEN/NOTIFY) if needed |
| 22 | Frontend performance | PASS | built bundle cached immutable; screens checked at 11 sizes (1.29.0) | real devices not measured |
| 23 | Functional verification | PASS (automated) | FINAL-TEST-REPORT.md | UAT not run |
| 24 | Authentication and email 2FA | PARTIAL | tests and browser tests pass; Brevo accepts sends on staging | delivery to the inbox not confirmed by the owner |
| 25 | Rate limiting | PASS | database-backed limits; 405 concurrent attempts test; sign-in burst no longer freezes the server | — |
| 26 | Security review | PASS with open low items | SECURITY-AUDIT.md (2 new findings fixed) | external pen test |
| 27 | RBAC by direct API calls | PASS | `test_role_matrix.py` (7) | SEC-04 owners to decide |
| 28 | Financial accuracy | PASS | ledger balances at 1M orders; ledger totals checked against journal; money tests | real-data reconciliation in UAT |
| 29 | Concurrency and idempotency | PASS | retried payments, simultaneous refunds, two tills one order; zero duplicate payments under load | — |
| 30 | Inventory and procurement | PASS (automated) | `test_cards_and_stock.py`, money flows | physical count in UAT |
| 31 | Payroll and tax | PARTIAL | rules built, rates entered by the accountant, none invented | accountant to verify current statutory rates |
| 32 | PWA and offline | PASS (automated) | `test_offline.py`, `test_offline_devices.py`, browser business-day test (1.30.0) | real devices in UAT |
| 33 | Offline kitchen, local network | PARTIAL | tickets print at the till offline; PC fallback exists | on-site network test |
| 34 | BI scalability | PASS | analytics at 1M orders: 493 ms (30 days), 2,049 ms (90 days) | — |
| 35 | Lenco | BLOCKED | built and tested against a fake; off | sandbox keys from Lenco |
| 36 | Email reliability | PARTIAL | Brevo HTTPS transport, email log, IT status | inbox delivery not confirmed; no retry queue |
| 37 | Object storage, large files | PARTIAL | Render disk; size limits; **bug fixed: every upload overwrote one file** | object storage in roadmap |
| 38 | Migrations, history preserved | PASS | Alembic `7c1d9e3f5a42`, add-only, `test_migrations.py`, no destructive SQL test | — |
| 39 | Automated backups | PARTIAL | PC scripts; Render daily backups (paid plans); dump and restore timed at 1M orders | off-site job not scheduled |
| 40 | Disaster recovery | PARTIAL | DISASTER-RECOVERY-PLAN.md; restore measured | Render restore not rehearsed |
| 41 | Vercel | PARTIAL | `vercel.json`; Hobby terms forbid commercial use (verified) | Pro or Option B decision |
| 42 | Render backend | PARTIAL | `render.yaml`; staging runs | paid plan not created |
| 43 | Render PostgreSQL | PARTIAL | prices and PITR verified | not created |
| 44 | Domain and DNS | NOT APPLICABLE until bought | DEPLOYMENT-GUIDE.md step 3 | owners |
| 45 | Infrastructure as code | PASS | `render.yaml`, `vercel.json`, `checks.yml`, `deploy/` | DNS and alerts manual |
| 46 | Secrets | PASS | SECRET-MANAGEMENT-GUIDE.md; fail-closed settings; no secret in the bundle | — |
| 47 | Monitoring | PARTIAL | health, request ids, slow-request log, IT workspace | external monitor not set |
| 48 | SLOs | PASS (proposed) | MONITORING-AND-ALERTING-GUIDE.md with measured values | owners to agree |
| 49 | Alerting | NOT IMPLEMENTED | alert list prepared | needs accounts |
| 50 | IT dashboard | PASS | IT workspace; new checks `ledger_totals`, `uploads_sharing_one_file`; `/it/connection` | — |
| 51–52 | Load testing at levels | PARTIAL | 10, 25, 50, 100, 200 simulated users measured; 500 and 1000 not run | the 2-CPU sandbox saturates at 50; higher levels would measure the sandbox, not the system |
| 53 | Long-duration stability | PARTIAL | see PERFORMANCE-TEST-REPORT.md | hours-long soak not run |
| 54 | Failure injection | PARTIAL | overload and recovery; database stop and restart; statement limit | provider-level failures not testable here |
| 55 | CI/CD | PARTIAL | `checks.yml`; Render deploys only on green | workflow not yet run on GitHub for 1.35.0 |
| 56 | Minimal-downtime deploy | PARTIAL | health-gated deploys; disk causes a short pause | object storage removes it |
| 57 | UX and accessibility | PARTIAL | earlier stages' checks | no full accessibility audit in this stage |
| 58 | Browser and hardware | PARTIAL | Chromium at all sizes | real printers, tablets, Safari |
| 59 | Production data initialisation | PASS (procedure) | PRODUCTION-DATA-INITIALIZATION.md | done at go-live |
| 60 | UAT | NOT IMPLEMENTED (needs staff) | USER-ACCEPTANCE-TESTING.md | restaurant staff |
| 61 | Training | PASS (plan) | EMPLOYEE-TRAINING-GUIDE.md | sessions |
| 62 | Physical infrastructure | PASS (requirements) | INFRASTRUCTURE-REQUIREMENTS.md | purchases by owners |
| 63 | Cost and capacity | PASS | INFRASTRUCTURE-COST-PLAN.md (prices fetched 3 Dec), CAPACITY-PLANNING.md | — |
| 64 | Scaling roadmap with triggers | PASS | FUTURE-GROWTH-ROADMAP.md | — |
| 65 | Privacy and governance | PARTIAL | personal data listed; access by role; no automatic deletion | legal advice on the Data Protection Act 2021 |
| 66 | Incident response | PASS | INCIDENT-RESPONSE-PLAN.md | contacts to fill in |
| 67 | Maintenance | PASS | MAINTENANCE-GUIDE.md | — |
| 68 | Previous mistakes avoided | PASS | no destructive SQL, no force-push, no push or deploy, tests only on `greenbuffet_test_*` loopback databases | — |
| 69 | Automated tests | PASS | FINAL-TEST-REPORT.md | — |
| 70 | Documents | PASS | 29 documents listed in PRODUCTION-READINESS-REPORT.md | — |
| 71 | Issue records | PASS | PRODUCTION-READINESS-REPORT.md issues register | — |
| 75 | GO/NO-GO | PASS | PRODUCTION-READINESS-REPORT.md | — |

## 1.49.0 — management sign-in convenience (see AUTH-CONVENIENCE-1.49.md)

| Requirement | Status | Source | Tests |
|---|---|---|---|
| Passkey sign-in without email code (management) | PASS (emulated authenticator) | `api/v1/passkeys.py` | `test_auth_convenience_149.py` passkey tests |
| Trusted device up to 30 days, owner-set 0/1/7/14/30, reduced limit applies to existing trust | PASS | `api/v1/auth.py` `_trusted`, `services/accounts.py` | trust tests in `test_auth_convenience_149.py`, `test_signin_protection.py::test_owners_and_it_trust_follows_the_owners_management_setting` |
| Trust ends on password reset, email change, role change, suspension | PASS | `_trusted`, `revoke_trusted` calls | `test_email_change_role_change_and_password_reset_end_device_trust` |
| HttpOnly remembered-device cookie | PASS | `set_trust_cookie` | `test_remembered_device_cookie_is_httponly_when_signed_in_by_cookie` |
| Screen lock instead of sign-out (15 / IT 10 min), warning, manual lock, tab sync | PASS (server) / headless only (UI) | `core/permissions.py`, `services/presence.ts` | idle-lock tests; cashier 5-minute sign-out unchanged test |
| Unlock with passkey or password | PASS (emulated) | `/auth/unlock/passkey` | `test_passkey_unlocks_only_its_own_screen` and lock test |
| Step-up "Confirm it's you", server-enforced, 5 min | PASS | `require_fresh`, `check_fresh` | 428 tests, trusted session refused, passkey confirm, headless dialog check |
| Security notification emails | PASS (sent to file sink in tests) | `email.send_security_change` | covered indirectly by flows |
| IT auth diagnostics (counts only) | PASS | `GET /it/auth` | `test_it_sees_management_sign_in_counts_without_personal_details` |
| Help page and device instructions | PASS (headless screenshot) | `views/SignInHelpView.vue` | browser check |
| Real-device and real-user testing | NOT DONE | — | needs staff phones and computers |
