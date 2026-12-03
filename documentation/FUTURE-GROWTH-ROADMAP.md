# Future growth roadmap

Version 1.35.0. What to build or change as the business grows, in order, each tied to a trigger so nothing is built before it is needed.

## Where things stand

- One restaurant, one database, one API worker. Tested to 1,000,000 orders of history with every screen under about half a second except the on-demand integrity check (about 7 s). Load tests: PERFORMANCE-TEST-REPORT.md.
- Not multi-branch: sales, stock, shifts and the books have no branch column. A second branch today would need a second, separate system.

## Steps

| # | Step | Trigger | Size of work | Notes |
|---|---|---|---|---|
| 1 | Paid hosting, one address (Option B), domain, verified email sender | before real trading | small | INFRASTRUCTURE-COST-PLAN.md |
| 2 | Weekly encrypted off-site export, automated | before real trading | small | a Render cron job running `pg_dump` and uploading to the owners' storage; needs an object storage account |
| 3 | Uploads to object storage (S3-compatible) instead of the Render disk | deploys need zero downtime, or a second API instance | medium | removes the deploy pause; makes uploads part of a normal backup |
| 4 | Two API workers (Standard plan) | p95 of till requests over 500 ms at lunch for a week, or more than about 60 people working at once | configuration | safe today (SYSTEM-ARCHITECTURE-GUIDE.md); kitchen board falls back to its 10 s poll for boards on the other worker. A shared notification channel (PostgreSQL LISTEN/NOTIFY) would make it instant again |
| 5 | Background jobs | emails or exports start slowing requests | medium | email is sent inside the request today, so a slow provider makes that one request slow. A job table plus a worker process is enough; no message broker needed |
| 6 | Branches | the owners open a second restaurant | large | add `branch_id` to sales, shifts, stock, purchases and journal entries; per-branch permissions; consolidated and per-branch reports; branch on every analytics figure. Plan as its own project with a migration rehearsal |
| 7 | Read replica for analytics | analytics or month-end reports slow the tills (database CPU over 70 % while owners run reports) | small on Render (replica) plus a second connection in `read_db` | analytics already runs read-only |
| 8 | Database HA standby | several branches trading on one database, where an hour down costs more than the standby | configuration (Render) | doubles the database bill |
| 9 | Partitioning of `orders`, `stock_moves`, `journal_lines`, `audit_log` by year | tables over about 50 million rows, or vacuum taking hours | medium | not needed for one restaurant for decades; the date indexes added in 1.35.0 cover today's queries |
| 10 | Archive policy | owners and accountant decide records older than the legal keeping period may move to cold storage | medium | never automatic; Zambian record-keeping periods to be confirmed with the accountant |
| 11 | Metrics and tracing (OpenTelemetry) | more than one service, or incidents hard to diagnose from logs | small | |

## What not to do yet

- No microservices, Kubernetes, message brokers or multi-region set-up. One restaurant's peak is a few requests a second; the measured single worker handled far more (PERFORMANCE-TEST-REPORT.md).
- No caching layer (Redis) for screens: the heavy screens now answer in tens to hundreds of milliseconds from the database itself.
