# Release 1.48.0 — customer receipts and server responsiveness

Two briefs of 14 December 2026: "Digital receipt system improvement" and
"Comprehensive performance and server response optimization". This file
records what was measured, what was changed, and what is still limited by
the free hosting plan. Nothing below is an estimate unless it says so.

## 1. Performance: what was measured (before)

Source: production logs from Render (service `greenbuffet-staging-api-mzae`,
free plan, 0.1 CPU) and timings on the development machine.

| Measurement | Value | Source |
|---|---|---|
| Process start to web server listening (loading the code) | 36.2 s | deploy of 14 Dec 08:45 UTC |
| Database update check | 1.7 s | same |
| Owner recovery + test sign-in + **shared test password check** | **17.5 s** | same |
| Remaining start-up steps | 0.4 s | same |
| Start-up total ("Ready: start-up work took") | 50.1 s (13 Dec), ~56 s from process start (14 Dec) | log line |
| Cold starts (separate server instances) on 14 Dec | 11:20, 12:12, 13:58, 16:06, 16:26 UTC (5) | instance ids in logs |
| Requests in the first second after a wake-up | ~20, incl. 6 heartbeats, 5 requests for one profile photo, 3 dashboard calls | logs 11:20:42–44 |
| Presence heartbeat during a page load | 4.2–5.5 s (normally a few ms of work) | slow request log |
| Sign-in (password check) | 1.5–4.0 s | slow request log |
| App code load, CPU time (dev machine, median of 7) | 1,970 ms | `resource.getrusage` |
| Main JavaScript bundle | 65 KB gzip, 73 lazily loaded pages | Vite build |

### Root causes

1. **Render free plan sleeps after 15 idle minutes** (official documentation)
   and gives the server a tenth of a CPU. Every wake-up loads the program
   again on that small CPU. This is the hosting limit; software can shorten it
   but not remove it.
2. **The start-up check for the shared test password** verified every active
   account's password hash at every start (deliberately slow hashes, ~1 s
   each on 0.1 CPU): 17.5 s of every wake-up.
3. **Two password hashes computed while the code loads** (stand-in hashes
   for "no such account"): ~120 ms each locally, seconds on 0.1 CPU.
4. **Spreadsheet and PDF libraries loaded at start** though only exports use them.
5. **A burst of duplicate requests after waking**: avatars each downloaded
   the same photo (and retried a missing one on every page); heartbeats
   could overlap. On 0.1 CPU they queue behind each other, so ordinary calls
   took 2–5 s. The heartbeat was slow only because it arrived in that burst.
6. Not causes (checked): the frontend bundle (already split per page), the
   database pool (10 + 20 connections, one process), the database itself
   (health check round trip ~13 ms in tests; queries were not the slow part
   in the logs).

### Changes (after)

| Change | Measured effect |
|---|---|
| Shared-password check remembers a fingerprint of each checked hash; re-checks only when a password changes | 17.5 s → ~0 s on every start after the first (the first start after deploy checks everyone once) |
| Stand-in hashes made on first use; export libraries loaded on first export | App load CPU 1,970 ms → 1,443 ms median (−27%); on Render's 0.1 CPU this is roughly 10 s per wake-up — to be confirmed from the next production start |
| Each start-up step timed; shown in IT → Performance and in the "Ready" log line | — |
| `/health/live` (no database) and `/health/ready` (start-up done + database round trip) | live answers while starting |
| Avatars share one download per photo; a missing photo is remembered | 5 requests → 1 |
| One heartbeat at a time; first one 4 s after the screen loads | no overlapping heartbeats |
| Persistent job queue in PostgreSQL (see §3) | receipt emails no longer block the cashier |

Optional, needs the owner (free): set the Render build command to
`pip install -r requirements.txt && python -m compileall -q app` so the code
is compiled once at build instead of at every wake-up (~0.3 s of 2.5 s
locally). It cannot be changed from here.

### Remaining limitation and the paid option

While the backend is on Render's free plan it will still sleep after 15 idle
minutes, and the first person after a quiet spell waits for it to wake (Render
says up to a minute; most of that is Render starting the machine and Python
loading on 0.1 CPU). Nothing was added to keep it awake artificially.

Render **Starter** web service: **US$7/month** (0.5 CPU, 512 MB, never
sleeps) — about **K150/month** at K21.45 per dollar (10 Dec 2026). It keeps
the existing paid database unchanged, needs no other service, and would make
password checks and start-up about five times faster. Not purchased; owner
decision.

## 2. Customer receipts

What already existed and was kept: the receipt snapshot (`digital_receipts`),
hashed links (`receipt_shares`), revocation, the 80 mm PDF, the email
attachment, consent, owner switches.

| Brief item | Done |
|---|---|
| WhatsApp removed | Number field, "Prepare WhatsApp receipt", "Open WhatsApp & send", WhatsApp wording and the Settings switch are gone. The old endpoint answers 410. History is kept. |
| QR code automatically after payment | `POST /sales/orders/{id}/receipt/qr`; drawn on the till with the bundled `qrcode` library (no outside service); Expand button; "Scan with your phone camera to view and download your receipt." |
| Public receipt page | `https://pos.thegreenbuffet.com/receipt/<token>`: white page in any theme, logo, items, totals, payment, status, QR, Download PDF / Print / Share. No staff menus, no service worker, `noindex`, `no-store`. |
| Link security | Token = HMAC of a random share id under a key derived from the server secret; only its SHA-256 is stored; 404 for unknown/revoked/expired; 60 views/min and 20 unknown tokens per 10 min per address. Data always from the saved sale. |
| Refunds | The link shows "Partially refunded" / "Refunded" and the refunded amount; the original sale is not rewritten. |
| Email in background | `POST /sales/orders/{id}/receipt/email` queues a job and answers at once; the worker sends it with the PDF (`Green-Buffet-Receipt-<number>.pdf`) and a "View receipt" button; subject "Your Green Buffet Receipt — <number>"; reply-to from Settings. Customer email has no system or provider wording. |
| Delivery statuses | Queued, Processing, Retrying, Sent (provider accepted), Delivered (only when the provider reports it), Failed, Bounced. |
| Duplicates | Same order + address while one is queued or sent: the existing request is shown. "Send again" is a deliberate resend; at most 5 per order per hour. |
| Printing | Paper size in Settings: 58 mm, 80 mm, A4. No staff name or payment reference on the customer copy. |
| Settings | Receipt & Communication Settings: QR on/off, email on/off, logo, paper size, link validity (1–365 days, default 30), thank-you message, reply-to. Owners only. |
| IT | IT → Performance: start-up timings, background jobs (retry / cancel), receipt statistics and failure reasons (no addresses). |
| Offline | The offline sale panel says "Digital receipt will be available when the connection returns." |

Not done (brief items left open):
- An email requested *while offline* is not saved with the offline sale;
  the cashier sends it from Orders once the sale has synced.
- Brevo plan limits and usage are not read from Brevo; IT shows what this
  system sent.
- Real phone cameras, thermal printers and the real Brevo account were not
  tested from here (see the release report).

## 3. Background jobs

`background_jobs` table (migration `c4d6e8f0a2b3`, additive). Worker thread in
the server process (`services/jobs.py`): claims with `FOR UPDATE SKIP LOCKED`
and a 3-minute lease; a job whose lease expired (server stopped) is taken
again; temporary failures retry after 30 s, 2 min, 8 min… up to 5 attempts;
permanent failures stop; IT can retry or cancel. Jobs never hold passwords,
codes or tokens. While the free server sleeps, nothing runs; jobs wait in the
database.

## 4. Tests

- `tests/test_digital_receipts.py` (rewritten for 1.48.0, 13 tests): links,
  privacy, revocation, expiry, refund status, own-till rule, switches,
  WhatsApp gone, address validation, queued email with PDF and link, no
  duplicate, retry on a temporary failure, stop on a permanent one,
  interrupted job taken again, two workers never run one job, IT access.
- `tests/test_performance_148.py` (4 tests): health checks, starting state,
  shared-password memory, unknown account still refused.
- Browser check (Playwright, test server): customer page on a phone with a
  dark theme (white card, no console errors, nothing internal, PDF named
  correctly, bad link message); till sale → QR shown (decoded from the
  screenshot), expanded, email queued, Next order.
