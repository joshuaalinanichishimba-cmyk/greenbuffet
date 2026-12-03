# Scalability assessment

Version 1.35.0. Where the system stands on growth, part by part, with the evidence and the first thing that would limit it. Separate from launch readiness: a system can be right for one restaurant without being ready for fifty branches.

## Summary

| Scale | Verdict | Evidence |
|---|---|---|
| One restaurant, years of history | **Ready** (on the code side) | 1,000,000 orders tested; screens under about 0.5 s; load test headroom several times a lunch rush |
| One very busy restaurant | **Ready with a plan change** | two workers measured: about 45 % more throughput on the test machine, needs the 2 GB plan |
| 2 to 3 branches | **Not ready** | no branch on sales, stock, shifts or the books |
| 10+ branches | **Not ready** | branches, then read replica, object storage, background jobs, HA (FUTURE-GROWTH-ROADMAP.md) |

## Part by part

| Part | Today | First limit | Evidence | Next step when needed |
|---|---|---|---|---|
| API process | 1 worker, synchronous routes on a thread pool | CPU: about 19 requests a second per worker on the test machine | PERFORMANCE-TEST-REPORT.md runs 2 and 3 | second worker (configuration), then a second instance |
| Event loop | no blocking calls in async code (test-guarded) | — | SEC-01 fix, `test_event_loop.py` | — |
| Database reads | aggregation in SQL, maintained ledger summary, date indexes | heavy analytics over long periods (90 days: about 2 s at 1M orders) | DATABASE-PERFORMANCE-REPORT.md | read replica for analytics |
| Database writes | row locks for payments, refunds, stock levels; unique indexes for idempotency | the same ingredients' stock rows under extreme sales rates | run 3 at 100 people; `test_stock_concurrency.py` | not needed for one restaurant; for branches, stock per branch splits the rows |
| Connections | pool 30 per process, 10 s waits, 30 s statement limit | plan's connection limit when adding workers | monitor: 33 per worker at peak | lower pool size per worker, or a pooler (PgBouncer) at several instances |
| Sign-in | argon2, two at a time per process | a burst of 100 sign-ins in 5 s takes several seconds to clear | runs 2 and 3; final run | more workers; it is a deliberate cost |
| Real-time kitchen | WebSocket per process, poll every 5 to 10 s | across workers, live updates fall back to the poll | SYSTEM-ARCHITECTURE-GUIDE.md | PostgreSQL LISTEN/NOTIFY |
| Caching | analytics 60 s per process; controls 3 s | after a target change, another worker can show the old figure for a minute | code review | shared cache only if needed |
| Files | Render disk | single instance only; deploy pause | `render.yaml` | object storage |
| Email | sent inside the request | a slow provider slows that request | code review | job table and worker |
| Offline | each till keeps and signs its own sales | device storage (warnings shown) | 1.30.0 to 1.33.0 tests | — |
| Data volume | nothing deleted; about 1 GB a year | none for decades at one restaurant | 1M-order tests | partitioning by year at tens of millions of rows |

## Bottlenecks found and removed in this work

1. Screens adding up every order in Python (14 s to minutes at 1M orders): now SQL aggregation.
2. Books summing every journal line: now a trigger-maintained daily summary.
3. Missing date indexes: added.
4. Integrity checks scanning all history with `NOT IN`: now windows and `NOT EXISTS`.
5. The server freezing when the connection pool filled: database calls moved off the event loop.
6. Password checks able to use more memory than the server has: rationed.
7. Sign-in holding a database connection during the password check: released first.
8. Cashier home reading the whole day's trade: now only what it shows.
9. Stock level lost updates under concurrent sales: row lock in a fixed order.

## Risks that remain

- Real hosting performance is unmeasured (sandbox cannot reach Render).
- Multi-branch work is a large change and must be planned as its own project.
- Two-person checks match people by name on some records (SECURITY-AUDIT.md SEC-09); with branches and more staff, moving them to account ids becomes more important.
