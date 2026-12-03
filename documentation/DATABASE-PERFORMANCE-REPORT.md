# Database performance report

Version 1.35.0, measured 2 to 3 December 2026 on the isolated scale stack. Synthetic data only; no business database was used.

## In plain words

We filled a copy of the system with about seven years of trade at 400 orders a day (a million orders) and timed every screen. Before the changes, the owner's dashboard took 14 seconds, the 90-day analytics view ran for nearly a minute and then failed, and the IT integrity check ran for over three minutes without finishing. After the changes, every screen but one answers in under half a second; the exception, the on-demand integrity check, takes about 7 seconds. The figures each screen shows are the same before and after.

## Environment

| Item | Value |
|---|---|
| Machine | 2 CPUs, 7 GB memory, shared with the load generator |
| PostgreSQL | 16, separate cluster on port 55433, default settings, `pg_stat_statements` on |
| API | uvicorn, 1 worker, the same machine |
| Old code | commit cf33918 (1.34.3), served on port 18101 against the same data |
| New code | 1.35.0 working tree |

Production hardware differs (Render 0.5c-1g database, a separate machine for the API, a network between them). These timings are server-side, without the internet round trip from Kitwe.

## The dataset

Built by `tests/scale/make_dataset.py`, which clones a real sale made through the API (order, lines, payment, stock moves, journal entry and lines, kitchen items, audit rows) with `INSERT ... SELECT generate_series`, spread across days and hours. It refuses any database not named `greenbuffet_test_*` on a loopback address.

| Table | Rows |
|---|---|
| orders | 1,002,001 |
| order lines | about 2.0 million |
| payments | about 982,000 |
| stock moves | about 5.0 million |
| journal entries | about 2.0 million |
| journal lines | about 5.0 million |
| audit log | about 2.0 million |
| kitchen items | about 2.0 million |
| Database size | about 6.9 GB |

The ledger balances to zero. Known quirk: when the generator's dates were shifted back by 122 days, most journal entries were not shifted with their orders, so entries lead their orders by 122 days. Old and new code read the same rows, so the comparison is fair; date-sensitive figures (for example "this month") are synthetic.

An earlier checkpoint at 100,000 orders already showed the slowest screen at about 2 seconds.

## Before and after, 1,000,000 orders

Each figure is one warm request (`tests/scale/time_endpoints.py` and `snapshot.py`). `snapshot.py check` confirmed the JSON answers are identical between old and new code, except the order of best sellers that sold exactly the same amount (the old code's order was arbitrary; the new code breaks ties by name).

| Screen | Before (1.34.3) | After (1.35.0) |
|---|---|---|
| Owner analytics `/dashboard/analytics` | 14,472 ms | 493 ms |
| Analytics, 90 days | 57,293 ms then a database error | 2,049 ms |
| Dashboard overview | 2,240 ms | 419 ms |
| Payments | 1,833 ms | 48 ms |
| Home: money | 5,008 ms | 56 ms |
| Home: month | 1,687 ms | 23 ms |
| Reports dashboard | 3,179 ms | 121 ms |
| Books: periods | 8,988 ms | 73 ms |
| Trial balance | 2,323 ms | 22 ms |
| Balance sheet | 2,450 ms | 22 ms |
| Cash flow | 2,464 ms | 20 ms |
| IT integrity check | over 180,000 ms (stopped) | about 7,000 ms |
| End of day | 1,102 ms | 181 ms |
| Home: cashier | 1,458 ms | 532 ms (further reduced in 1.35.0 after the load test; see below) |
| Today's sales | 1,113 ms | 197 ms |

All 114 GET screens after the changes: median 15 ms, 95th percentile 304 ms; 108 of 111 timed screens under 500 ms. The slowest are the integrity check (about 7 s, run on demand by IT) and IT repairs preview (about 0.9 s).

## What was changed, and why

| Cause | Fix | Where |
|---|---|---|
| Screens loaded every paid order of the period into Python and added them up | `SUM`, `COUNT`, `GROUP BY` in SQL; per-day grouping by the Lusaka date in SQL (`timezone('Africa/Lusaka', paid_at)`) | `dashboard.py` (`_paid_totals`, `_paid_by_day`, analytics, overview, payments), `home.py`, `reports.py` |
| The books summed every journal line on every request | `ledger_day_totals`: one row per account per day, kept by triggers on `journal_lines` and `journal_entries` in the same transaction; statements read it | `models/books.py`, `core/schema_update.py` (`keep_ledger_totals`), `services/ledger.py`, `books.py`, `expenses.py`; Alembic `7c1d9e3f5a42` |
| Date filters on unindexed columns | indexes `orders (created_at)`, `stock_moves (created_at)`, `stock_moves (ingredient_id, created_at)` | `schema_update.UNIQUE_INDEXES`, Alembic `7c1d9e3f5a42` |
| `NOT IN (subquery)` in integrity checks: no anti-join, quadratic | `NOT EXISTS` | `it.py` |
| Integrity checks over all history | 90-day window for order checks, 365 days for duplicate references; the ledger check covers all history through the summary table | `it.py` |
| `LIMIT` on the unbalanced-journals check made PostgreSQL choose a slow merge join (25 s) | the grouping as a `MATERIALIZED` CTE, then the limit (about 2 s) | `it.py` |
| Payments screen counted "needs attention" in Python (and the filter was always empty) | counted in SQL; the filter now works | `dashboard.py` |
| Till attention list recalculated every shift | reads the stored variance | `home.py` |
| Cashier home read every order of the day and every kitchen item | totals in SQL; only orders with an unfinished kitchen ticket read for the pass | `home.py` (after the load test) |

Cost of the changes:

- Backfilling `ledger_day_totals` from 5 million journal lines took about 5 seconds.
- Building the new indexes on 5 million stock moves took about 8 seconds, inside `python -m app.migrate`.
- Each journal line now also updates one summary row (an upsert). It is not measurable in the till timings below.

## Safety of the summary table

- Kept by triggers, so no code path can forget it: inserts, updates, deletes, re-dating an entry, a draft becoming posted, reversals.
- `tests/test_ledger_totals.py` exercises each of those and checks `account_sums` against direct journal sums.
- The integrity check `ledger_totals` (critical) compares every account and day with the journal.
- If it ever drifts, it can be rebuilt from the journal; the journal stays the record.

## Connection management

- Pool: 10 connections plus 20 overflow per process, 10 s to wait for one, 10 s to connect.
- Every statement is limited to 30 s (`DB_STATEMENT_TIMEOUT_MS`); the person sees a plain message instead of a hung screen.
- One API process can open up to 30 connections. Before adding workers or instances, check the database's connection limit in the Render dashboard (it was not checked here) and keep the total below it, or lower the pool size.

## Recommendations

1. Keep `pg_stat_statements` on in production (Render supports it) and review the top 10 statements monthly.
2. Run `ANALYZE` after any large import.
3. Partitioning, archiving and read replicas are not needed for one restaurant (FUTURE-GROWTH-ROADMAP.md lists the triggers).
