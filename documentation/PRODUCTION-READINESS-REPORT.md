# Production readiness report

Version 1.35.0, 3 December 2026. Prepared from work in the isolated development and scale stacks. Nothing was pushed, deployed, bought or sent to real people, and no business database was used.

## Recommendation

**Initial commercial launch for one restaurant: NO-GO today, CONDITIONAL GO once the launch blockers below are closed.**
**Enterprise or multi-branch scale: NOT READY** (a planned project, not a blocker for one restaurant).

The software itself is in good shape for one restaurant: the money rules, permissions, offline cash and recovery behave correctly under test, the screens are fast on seven years of synthetic trade, and the server now survives overload and a database outage and recovers by itself. What stops a "go" today is mostly not code: no paid production hosting exists, real email delivery is unconfirmed, backups have not been restored on the real provider, monitoring is not set up, the restaurant's own acceptance testing has not happened, and legal and tax points need a lawyer and the accountant. Each is listed with an owner below.

## In plain words

Think of it as a new building. The structure has been load-tested and passed, and the faults found during testing have been repaired. But the building is not connected to the mains yet (paid hosting), the alarm is not wired to anyone's phone (monitoring), the fire drill has not been held with the real staff (acceptance testing and a restore rehearsal), and the lawyer has not signed the occupancy papers (data protection and tax). Do those, and it can open.

## Launch criteria (directive section 75)

| Criterion | Status | Evidence / what is missing |
|---|---|---|
| All critical business workflows verified | PARTIAL | automated: FINAL-TEST-REPORT.md; by staff on real equipment: UAT not run |
| No unresolved critical security vulnerabilities | MET | SECURITY-AUDIT.md: none open |
| No unresolved high-risk launch-blocking vulnerabilities | MET | SEC-01, SEC-03, SEC-10 fixed and tested |
| No unexplained financial reconciliation differences | MET in tests | ledger balances at 1M orders; ledger summary equals journal; restore totals match. Real-data reconciliation in UAT |
| Required automated regression tests passing | MET | FINAL-TEST-REPORT.md |
| Secure authentication verified | PARTIAL | tests and browser tests pass; **real inbox delivery of codes not confirmed** on staging |
| Required payment integration verified | NOT MET or NOT REQUIRED | Lenco is off. Owners decide: launch with cash and card machines only (no integration needed), or wait for Lenco sandbox sign-off |
| Offline cash operations verified | MET (automated) | real devices in UAT |
| Database migrations verified | MET | Alembic head `7c1d9e3f5a42`, add-only, migrations test; applied to the 1M-order copy in seconds |
| Backup restoration demonstrated | PARTIAL | 6.6 GB export and restore measured and checked in development; **not yet on Render** |
| Production infrastructure configured and verified | NOT MET | not created (needs owners' accounts and approval) |
| Monitoring and alerts operational | NOT MET | built-in health, logs and IT checks exist; external monitor and alerts not set |
| Initial workload capacity demonstrated | MET | PERFORMANCE-TEST-REPORT.md, CAPACITY-PLANNING.md |
| Regulatory requirements confirmed | NOT MET | Data Protection Act 2021 duties, ZRA invoicing and statutory payroll rates to confirm |
| Employee acceptance testing completed | NOT MET | USER-ACCEPTANCE-TESTING.md ready |
| Owner approval obtained | NOT MET | |
| Deployment and rollback procedures prepared | MET | DEPLOYMENT-GUIDE.md, RELEASE-AND-ROLLBACK-GUIDE.md |
| Maintenance responsibilities agreed | PARTIAL | MAINTENANCE-GUIDE.md; names to fill in |

## Launch blockers and who closes them

| # | Blocker | Who | Size |
|---|---|---|---|
| B1 | Choose and create paid hosting (Option B recommended, about $28 a month, or $53 with 7-day recovery) | Owners | an afternoon |
| B2 | Domain, email sender on the domain, confirm codes and reset links arrive in the inbox | Owners, developer | a day |
| B3 | Restore rehearsal on Render; weekly off-site export running | IT, developer | half a day |
| B4 | Uptime monitor and alerts | IT | an hour |
| B5 | UAT on real tills, printers and network, signed by both owners | Staff, owners | 2 to 3 days |
| B6 | Lawyer: data protection duties; accountant: statutory rates and ZRA invoicing | Owners | external |
| B7 | Decide Lenco: launch without it, or sandbox first | Owners | decision |
| B8 | Push 1.35.0 and deploy to staging, check, then production | Developer, with owners' approval | an hour each |

## Readiness by area

| Area | Ready for one restaurant? | Notes |
|---|---|---|
| Till, kitchen, stock, books, payroll, analytics | Yes (automated evidence) | UAT pending |
| Security | Yes, with recommendations | SEC-04, SEC-05/06, SEC-09 open at low or medium |
| Performance at scale | Yes | 1M orders; load tests |
| Resilience | Yes in tests | overload and database outage recovered by themselves |
| Backups and recovery | Procedure yes; production not yet | B3 |
| Hosting | No | B1 |
| Monitoring | Partly | B4 |
| People and process | No | B5, training |
| Legal and tax | No | B6 |

## Measured highlights

- 1,002,001 synthetic orders, 5 million journal lines, 5 million stock moves, 6.6 GB.
- Owner dashboard 14.5 s to 0.5 s; 90-day analytics failed, now 2 s; books 2 to 9 s down to about 20 ms; integrity check over 3 minutes down to 7 s. Same answers before and after.
- Load: one worker, 10 simulated staff (estimated at several times a real lunch rush), till actions p95 260 to 480 ms, no errors. Two workers: about 45 % more throughput.
- Database stopped for 30 s under load: every request answered 503 in about 4 ms, recovered on the first second back, no restart.
- Backup 49 s (865 MB); restore under 2 minutes; every count and money total identical.

## Issues register (directive section 71)

Severity: Critical, High, Medium, Low. All found or confirmed in this work unless dated otherwise.

| Id | Description | Severity | Files | Impact | Reproduction | Correction | Status | Verification | Limitation |
|---|---|---|---|---|---|---|---|---|---|
| ISS-01 | Server froze under a sign-in burst (database calls on the event loop deadlocked with the pool) | High | `main.py`, `lenco.py`, `kitchen.py`, upload routes | whole system down until restart; triggerable by anyone | 50 simulated sign-ins within 3 s on 1.34.3 | blocking work moved to worker threads; async functions reviewed | Fixed | `test_event_loop.py`; load runs 1 to 3, no freeze at 200 | none known |
| ISS-02 | Every upload of a kind saved as `None.<ext>`, each replacing the last | High | `settings_api.py`, `it.py` | menu photos, receipts and problem pictures lost or shown to the wrong people | upload two pictures, both show the second | id set before naming the file | Fixed | 2 new tests in `test_problem_pictures.py` | originals already overwritten cannot be recovered; IT check lists affected records |
| ISS-03 | Analytics and dashboards loaded all orders into Python | High (at scale) | `dashboard.py`, `home.py`, `reports.py` | 14 s to failure at 1M orders | `time_endpoints.py` on the scale copy | SQL aggregation | Fixed | before/after timings, `snapshot.py` identical answers | — |
| ISS-04 | Books summed every journal line | Medium | `books.py`, `expenses.py`, `reports.py` | 2 to 9 s | same | trigger-kept `ledger_day_totals` | Fixed | `test_ledger_totals.py`, integrity check, restore check | — |
| ISS-05 | Integrity check unbounded, `NOT IN` | Medium | `it.py` | over 3 minutes | same | windows, `NOT EXISTS`, materialised CTE | Fixed | 7 s at 1M | windows: older problems found only by the ledger check and restore tests |
| ISS-06 | Missing date indexes | Medium | schema | slow date filters | `EXPLAIN` | 3 indexes | Fixed | timings | — |
| ISS-07 | Stock level lost update under concurrent sales | Medium | `stock.py` | level on screen drifts from movements | 20 simultaneous sales of one dish: drift 800 | row lock, fixed order | Fixed | `test_stock_concurrency.py` | heavy same-ingredient bursts queue on the lock (correct) |
| ISS-08 | argon2 memory per simultaneous check | Medium | `security.py` | could exceed 512 MB | 50 simultaneous sign-ins | two at a time | Fixed | `test_event_loop.py`, load runs | sign-in bursts queue |
| ISS-09 | Sign-in held a database connection through the password check | Medium | `auth.py` | pool exhaustion in bursts | 100 simultaneous sign-ins | connection released first | Fixed | final load run | 100 sign-ins in 5 s on one worker still produce some errors (see report) |
| ISS-10 | Cashier home read the whole day; matched cashiers by name | Medium | `home.py` | 27 % of CPU under load; two same-name cashiers saw each other's sales | profile; `test_home_cashier.py` | SQL totals; match by till owner id | Fixed | 3 tests; p50 870 to 63 ms | — |
| ISS-11 | Self-rename defeats name-based two-person checks | Medium | `admin.py` | self-approval | rename then approve | self-rename refused | Partly fixed | `test_security.py` | checks still by name (SEC-09) |
| ISS-12 | Payments "attention" filter always empty | Low | `dashboard.py` | missed follow-ups | open the filter | counted in SQL | Fixed | timings and snapshot | — |
| ISS-13 | Spoofable client address (1.34.1) | High | `net.py` | rate-limit bypass | forged header | proxy header only | Fixed earlier | `test_client_address.py` | — |
| ISS-14 | Cashiers see all payments | Low | permissions | over-sharing | cashier opens Payments | — | Open | — | owners to decide |
| ISS-15 | Bearer token in browser storage on two-domain hosting | Medium | front end | XSS exposure | — | CSP; Option B removes it | Mitigated | — | — |
| ISS-16 | Email inside the request | Low | `email.py` | slow provider slows that request | — | — | Open (roadmap) | — | — |
| ISS-17 | Kitchen live updates per process | Low | `kitchen.py` | with 2 workers, up to 10 s delay | — | poll fallback | Accepted | — | — |
| ISS-19 | Airtel Zambia refuses connections to Render's addresses | High (launch) | hosting | staff on Airtel cannot reach a server on Render directly, with or without a custom domain | `Test-NetConnection 216.24.57.18 -Port 443` on Airtel: refused | 1.35.2 relays the API through the app's Vercel address | Fixed for staging | stand-in relay test; to confirm on Airtel | production must keep a relay (Vercel Pro) or host where Airtel connects; test MTN and Zamtel too |
| ISS-18 | Real email delivery unconfirmed | High (launch) | staging config | no codes, no sign-in for owners | owner reported no codes | Brevo key set by owner; sends accepted (201) | Open | owner to check Brevo logs and Spam | — |

## Checkpoint (directive section 73)

- Branch `analytics`, last commit before this work cf33918 (1.34.3). 1.35.0 is committed locally as described in the hand-over; **not pushed, not deployed**.
- Implemented and tested: ISS-01 to ISS-12, the scale tooling, 29 documents.
- Measured: database timings at 1M orders, load runs 0 to 3 and the final run, endurance, database outage, backup and restore.
- Estimated (marked as such): real-people equivalence of simulated users, capacity on Render hardware, yearly growth.
- Proposed (need owners): RPO 15 minutes, RTO 2 hours, service levels, hosting option and sizes.
- Blocked: Lenco (no sandbox keys); production hosting, domain, monitoring (accounts and approval); UAT (staff).

## The documents (directive section 70)

PRODUCTION-READINESS-REPORT, GO-LIVE-CHECKLIST, REQUIREMENTS-TRACEABILITY, FINAL-TEST-REPORT, SECURITY-AUDIT, AUTHENTICATION-SECURITY-GUIDE, INCIDENT-RESPONSE-PLAN, SECRET-MANAGEMENT-GUIDE, INFRASTRUCTURE-REQUIREMENTS, INFRASTRUCTURE-ARCHITECTURE, DEPLOYMENT-GUIDE, INFRASTRUCTURE-COST-PLAN, MONITORING-AND-ALERTING-GUIDE, SCALABILITY-ASSESSMENT, CAPACITY-PLANNING, PERFORMANCE-TEST-REPORT, DATABASE-PERFORMANCE-REPORT, FUTURE-GROWTH-ROADMAP, DISASTER-RECOVERY-PLAN, BACKUP-AND-RESTORATION-GUIDE, RELEASE-AND-ROLLBACK-GUIDE, USER-ACCEPTANCE-TESTING, EMPLOYEE-TRAINING-GUIDE, OFFLINE-OPERATIONS-GUIDE, PRODUCTION-DATA-INITIALIZATION, MAINTENANCE-GUIDE, CODEBASE-GUIDE, DEVELOPER-LEARNING-GUIDE, SYSTEM-ARCHITECTURE-GUIDE: all in `documentation/`.

## What changed, technically (directive section 74)

- **SQL aggregation**: `dashboard._paid_totals` and `_paid_by_day` (Lusaka day via `timezone()`), analytics, overview, payments, home money/month/cashier, reports dashboard.
- **Ledger summary**: `ledger_day_totals` (account, day, debit, credit), PL/pgSQL triggers on journal lines and entries (insert, update, delete, status and date changes), backfill on first run under a table lock, `services/ledger.account_sums`, integrity check `ledger_totals`; Alembic `7c1d9e3f5a42`.
- **Indexes**: `orders(created_at)`, `stock_moves(created_at)`, `stock_moves(ingredient_id, created_at)`.
- **Integrity**: 90/365-day windows, `NOT EXISTS`, `MATERIALIZED` CTE, new `uploads_sharing_one_file` check.
- **Resilience**: `_off_the_loop` (run_in_threadpool) for middleware and error handler; upload routes as plain `def`; Lenco webhook and kitchen socket checks on worker threads; `current_controls` cached 3 s; argon2 semaphore; sign-in releases its connection; 30 s statement limit; 10 s pool and connect timeouts; request ids and slow-request log.
- **Correctness**: upload ids set before the file is named; stock level `SELECT ... FOR UPDATE` in a fixed order with `INSERT ... ON CONFLICT DO NOTHING`; cashier home by till owner id; self-rename refused.
- **Tests added**: `test_ledger_totals.py`, `test_role_matrix.py`, `test_event_loop.py`, `test_home_cashier.py`, `test_stock_concurrency.py`, upload tests, self-rename test; `tests/scale/` tooling.
