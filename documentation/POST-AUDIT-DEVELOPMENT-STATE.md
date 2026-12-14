# Post-audit development state

**Update, 2 December 2026 (1.33.0): offline till that never stalls, Back, the profile area**
- Till: `load()` races the server against ten seconds (`serverNotAnswering()` in api.ts), and opens offline at once when the browser already knows it is offline. Requests give up after 45 s (reads) or 60 s (writes) so nothing hangs forever, long enough for a sleeping hosted server to wake.
- Offline sale: discount, promotion and stamp-card phone are cleared with a notice instead of blocking. Changing payment method clears the error, the approval code and the tick.
- Back button in the top bar (`router.back()` or home). Phone top bar: search folds into a button; at 380 px the connection chip shows its dot only.
- Profile: grouped navigation, Preferences (`services/preferences.ts`: theme, text size, start page used after sign-in, notice chime), notices filter and paging, activity timeline with filters and search, problem reports with progress and pictures (`POST/GET /tickets/{id}/screenshots`: reporter only adds, reporter and IT see, re-encoded, 6 MB, 3 per report).
- Sign-out guard (`services/signout.ts`, `SignOutDialog.vue`); lock screen falls back to the offline PIN when the server is out of reach.
- Tests: 293, probe 26, browser 18, 8, 25 and 24 (`everyday_ux.py`), 39 screens at 7 sizes.

**Update, 2 December 2026 (1.32.0): stock, menu, Lenco at the till, card machines**
- **Shopping list** kept on the server (`shopping_items`), with suggestions, free-typed items, plus and minus, bought and remove. **Units**: counted units (bottle, can, packet, tray and others) and supplier packs on ingredients; a unit cannot change between weight, volume and count once stock exists.
- **Lenco** at the till: number in, network picked, request sent, till polls; new `abandoned` state (stop waiting after 90 seconds), other payments and cancelling are refused while a request waits. Only the keys remain: see the last section of LENCO-INTEGRATION-PLAN.md.
- **Card machines** (`card_terminals`, `payments.terminal_id`): machine chosen per payment, approval code checked, the same code on the same machine refused for 30 days, daily totals per machine.
- **Payments**: the order row is locked while a payment is taken, and the till keeps one key per payment, so a retried payment is never taken twice.
- **Alembic**: a second, add-only revision `3d7a1c5e9b20`; `stamp_existing_schema` now stamps the newest revision.
- Tests: full suite 290, security probe 26 of 26, browser 18, 8 and 25 checks, 39 screens at 7 sizes.

**Update, 2 December 2026 (1.31.0): offline operations finished, staging live**
- **Staging is running** on the free plans: the API and its database on Render (blueprint `render-staging.yaml`, branch `analytics`), the screens on Vercel (`greenbuffet-staging`). Test data only, email and Lenco off. This is not production.
- **Added:** fingerprint or face unlock offline, encrypted waiting sales, background sending, opening a till offline (owner switch, off by default), direct receipt printing, a stock guide, outages in Business analytics, the IT view of each till with re-authorisation. See section 17 of OFFLINE-OPERATIONS-GUIDE.md.
- **Merged from the restaurant PC's branch:** the Alembic baseline, regenerated from the current models so it matches them, with a function to stamp an existing database at it (run by hand, never automatically); retired tables are never dropped automatically; staging and production refuse a test database and an http APP_URL, and refuse to start with test sign-in passwords switched on.
- **Staging is open for testing (requested 2 Dec):** it now runs as ENVIRONMENT=demo, so the sign-in cards show and fill the shared test password `greenbuffet2026` for the invented accounts, including invented owners. Anyone with the address can sign in to the test data. The real owner account keeps its own password and is never shown with one. Changing passwords, settings and accounts is switched off there, as on the old demo.
- **Watch:** `scripts/run-pos.ps1` runs the server as production, so the `.env` it reads now needs `APP_URL` set to the https address people open. `serve.ps1` and `run.ps1` (development) are unaffected.
- **Still waiting on hardware or decisions:** the local restaurant server, Lenco (sandbox keys), real phones and a real receipt printer, a paid production plan with a domain, off-site backups with a tested restore, uptime monitoring.

**Update, 1 December 2026 (1.30.0): secure offline operations**
- **What was added:** registered devices, signed offline passes with a PIN, signed offline sales, kitchen tickets, controlled updates, owner and IT pages. See OFFLINE-OPERATIONS-GUIDE.md.
- **Fixed:** reopening the app offline no longer lets the last person carry on unchecked.
- **Not done:** pushing to GitHub is still blocked by GitHub access, so nothing is deployed yet.

**Update, 1 December 2026 (1.28.3):**
- **Password recovery:** checked end to end in a browser and covered by 8 new tests.
- **Cloud set-up prepared for Vercel and Render:** see CLOUD-DEPLOYMENT-GUIDE.md. No account, plan or deploy was created.
- **Tests:** 240 passed; security probe 26 of 26. Still not pushed.

**Update, 1 December 2026:**
- **What was added:** Business analytics (version 1.28.2), on the local branch `analytics` on top of `stage-28b`. See BUSINESS-ANALYTICS-GUIDE.md.
- **Bug fixed:** books are now dated by the Kitwe day. A sale between midnight and 02:00 had been booked on the previous day.
- **Tests:** 225 passed; security probe 26 of 26.
- **Not yet done:** nothing has been pushed or deployed.
- **Owner decisions still open:** everything listed below, plus who holds the new Business analyst role and which analytics targets to set.

**Checkpoint:** Stage 28B, 30 November 2026, local branch `stage-28b` made from `origin/system`. **Not pushed to GitHub and not deployed**: both wait for the owner's approval. No production database, live payment, paid service or deployment target was touched.

The earlier checkpoint (Stage 27, commit `e0b65c1`, 115 tests) is superseded. What changed since is in [STAGE-28B-REPORT.md](STAGE-28B-REPORT.md).

## Verified checkpoint

Run on the isolated stack only (PostgreSQL 16 on loopback port 55432, database `greenbuffet_test_stage28b`, role `gb_app_test`, API on `127.0.0.1:18000`, `ENVIRONMENT=test`, email to files, no payment keys). Full figures and limits in [TEST_REPORT.md](TEST_REPORT.md).

- Regression baseline reproduced before any change: 133 passed, customer security probe 26 of 26.
- After the critical fixes, Stage 28B and the Lenco foundation: **207 passed**, probe 26 of 26. Version 1.28.1.
- Frontend: `vue-tsc` type check and production build pass. The three new screens and the changed Settings and Payroll screens were opened in a browser at desktop and phone widths, light and dark, with no console errors and no sideways scrolling. A bank line was matched through the screen end to end.

## Production blockers: what changed

| # | Blocker (from the audit) | Now |
|---|---|---|
| 1 | Update path deleted retired data | **Fixed.** `drop_retired` removed; `keep_retired` deletes nothing. Tested. |
| 2 | Weak JWT secret accepted | **Fixed.** Staging and production refuse to start. Tested. |
| 3 | Test sign-in could reach production | **Fixed.** Allowed only in development, test and demo, whatever the database says. Tested. |
| 4 | No versioned migration history | **Open.** Still the additive `schema_update`. Plan in DATABASE-MIGRATION-REVIEW. |
| 5 | Backup confidence | **Open.** No verified off-site backup or isolated restore of real data yet. |
| 6 | Payment settlement | **Partly.** Bank reconciliation built. Lenco foundation built but off; no sandbox keys. |
| 7 | Browser coverage | **Partly.** Screenshot sweeps and one interactive flow; no automated browser suite. |
| 8 | 114-section specification | **Mapped** in MASTER-SPEC-STATUS.md; cloud rows updated 1 December. |
| new | Accounting errors swallowed | **Fixed.** Kept as accounting tasks; month end blocked until cleared. Tested. |
| new | Concurrent or repeated refunds | **Fixed.** Row lock and idempotency key. Tested, including simultaneous refunds. |

## Decisions the owners need to make

1. Overtime rate, Sunday rate and hours in a working month (Settings, Payroll and overtime). Nothing is paid until set.
2. Limits: refunds and journal entries needing both owners (both 0, off, today), payroll needing both owners (off today).
3. Lenco: open a sandbox account; decide who bears the fee.
4. Stage 29 hosting choices below, before anything is bought.
5. Whether and when to push `stage-28b` to GitHub.

## Stage 29 infrastructure: prepared, not done

Nothing below has been bought, created or deployed.

- **Target shape:** one API service and one managed PostgreSQL database (Render was used for earlier trials), the built frontend served by the API as today, HTTPS on the restaurant's own domain. The restaurant PC keeps working on its own if the internet drops (Stage 27 offline cash).
- **Secrets:** `JWT_SECRET`, `DATABASE_URL`, SMTP and later Lenco keys set in the host's secret store by the owner. They are never in GitHub, the frontend bundle, logs or these documents. The start-up checks refuse unsafe values.
- **Database:** before any hosted database holds real sales, baseline the schema with Alembic on a copy, restore a backup into an isolated database and check the totals (sales, payments, refunds, stock, ledger).
- **Backups:** the host's daily backups plus an independent encrypted copy off the host, with a restore test written up.
- **Webhook:** Lenco needs a public HTTPS address for `/api/v1/lenco/webhook`.
- **Monitoring:** the IT status page plus an outside uptime check and an alert to the owners.
- **Staging first:** a staging service with synthetic data, `ENVIRONMENT=staging`, where the start-up checks apply in full, before production.

## 1.49.0 checkpoint

Management accounts (owner, manager, accountant, analyst, IT) gained quick sign-in without email codes, trusted devices up to 30 days (owner-set), a screen lock instead of sign-out, and a server-enforced "Confirm it's you" before sensitive changes. Cashier and kitchen behaviour is unchanged. Verified by automated tests and headless browser checks only; physical-device testing is still outstanding. Details: AUTH-CONVENIENCE-1.49.md.

## Next work, in dependency order

1. Owner review of this branch; push to GitHub when approved.
2. Install on the restaurant PC (`scripts/update.ps1`) after a backup.
3. Owner decisions above.
4. Alembic baseline and verified restore on a copy.
5. Stage 29 staging deployment (approval and any purchase first).
6. Lenco sandbox: till button, review list, real-signature check.
7. The 114-section specification, when received, mapped requirement by requirement.
