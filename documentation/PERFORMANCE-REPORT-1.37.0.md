# Speed and connection — version 1.37.0

## In short

The app felt slow mostly because it waited for the server before showing anything, and the free
hosted server sleeps after 15 quiet minutes and takes up to a minute to wake. Version 1.37.0 stops
waiting where waiting is not needed, says plainly when the server is starting, takes email off the
sign-in path, compresses answers and stops needless requests. It does not keep the server awake
artificially and adds no paid service: the wake-up minute after a quiet spell remains, and only a paid
Render plan removes it (see "What is left").

## What was slow, and why

| # | What a person saw | Cause (file, function) |
|---|---|---|
| 1 | Reopening the app: blank or spinner until the server answered, up to a minute after it slept | `stores/session.ts` `restore()` awaited `GET /auth/me` before anything rendered; the router's `beforeEach` awaited `restore()` |
| 2 | On a weak signal, a white screen for as long as the network took | `public/sw.js` page loads were network-first with no time limit |
| 3 | Extra requests on every page change; refusals every 30 s for the analyst | `components/AppShell.vue` `loadWait()` ran on every mount (the header is inside each page) and for roles without permission for `/dashboard/service` |
| 4 | Sign-in 2.3–3.7 s when a notice email was sent | `services/email.py` notices sent through Brevo inside the request |
| 5 | Several reachability checks piled up on a slow line | `services/offline.ts` fixed 15 s `setInterval`, with no check in flight guard |
| 6 | Large lists sent uncompressed | no compression middleware in `app/main.py` |
| 7 | Wake-up after 15 quiet minutes; about 1.5 s per password check | Render free plan: sleeps, 0.1 CPU (hosting limit, not code) |

## What changed

- **Fast reopen** (`stores/session.ts` `restore()`, new `confirm()`; `App.vue` `onSessionChecked`). With a
  kept, unexpired sign-in and the device online, the screens open from the name and permissions kept
  on the device; the server confirms in the background. A refusal (401/403) signs out and goes to
  sign-in; no answer at all goes to the offline sign-in, exactly as before. Changed permissions or a
  required password change send the person to the right page. Offline at open: unchanged, pass and
  PIN needed. Only name and permissions are kept: no password, token value, code or business data.
- **Server starting** (`services/api.ts` `serverWaking`). Any request still waiting after 4 s sets it:
  the chip reads "Server starting" and the sign-in page explains the wait. It is a message tied to a
  real pending request, not an animation hiding the delay.
- **One request, not two** (`services/api.ts` `request()`). Identical GETs in flight at the same time,
  for the same sign-in, share one request. Nothing is cached after the answer; writes are never shared.
- **Header** (`AppShell.vue` `loadWait()`). Shared for 25–30 s across pages, asked only by roles with
  `pos.use`, `orders.view`, `reports.view`, `books.view` or `kitchen.view`, paused while hidden.
- **Notices in the background** (`services/email.py` `_notify`, `_run_outbox`). Queued on the request's
  database session; handed to one background sender only after the commit; dropped if the request
  rolls back. Each is still logged in the email log with its delivery evidence. Sign-in codes and reset
  links are still sent inline, because the person is waiting for them and must be told if sending fails.
  In file mode (tests) notices are sent inline.
- **Compression** (`app/main.py` `GZipMiddleware`, over 1 KB, level 5).
- **Reachability checks** (`services/offline.ts`). 5, 10, 20, 40 s, then every 60 s; one at a time;
  immediately on the phone's `online` event or when the app is opened again; none while hidden.
- **Page loads** (`public/sw.js`). Network first, but at most 2.5 s when a kept copy exists; the fresh
  page, if it arrives, is kept for next time. Offline sales live in IndexedDB and are untouched by this.
- **IT → Performance** (`services/perf.py`, `GET /it/performance`, `ITView.vue`). From the server's own
  memory (3,000 recent requests; no database writes, no extra traffic): p50/p95/p99, slowest endpoints
  by pattern (ids replaced by `{id}`), server errors and refusals, last start-up to first answer,
  a timed `SELECT 1`, connections, email hand-over time over 24 h, peak memory. Reset at each restart.

## Before and after

Before (Render logs, staging, before this version):

| Measure | Before |
|---|---|
| Sign-in | 1.3–1.7 s; 2.3–3.7 s with a notice email |
| Health check | 1.3–1.9 s |
| Heartbeat, dashboard, team summary under load | 1.1–1.6 s |
| Analytics overview | about 3 s |
| Reopening the app | waited for `/auth/me`: seconds, up to about a minute after sleep |
| Analyst header | refused (403) every 30 s and on every page |
| Wake-up after 15 quiet minutes | up to about a minute (Render free plan) |

Measured on the test machine for this version (browser test `fast_reopen.py`, server answer held back
on purpose): the app opened from the kept sign-in in **0.3 s** while `/auth/me` was still waiting; the
chip said "Server starting"; moving through four pages asked for the wait time **once**; the analyst was
asked **zero** times. Background notice: the request returned in under 0.2 s with a 0.3 s provider.

After on staging: to be filled in from IT → Performance and the Render logs once 1.37.0 is deployed.
These figures are not estimated here.

## Tests

- New `tests/test_performance.py` (7): notices wait for the commit and do not hold up the request; a
  rolled-back request sends nothing; path patterns hide ids; percentiles; the Performance page's
  figures and that it is IT-only; compression.
- New browser test `tests/browser/fast_reopen.py` (9 checks), described above.
- Backend suite: 371 passed, 1 failed. The failure was the "3 IT test emails in 10 minutes" limit,
  already used up by an earlier run of the same file within 10 minutes; it passes on its own.
- Browser tests: everyday_ux 26, offline_day 18, offline_extras 8, password_reset 26, sign_in_code 19,
  payments_and_stock 25, fast_reopen 9 — all passed.
- `vue-tsc` and `vite build` clean.

## What is left (hosting, not code)

On the free plan the first request after 15 quiet minutes still waits for the server to wake, and each
password check takes about 1.5 s on a tenth of a CPU. The app now opens and says what is happening
during that wait, but the wait itself only goes with an always-on plan (Render Starter). That is a
spending decision for the owners; nothing has been bought.

## Rolling back

No database change in this version. To go back: `git revert` the 1.37.0 commit on `analytics`, push,
deploy the API on Render and run `npx vercel deploy --prod`. Installed apps pick up the previous
service worker on their next update; offline sales in IndexedDB are not touched by either direction.
