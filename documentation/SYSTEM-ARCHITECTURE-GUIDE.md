# System architecture guide

Version 1.35.0. How the parts of The Green Buffet fit together. For where files are, see CODEBASE-GUIDE.md; for the hosting, INFRASTRUCTURE-ARCHITECTURE.md.

## In plain words

There are three parts. The **screens** run in the browser on tills, phones and laptops, and can be installed like an app. The **server** (the API) checks who you are, applies the restaurant's rules and does the sums. The **database** keeps every record. The screens never decide anything about money: they ask the server, and the server writes to the database in one go or not at all.

When the internet or server is down, the till keeps selling cash from the menu kept on the device. It signs each sale, keeps it encrypted on the device, and sends it when the server answers. The server checks every one before it counts.

## Components

```
 Browser (Vue 3, installable PWA)
   - service worker: keeps the screens and the menu on the device
   - offline queue: signed, encrypted cash sales (IndexedDB)
   - receipt printing: USB (WebUSB) or the print window
        |
        | HTTPS, JSON. Sign-in: HttpOnly cookie on one domain,
        | bearer token across two domains. Kitchen: WebSocket + poll.
        v
 API (FastAPI on uvicorn, Python 3.13)
   - core/: settings that refuse unsafe values, database pool with a
     30 s statement limit, security headers, request ids, rate limits
   - api/v1/: about 30 routers (sales, kitchen, menu, stock, purchasing,
     books, people, payroll, analytics, IT, owner approvals, auth ...)
   - services/: the rules that must be the same everywhere
     (posting, recovery.post_safely, dual approvals, ledger sums,
      offline pass signing, Lenco, email, analytics metrics)
        |
        | SQLAlchemy 2 / psycopg 3, pooled connections
        v
 PostgreSQL 16
   - 86 tables; money in whole ngwee (bigint), never floats
   - unique indexes stop double sales, double payments, double offline ids
   - triggers keep the audit log append-only and the daily ledger totals
     (ledger_day_totals) in step with every journal line
```

## How a cash sale flows

1. The cashier adds items. The screen sends `POST /sales/orders` with an `Idempotency-Key`. The server prices every line itself from the menu and recipes; the screen's prices are never trusted.
2. `POST /sales/orders/{id}/payments`, again with a key. The order row is locked (`FOR UPDATE`), the amount is checked against what is still owed, the payment is written, the order marked paid, stock moved by recipe, the journal posted through `recovery.post_safely` (a savepoint: a posting failure keeps the sale and records a task that blocks month end), and the kitchen told.
3. A repeated request with the same key gets the first answer back and changes nothing. Two tills paying the same order at once: the second waits on the lock, then sees it paid.

## Where the rules live

| Rule | Where |
|---|---|
| Who may do what | `core/permissions.py`: permission per role, checked on every route; hiding a button is never the control |
| Two people for risky actions | `services/dual.py`; refunds and discounts need a second person; IT cannot approve refunds |
| Books always balance | `services/posting.py`; integrity check `unbalanced_journals`; ledger totals kept by database trigger and checked against the journal |
| Today | Africa/Lusaka date everywhere a person would say "today" |
| Missing is not zero | analytics returns None and the screen says "Not available" |
| History is not deleted | additive schema changes only; retired tables kept; corrections by reversal |

## Reading at scale

The heavy screens (dashboards, analytics, books) used to load every sale into Python and add it up. At a million orders that took 14 seconds to several minutes, and one screen failed. Since 1.35.0 they ask the database for totals (`SUM`, `COUNT`, `GROUP BY` by Lusaka day), the books read a small table of daily totals per account that a trigger keeps up to date, and new indexes cover the date filters. Measurements are in DATABASE-PERFORMANCE-REPORT.md.

## Running more than one worker

Since 1.34.0 the rate limits and sign-in lockouts are counted in the database, so they hold across workers and restarts. Three things are still per process, and all are safe with several workers:

- the kitchen board's WebSocket list: a board connected to another worker hears about a new order from its poll within 10 seconds instead of at once;
- the analytics cache (60 seconds): after an owner changes a target, another worker may show the old figure for up to a minute;
- the security event de-duplication: a burst may be recorded once per worker instead of once.

Measured effect of a second worker: PERFORMANCE-TEST-REPORT.md.

## Environments

| Environment | Where | Data | Email | Payments |
|---|---|---|---|---|
| development | a developer's computer | made up | written to files | off |
| test | loopback only, database named `greenbuffet_test_*` | made up, wiped freely | files | fake Lenco |
| staging (hosted test system) | Vercel + Render free | test accounts, `SYSTEM_LIVE=true` | Brevo, all to one test inbox | off |
| production | to be decided (INFRASTRUCTURE-COST-PLAN.md) | real | Brevo or SMTP, real recipients | Lenco after sandbox sign-off |
| restaurant PC | the counter computer, Windows service | real (today's set-up) | Gmail SMTP | off |

The server refuses to start in staging or production with a test database, weak secrets, test sign-in, a test inbox, or open CORS.
