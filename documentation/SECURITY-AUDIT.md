# Security audit

Version 1.35.0, 3 December 2026. Reviewed in the isolated development stack: source, automated tests, direct API calls with each role, dependency audits, and a load test. No production system, real data, live payment or real customer was touched. This is a developer's review, not an independent penetration test; one is recommended before handling card data at scale or opening branches.

## In plain words

The sign-in, permissions and money rules hold up under direct testing. The load and scale tests found five new problems, all fixed: a burst of people signing in at once could freeze the whole server until it was restarted; the password checks could use more memory than a small hosted server has; every uploaded file of one kind was saved under the same name, so each upload replaced the last; two simultaneous sales of the same dish could lose a deduction from the stock level shown; and a manager could rename themselves to get round a two-person check. The main open items are outside the code: real email delivery, the hosting accounts' own protection, and a lawyer's view on data protection duties.

## Findings

| Id | Finding | Severity | Status |
|---|---|---|---|
| SEC-01 | **Server freeze under a burst.** Middleware and the error handler (async) made database calls on the event loop. When the connection pool filled (50 simulated people signing in within 3 s), the middleware waited on the loop, so requests holding connections could not finish; the server stopped answering, health check included, and did not recover. A denial of service anyone could trigger with sign-in attempts. Files: `app/main.py`, `app/api/v1/lenco.py`, `kitchen.py`, `banking.py`, `it.py`, `settings_api.py`, `team.py` | High | Fixed in 1.35.0: database work moved to worker threads; upload routes made plain functions; a test lists every async function and fails on a new unchecked one (`test_event_loop.py`). Load test re-run: PERFORMANCE-TEST-REPORT.md |
| SEC-02 | **Password check memory.** argon2 uses 64 MB per check by design; 50 at once is about 3 GB, more than the 512 MB hosted plan. File: `app/core/security.py` | Medium | Fixed: checks run at most two at a time per process (`PASSWORD_CHECKS_AT_ONCE`) |
| SEC-03 | Spoofable client address: the hosted server took the first `X-Forwarded-For` entry | High | Fixed in 1.34.1 (`CLIENT_IP_HEADER`) |
| SEC-04 | Cashiers can open the Payments list (all payments, not only their own shift) because it shares the till permission | Low | Open, by design so far. Recommend limiting cashiers to their own shift's payments. Owners to decide |
| SEC-05 | On the two-address set-up (Vercel + Render) the sign-in is a bearer token in browser storage, readable by any script that runs on the page | Medium | Mitigated: strict Content Security Policy (own scripts only). Removed entirely by Option B (one address, HttpOnly cookie) |
| SEC-06 | Kitchen board WebSocket carries the token in its address on the two-address set-up; Render's request log may record it | Low | Open on Option A; the API's own log blanks it; Option B uses the cookie |
| SEC-07 | Integrity check had no limit on history and could run for minutes at scale | Low (availability) | Fixed in 1.35.0: recent windows, about 7 s on a million orders; and every query has a 30 s statement limit |
| SEC-08 | Lenco payments | n/a | Off. Rules built and tested against a fake Lenco only |
| SEC-09 | Two-person checks (journal approval, cash moves, payroll runs) compare the **name** on the record with the person deciding. Someone with staff management could rename themselves and then approve their own entry; two people with the same name block each other | Medium | Partly fixed: nobody can change their own name (`admin.py`, test in `test_security.py`). Recommended: store and compare account ids (a schema change touching about 50 places; planned, not done) |
| SEC-10 | **Uploads overwrote each other.** Files were named after the record's id before the database had given it one, so every upload of a kind was saved as `None.<ext>`: all menu photos, receipts and problem pictures showed the last one uploaded, and a person could see a picture someone else uploaded. Files: `settings_api.py`, `it.py` | High (data loss, privacy) | Fixed: the id is set first. Tests: two pictures and two documents stay distinct. New integrity check `uploads_sharing_one_file` lists affected records; the originals cannot be recovered from the server |
| SEC-11 | Stock level lost update under concurrent sales (read, change in Python, write back without a lock) | Medium (wrong stock on screen; movements stayed right) | Fixed: row lock in a fixed order; `test_stock_concurrency.py` |
| SEC-12 | `CLIENT_IP_HEADER=x-real-ip` is trusted on every request, but a caller going straight to the API's own address (onrender.com, later api.thegreenbuffet.com) can type that header and so change which address the per-address sign-in limit counts | Low–Medium (per-account lock-out still applies) | Production: closed by design in 1.35.5 (Cloudflare in front, `CLIENT_IP_HEADER=cf-connecting-ip`, which Cloudflare overwrites; location headers follow the trusted proxy; `test_proxy_headers.py`). Staging: accepted for test data |

## What was checked

### Authentication

- Passwords: argon2, 10 characters minimum, common-password list; the same response and time for unknown emails. Tests: `test_security.py`, `test_signin_protection.py`.
- Lockout after 5 failures in 15 minutes per account; 25 per address; counted in the database so it holds across workers. Test sends 405 requests at once and checks the limit (`test_it.py`).
- Two-step sign-in: email codes (HMAC, single use, 5 minutes, locked check), authenticator app, recovery codes; required for owners and IT, more roles by owner policy.
- Reset links: token after `#`, single use, 5 minutes, three an hour, end all sessions. Browser test: `tests/browser/password_reset.py` (15 checks).
- Sessions: per device, sign out one or all, password change ends all; HttpOnly SameSite=Strict cookie on one address. Tests: `test_session_cookie.py`.
- Tokens: PyJWT, HS256 fixed on decode, expiry required.

### Authorization

- `test_role_matrix.py`: for cashier, kitchen, IT, analyst, accountant and manager, every route they must not use answers 403; without sign-in every protected route answers 401. 7 tests pass.
- Two-person rules: refunds, discounts above limits, manual journals, clocking corrections, bank reconciliation, dual-owner actions; IT cannot approve refunds. Tests: `test_dual.py`, `test_hours.py`, `test_banking.py`, `test_critical.py`.

### Input and output

- Pydantic validation on every body; uploads checked by content (images re-encoded), size limits; CSV import size-limited.
- Errors answer with a reference, never a stack trace.
- Headers: CSP (own scripts only), `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy: no-referrer`, HSTS on Vercel, `noindex`.

### Configuration

- The server refuses to start in staging or production with weak secrets, open CORS, `http://` origins, test sign-in, a test inbox or a test database (`test_critical.py`, `test_configuration_security.py`).
- No secret in the browser bundle: the built `frontend/dist` searched for every secret name and for Brevo's key prefix; none found.

### Dependencies (3 Dec 2026)

- `pip-audit -r requirements.txt`: no known vulnerabilities.
- `npm audit --omit=dev`: 0 vulnerabilities. Build-only tools have moderate advisories that are not shipped.

### Money

- Server prices every line; idempotency keys; row locks for payments and refunds; unique indexes for offline sale ids and payment references; double-entry posting with savepoint recovery; ledger totals checked against the journal by the integrity check.

## Not covered

- An external penetration test, and testing on the real hosted production set-up.
- Physical security of tills and the counter computer.
- The providers' own account security (Render, Vercel, GitHub, Brevo, registrar): owners must turn on two-step sign-in there.
- Legal compliance (Data Protection Act 2021, ZRA Smart Invoice): to be confirmed with a lawyer and the accountant.
