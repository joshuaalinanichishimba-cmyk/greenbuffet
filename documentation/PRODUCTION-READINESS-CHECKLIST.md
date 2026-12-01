# Production readiness checklist

This is an evidence checklist, not a declaration that the system is ready. Mark an item complete only with a linked test/report and environment evidence. No production access or deployment was performed for this checklist.

## Requirements and scope

- [ ] Preserve full authoritative 114-section text in `MASTER-PRODUCTION-SPECIFICATION.md`.
- [ ] Trace every requirement to source, tests, dependencies and measurable acceptance criteria.
- [ ] Review owner-approved scope and data retention for historical delivery/catering/customer records.

## Data safety and recovery

- [x] Remove destructive cleanup from routine initialization. Evidence: `keep_retired` in `schema_update.py`; `test_critical.py::test_no_destructive_sql_in_the_application`, `test_retired_history_is_kept_and_only_made_optional`. (A versioned migration plan is still open, next item.)
- [ ] Versioned migration history (Alembic baseline from an isolated copy).
- [ ] Inventory schema and representative historical records; compare legacy and target structures.
- [ ] Create independent encrypted backups with checksums and retention policy.
- [ ] Restore into an isolated database and verify rows, relationships, balances, sequences and app reads.
- [ ] Exercise migration, failure recovery, and reconciliation without touching valued records.

## Authentication and cybersecurity

- [x] Fail startup closed for missing/default/weak JWT signing secrets and unsafe environment combinations. Evidence: `Settings._safe_for_environment`; five tests in `test_critical.py`. Not yet observed on a real staging host.
- [x] Prove demo/test sign-in and 2FA bypass cannot activate in staging or production. Evidence: `settings.test_sign_in_allowed`; `test_critical.py::test_test_sign_in_never_applies_in_staging_or_production`.
- [ ] Verify password, email verification/change, recovery, two-step, session revocation, owner rules and IT permissions against specification.
- [ ] Review browser token storage/XSS exposure, CORS, rate limits, uploads, logs, CSP and security headers.
- [ ] Confirm secrets use deployment secret stores and are absent from images, logs, source and client bundles.

## Financial integrity and operations

- [ ] Prove server-authoritative prices, cash/split flows, refunds, duplicate prevention, journal balance, shifts, stock deduction, offline sync and report reconciliation.
- [ ] Test concurrent sale/payment/offline retries and database uniqueness under contention.
- [ ] Verify Lenco sandbox callbacks, signatures, replay prevention, amount/currency/order matching and settlement reconciliation before any live keys. Partly: the rules are built and tested against a fake Lenco (`test_lenco.py`, 11 tests); nothing tested against Lenco's sandbox yet. See LENCO-INTEGRATION-PLAN.md.
- [ ] Verify accounting, ZRA Smart Invoice, payroll and statutory calculations against the specification and current authoritative rules.
- [ ] Complete role workflows for owner, manager, cashier, kitchen, accountant and IT; hardware-dependent items require physical-device evidence.

- [x] Concurrent refunds cannot exceed what was paid; a repeated refund request refunds once. Evidence: `test_critical.py` refund tests (four simultaneous refunds).
- [x] Accounting failures are kept and block month end instead of being ignored. Evidence: `recovery.py`; `test_critical.py` accounting task tests.
- [x] Sensitive actions need both owners (no self-approval, no double approval, expiry, exact execution). Evidence: `dual.py`; `test_dual.py` (12 tests).
- [x] Clocking corrections and overtime decided by someone else, original times kept, final payroll not changed. Evidence: `test_hours.py` (11 tests).
- [x] Bank reconciliation with a second approver and locking. Evidence: `test_banking.py` (9 tests).
- [ ] Owners set the overtime policy (rates are not assumed).

## Infrastructure and release

- [ ] Validate selected Vercel/Render/PostgreSQL configuration, TLS, CORS, health/readiness checks and storage lifecycle.
- [ ] Verify object-storage access controls and backup inclusion.
- [ ] Establish monitoring, alert routing, log retention, incident response and service ownership.
- [ ] Complete staging deploy, migration, restore and acceptance run using nonproduction secrets/data.
- [ ] Approve a rollback/recovery plan and production checklist before any go-live action.
