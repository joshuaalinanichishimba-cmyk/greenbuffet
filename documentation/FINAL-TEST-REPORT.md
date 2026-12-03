# Final test report

Version 1.35.0, 3 December 2026. Every result below was run in this work on isolated stacks; nothing touched a business database, a live payment provider or a real inbox. Earlier stage results are in TEST_REPORT.md.

## Environments

| Stack | Database | API | Data |
|---|---|---|---|
| Test | PostgreSQL 16, loopback port 55432, `greenbuffet_test_stage28b` | 127.0.0.1:18000, `ENVIRONMENT=test`, email to files | synthetic, made by the tests |
| Scale | separate PostgreSQL 16 cluster, port 55433, `greenbuffet_test_scale` | 127.0.0.1:18100 | synthetic, 1,002,001 orders |

The guard in `backend/tests/safety.py` refuses any database not named `greenbuffet_test_*` on a loopback address.

## Results

| Check | Result |
|---|---|
| Full backend suite (29 files) | **333 passed**, 0 failed, 3 deprecation warnings, 7 min 57 s |
| Browser: forgotten password journey | **15 checks passed** |
| Browser: emailed code, trust this device, HttpOnly cookie | **19 checks passed** |
| Browser: everyday screens | **24 checks passed** |
| Browser: payments and stock | **25 checks passed** |
| Browser: a business day offline | **18 checks passed** |
| Browser: offline extras | **8 checks passed** |
| Front-end build (`vue-tsc` and Vite) | passes; built bundle searched for secret names and Brevo's key prefix: none |
| `pip-audit -r requirements.txt` | no known vulnerabilities |
| `npm audit --omit=dev` | 0 vulnerabilities |
| Database migration to Alembic head `7c1d9e3f5a42` | applied on the test and 1M-order databases; `test_migrations.py` passes |
| Screens at 1M orders | DATABASE-PERFORMANCE-REPORT.md; same answers as 1.34.3 (`snapshot.py check`) |
| Load, endurance, database outage | PERFORMANCE-TEST-REPORT.md |
| Backup and restore of 6.6 GB | every count and total identical; restored copy: trial balance balanced, all 11 integrity checks clear (BACKUP-AND-RESTORATION-GUIDE.md) |

## New tests in 1.35.0

| File | Tests | Proves |
|---|---|---|
| `test_ledger_totals.py` | 2 | the daily ledger summary follows posts, drafts, edits, re-dating, deletes and reversals; the statements' sums equal the journal |
| `test_role_matrix.py` | 7 | cashier, kitchen, IT, analyst, accountant and manager get 403 on every route outside their role, by direct API call; no sign-in gets 401 |
| `test_event_loop.py` | 3 | no unchecked async function; middleware and error handler keep the database off the event loop; password checks rationed |
| `test_home_cashier.py` | 3 | my totals, unpaid and recent; ready orders wait at the pass and leave when served; another cashier with the same name is not "mine" |
| `test_stock_concurrency.py` | 1 | 20 simultaneous sales of one dish from 4 tills keep the stock level equal to the movements (failed before the fix: 800 units of drift) |
| `test_problem_pictures.py` | +2 | two pictures, and two uploaded documents, keep their own files (failed before the fix: all saved as `None`) |
| `test_security.py` | +1 | nobody renames themselves |
| `test_it.py` | changed | 405 simultaneous sign-in attempts hit the per-address limit |
| `test_email.py` | changed | reset link lasts 270 to 300 s |
| `test_migrations.py` | changed | head `7c1d9e3f5a42` |

Faults the new tests caught are in the issues register of PRODUCTION-READINESS-REPORT.md.

## Not proven

- Anything on Render or Vercel production hosting (none exists); the network from Kitwe.
- Real email delivery to an inbox (staging sends were accepted by Brevo; receipt not confirmed).
- Lenco's sandbox (no keys).
- Real tills, receipt printers, tablets and the restaurant's network (UAT).
- Safari and Firefox on real devices.
- Real business data (none was used).
- Load beyond 200 simulated people, or runs longer than 15 minutes.
