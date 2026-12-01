# Stage 28B report

**Date:** 30 November 2026. **Branch:** `stage-28b` (local, from `origin/system`). **Not pushed, not deployed.**

This stage did three things, in this order: put right the critical problems the audit found, built the Stage 28B features (dual-owner approval, clocking corrections and overtime, bank reconciliation), and laid the Lenco mobile money foundation with Lenco switched off. Each item below is explained simply first, then technically.

Test evidence is in [TEST_REPORT.md](TEST_REPORT.md). Only tests that were actually run are reported there.

---

## Part 1: critical fixes

### A. Old data is no longer deleted on update

**Simply:** every update used to run a clean-up that deleted the old delivery, catering and message records and some order and customer fields. It no longer deletes anything. Retired tables and columns stay where they are, as history.

**Technically:** `drop_retired()` is gone from `backend/app/core/schema_update.py`. `keep_retired(engine)` replaces it and only relaxes `NOT NULL` on retired columns so new rows can be written without them; it reports what it kept. `RETIRED_TABLES = ("messages", "catering_bookings", "delivery_zones")`. `seed.py` calls `keep_retired`. No `DROP` statement remains in the update path.

### B. The server refuses to start with unsafe settings

**Simply:** in staging or production the server will not start with a missing, default or weak signing secret, the development database, emails written to files, or test sign-in. An unknown environment name (a typo such as "prodution") is refused rather than treated as relaxed.

**Technically:** `backend/app/core/config.py`, `Settings._safe_for_environment` (a pydantic `model_validator`). `ENVIRONMENTS`, `RELAXED = ("development", "test")`, `TEST_SIGN_IN_ALLOWED = ("development", "test", "demo")`, `WEAK_SECRETS`. A secret needs at least 32 characters and 12 distinct characters. `settings.test_sign_in_allowed` is used by `accounts.two_step_required`, `auth.py`, `test_sign_in.py`, `owner.py` and `it.py`, so the database switch for test sign-in has no effect outside those environments. `reset_owner_password.py` now generates a random password instead of a fixed one.

### C. Accounting failures are kept and put right, never swallowed

**Simply:** when a sale, refund or stock movement could not be written to the books, the error used to be ignored. Now the sale still goes through, but the failed posting is kept on a list under Spending, Month end, "Accounting to put right", the accountant and owners are told, and the month cannot be closed until the list is empty. Retrying cannot post twice.

**Technically:** `AccountingTask` (`backend/app/models/ops.py`) and `backend/app/services/recovery.py`: `post_safely(db, kind, object_id, reference, attempt, ...)` runs the posting in a SAVEPOINT; on `Unbalanced` or any database error it rolls back the savepoint and keeps one open task per `(kind, object_id)` (unique index `accounting_tasks_open_once`). `retry` re-runs through the same `already_posted` checks. The twelve `except Unbalanced: pass` sites in `sales.py` and `stock.py` now call `post_safely`. Endpoints: `GET /books/accounting-tasks`, `POST .../{id}/retry`, `.../retry-all`, `.../{id}/resolve` (a note of at least 10 characters). Month-end blockers include open tasks.

### D. Refunds cannot exceed what was paid, or happen twice

**Simply:** two people refunding the same order at the same moment can no longer refund more than the customer paid, and pressing Refund twice gives one refund. Only money that was actually confirmed can be refunded.

**Technically:** `sales.py` `refund`: approval is checked first, then the order row is locked (`SELECT ... FOR UPDATE`) and re-read before the refundable amount is worked out. The `Idempotency-Key` header is honoured (`_seen_before`/`_remember`, scope `refund`). Refunds above `refunds.dual_over_ngwee` go through dual-owner approval (`large_refund`).

### E. Tests can only touch the isolated test database

**Simply:** the automated tests refuse to run unless they are pointed at a throwaway database on this computer. They cannot reach the restaurant's data, send real email or make real payments.

**Technically:** Codex's guard (`backend/tests/safety.py`, `conftest.py`, `pytest.ini` limiting discovery to `tests/test_*.py`) is kept. Hard-coded `localhost:8000` and the shared password were removed from tests; `tests/testenv.py` reads both from the environment. `tests/prepare_test_db.py` builds the synthetic database. `load_test.py` refuses to run without explicit test settings.

### F. Nothing was lost

The GitHub `system` branch was compared with the local work before anything changed. Codex had committed only test guards, a probe change and documents; those were kept, and `ROADMAP.md` and `TEST_REPORT.md` were merged by hand so both versions' content survives. No history was rewritten or reset.

---

## Part 2: Stage 28B features

### Dual-owner approval

**Simply:** some actions are serious enough that one person should not be able to do them alone: reopening a closed month, changing a role's critical permissions, resetting an owner's two-step sign-in, changing money or pay settings, a large refund, a large hand-written journal entry and (when switched on) approving payroll. These now create a request. The other owner approves or rejects it under **Owner approvals**. Nobody approves their own request, nobody approves twice, a request expires after 72 hours, and it runs exactly as it was asked or not at all.

**Technically:** `backend/app/models/approvals.py` (`OwnerRequest`, `OwnerApproval`, unique on `(request_id, owner_id)`), `backend/app/services/dual.py` (`register`, `ask`, `approve`, `reject`, `cancel`, `_expire_old`, `pending`). The request row is locked during approval; the action runs in a savepoint and the request ends `done` or `failed` with the reason. One waiting request per action and target. A request from a non-owner needs two owner approvals; from an owner, one (the other owner). The endpoint that asked returns **202** with the request summary; the frontend turns 202 into `PendingApproval` and shows "waiting for the other owner". Routes: `GET /owner/requests`, `POST /owner/requests/{id}/approve|reject|cancel`. Screen: `frontend/src/views/OwnerApprovalsView.vue` at `/owner-approvals`.

Registered actions and where: `reopen_month` (`expenses.py`), `change_role` (`admin.py`, critical permissions only), `reset_owner_two_step` (`team.py`), `change_settings` (`settings_api.py`, `CONTROL_KEYS`), `large_refund` (`sales.py`), `approve_journal` (`books.py`), `approve_payroll` (`people.py`, when `payroll.dual_approval` is on).

### Clocking corrections

**Simply:** someone who forgot to clock in or out, or clocked the wrong time, asks for a correction with a reason on **Hours** (linked from My clocking). A manager who is not them, and who did not ask, approves or turns it down. The time first recorded is always kept beside the corrected one. A correction for a month whose payroll is already final corrects the record but does not reopen that payroll; it is marked so the difference is settled next month.

**Technically:** `AttendanceCorrection` in `backend/app/models/hours.py`; `Attendance` gained `corrected`, `original_clock_in`, `original_clock_out`. `backend/app/api/v1/hours.py`: `POST/GET /hours/corrections`, `POST /hours/corrections/{id}/approve|reject`. Kinds: `missing_in`, `missing_out`, `wrong_times`, `wrong_shift`. Decisions lock the row and refuse the requester and the subject (`_decider_allowed`). `after_payroll` is set when the month's `PayrollRun` is approved or paid.

### Overtime

**Simply:** time worked past the rota can be claimed for a day, up to what the clocking shows. A manager other than the person approves it. Approved overtime is paid in the next payroll that is not final. **No overtime rate is assumed.** Until the owners set the rate and the hours in a working month under Settings, approved overtime is recorded but not paid, and the payroll says so.

For the owners' reference only (not applied): WageIndicator's summary of the Employment Code Act 2019, sections 74 and 75, describes overtime at 150% of the hourly rate, 200% on Sundays and public holidays, with the hourly rate as monthly pay divided by 208. The owners must confirm the current law and any agreement before setting these.

**Technically:** `OvertimeRecord`; unique index `overtime_once_a_day`. `GET /hours/overtime/candidates`, `POST/GET /hours/overtime`, `.../approve|reject`, `GET /hours/policy`. Settings `overtime.multiplier_percent`, `overtime.sunday_multiplier_percent`, `payroll.hours_per_month` (optional, empty until set, dual-approval keys) and `overtime.minimum_minutes` (default 15). `people.overtime_pay = basic * minutes * percent // (hours * 60 * 100)`, whole ngwee, integers only. `prepare_run` adds approved unpaid overtime up to the period end, resets it if a draft is recalculated, and writes `PayrollRun.warnings`. `Payslip.overtime_minutes`, `overtime_ngwee`.

### Bank reconciliation

**Simply:** on **Bank reconciliation** an accountant brings in the bank's statement (CSV), ticks each line against the entry in the books it is, records what only the bank knew (charges, transfers, interest), and enters the statement's closing balance. The screen shows whether everything is explained. Someone else approves it. A difference that cannot be explained needs an owner and a written reason. After approval the matched lines up to that date are locked. Nothing here changes a sale or a payment.

**Technically:** `backend/app/models/banking.py` (`BankAccount`, `StatementImport` unique on file hash per account, `StatementLine` unique `line_key`, `StatementMatch`, `Reconciliation`). `backend/app/api/v1/banking.py` under `/bank`: accounts, CSV import (`_parse`, Decimal `_ngwee`, 2 MB limit), typed lines (K0 refused), ledger lines, suggestions, match (exact totals, right direction), unmatch, record (`charge` to 6600, `transfer`, `other`; journal reference `BANK-{line id}` so it cannot post twice), reconciliations prepare/approve with point-in-time figures. Permissions `bank.reconcile`, `bank.approve`. Report `bank`. Screen `frontend/src/views/BankView.vue`.

### Settings, payroll and menu

Settings gains "Approvals and limits" (spending, refund and journal limits, temperature reading interval, payroll dual approval) and "Payroll and overtime" (left empty until decided). Kwacha boxes convert once through `toNgwee`. Payroll shows an Overtime column, overtime on the payslip, and any warnings. The menu gains Bank reconciliation, Hours and overtime (My hours for staff) and Owner approvals (owners).

---

## Part 3: Lenco foundation (switched off)

See [LENCO-INTEGRATION-PLAN.md](LENCO-INTEGRATION-PLAN.md). Built and tested against a fake Lenco only. Live payments are refused at start-up unless the system runs in production and the owners' approval is recorded. No sandbox keys exist yet, so nothing has been tried against Lenco itself.

---

## What is not done

- Lenco at the till: there is no till button yet; it waits for sandbox keys so the screen can be built against real answers.
- A screen for Lenco items needing attention: they are reported by notice, in the audit log and on the IT status page.
- Versioned migrations (Alembic) and a verified off-site backup and restore: see [DATABASE-MIGRATION-REVIEW.md](DATABASE-MIGRATION-REVIEW.md).
- Stage 29 infrastructure: prepared as a plan only, in [POST-AUDIT-DEVELOPMENT-STATE.md](POST-AUDIT-DEVELOPMENT-STATE.md). Nothing was bought or deployed.
- The 114-section master specification has still not been received; traceability is against the directive and stage reports only.
