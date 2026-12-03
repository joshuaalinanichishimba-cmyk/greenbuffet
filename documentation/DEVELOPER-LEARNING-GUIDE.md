# Developer learning guide

## Concepts to keep in mind

- **Routes, services, models:** a route is the HTTP entry point, a service contains reusable business rules, and a model maps Python objects to database tables. Keep validation at the request boundary and financial invariants in trusted backend logic.
- **Transactions and idempotency:** a sale and its payment, stock effects, and ledger entries must succeed together or be recoverable together. A retry must not post the same sale twice; unique IDs and database constraints are stronger than a frontend button lock.
- **Authentication and authorization:** authentication proves which account is calling; authorization checks what that account may do. A hidden button is not permission enforcement. Every protected API action must enforce role/owner rules on the server.
- **Schema migration:** `create_all()` creates missing tables but does not evolve existing tables. The custom helper adds columns. Since Stage 28B the seed path keeps retired tables and columns (`keep_retired`) instead of dropping them. Read [DATABASE-MIGRATION-REVIEW.md](DATABASE-MIGRATION-REVIEW.md) before any database update work.
- **Offline operation:** the browser can queue eligible cash actions, but the backend must re-check identity, ownership, prices, and duplicate IDs when synchronization resumes. Offline mode cannot safely assume a payment provider has confirmed funds.
- **Test isolation:** integration tests are programs that can write data and send messages. The test guard proves the target is a loopback synthetic database and API, and redirects email to files. Never weaken that guard to make a test convenient.

## How to investigate a change

1. Find the route, schema, model, service, and frontend caller for the feature.
2. Trace which account/permission protects the route and what transaction boundaries exist.
3. Find tests that exercise success, denial, duplicate/retry, and failure recovery.
4. Identify database changes and backup/restore consequences before editing.
5. Write acceptance criteria in restaurant terms and enforce them in backend tests.
6. Use isolated data, run the targeted tests, then the full safe suite and build. Record the actual result and environment.

- **Row locks for money:** two requests can read the same order at once. `SELECT ... FOR UPDATE` (`with_for_update()` in SQLAlchemy) makes the second wait until the first commits, then it reads the new state. Refunds, owner approvals, clocking decisions and Lenco collections all lock before deciding.
- **Savepoints:** `post_safely` runs a posting inside a savepoint. If it fails only the posting is undone, the sale is kept, and the failure is recorded as a task. Swallowing the error (`except: pass`) would leave the books silently wrong.
- **Four eyes:** whoever asks never decides. Look for this rule in `dual.py`, `hours.py` (`_decider_allowed`) and `banking.py` (reconciliation approval).
- **Don't trust the messenger:** a webhook or a browser can claim a payment succeeded. `services/lenco.py` asks Lenco's status API itself and compares the amount in whole ngwee before writing a payment.
- **Fail closed:** `core/config.py` refuses to start rather than run with unsafe settings. A start-up error is cheaper than a breach.

- **One definition per figure:** `services/analytics/metrics.py` says what each figure means; every screen, export and test uses it. Two screens computing "net sales" two ways is how reports start to disagree.
- **Read-only by construction:** analytics reads run in `SET TRANSACTION READ ONLY` with a statement time limit (`read_db` in `api/v1/analytics.py`). A test proves a write is refused.
- **Time zones are business rules:** the restaurant's day is Africa/Lusaka (UTC+2). Using the UTC date put sales made after midnight on the previous day until 1.28.2. Use a Lusaka date for anything a person would call "today".
- **Missing is not zero:** `None` travels all the way to the screen as "Not available". Averaging a missing cost as 0 would make an item look perfectly profitable.

## Current learning priorities

Start with PostgreSQL transactions, row locks and savepoints (read `services/recovery.py`, then the `refund` route in `api/v1/sales.py`), then FastAPI dependencies and role checks (`core/permissions.py`), then the dual-approval flow end to end (`services/dual.py` and `tests/test_dual.py`), then schema evolution (`core/schema_update.py` and DATABASE-MIGRATION-REVIEW.md). Read the tests first: each one is a sentence about what the restaurant needs.


## Lessons from the scale and load work (1.35.0)

- **Let the database add up.** Loading every sale into Python to total it works with a hundred orders and fails with a million: the owner dashboard took 14 s and the 90-day analytics failed outright. `SUM`, `COUNT` and `GROUP BY` in SQL return a handful of rows instead of millions. Compare `dashboard.analytics` before and after in git.
- **Summaries kept by the database.** The books read `ledger_day_totals` (one row per account per day) instead of five million journal lines. A trigger updates it in the same transaction as every journal change, so it can never drift; the integrity check `ledger_totals` proves it against the journal. Read `keep_ledger_totals` in `core/schema_update.py` and `tests/test_ledger_totals.py`.
- **An index must match the filter.** `orders.created_at`, `stock_moves (ingredient_id, created_at)` and `orders.paid_at` turned full-table scans into range reads. `EXPLAIN (ANALYZE, BUFFERS)` on the slow query tells you which one is missing.
- **`NOT IN (subquery)` is a trap.** With a NULL in the subquery it returns nothing, and PostgreSQL cannot turn it into an anti-join. Use `NOT EXISTS`.
- **Never block the event loop.** An `async def` route, middleware or exception handler runs on the one loop every request shares. A database call there freezes the whole server while it waits; under a burst it froze for good (SECURITY-AUDIT.md SEC-01). Use plain `def` routes (FastAPI runs them on worker threads) or `run_in_threadpool`. `tests/test_event_loop.py` lists every async function with the reason it is safe.
- **Give a row its id before you use it.** SQLAlchemy fills `default=` values when the row is flushed, not when the object is made. Naming a file after `doc.id` before the flush named every upload `None.jpg`. Pass `id=new_id()` or call `db.flush()` first.
- **Ration expensive work.** argon2 uses 64 MB per check on purpose. Fifty at once would need 3 GB. `core/security.py` runs at most two at a time.
- **Measure, then change.** `tests/scale/` builds a million-order copy (`make_dataset.py`), times every screen (`time_endpoints.py`), proves the answers did not change (`snapshot.py`) and runs a restaurant's day as load (`locustfile.py`).
