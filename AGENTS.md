# Green Buffet development instructions

- Continue from the current `system` branch and verify actual Git state before work. Preserve history and all existing uncommitted work. Do not merge unrelated `main`, `pos`, or `client-demo` histories.
- Read `documentation/POST-AUDIT-DEVELOPMENT-STATE.md`, `documentation/REQUIREMENTS-TRACEABILITY.md`, `documentation/DATABASE-MIGRATION-REVIEW.md`, `documentation/CODEBASE-GUIDE.md`, and `documentation/DEVELOPER-LEARNING-GUIDE.md` before substantial changes. The forthcoming 114-section master specification is authoritative once received and must be preserved verbatim.
- Never infer completion from stage reports. Verify actual frontend, API, service, model/constraint, and test behavior; record implementation and test coverage separately.
- Do not run database seed/update/reset/restore commands against a valued database without a backup. Since Stage 28B `backend/app/seed.py` calls `keep_retired()`, which deletes nothing; never reintroduce a `DROP` in the update path. Never perform destructive schema changes without explicit approval and verified isolated restoration.
- Never automatically delete orders, customers, payments, refunds, journals, stock movements, payroll, delivery or catering history, audit logs or employee records.
- Money is whole ngwee (integers). Never use floating point for authoritative totals.
- Accounting postings go through `services/recovery.post_safely`; never swallow a posting error.
- Sensitive owner actions go through `services/dual.py`; never add a path that lets one person approve their own request.
- Lenco stays `LENCO_MODE=off` until sandbox keys are supplied; live needs production plus `LENCO_LIVE_APPROVED`. A payment is confirmed only from Lenco's status API, never from the frontend or a webhook body alone. Never collect a mobile money PIN.
- Analytics never writes business records; define every figure in `services/analytics/metrics.py` and reuse `figures.py`; book figures must stay equal to the statements. Missing data is `None`, never 0.
- Anything a person would call "today" uses the Lusaka date, never the UTC date.
- Run integration tests only against a disposable loopback PostgreSQL database whose name begins `greenbuffet_test_`, with `ENVIRONMENT=test`, `GB_TEST_MODE=1`, test API at `http://127.0.0.1:18000/api/v1`, file email sink, and no provider credentials. The pytest safety guard is in `backend/tests/safety.py`. Never weaken it to target another database or host.
- Keep electronic payment integrations in test/sandbox mode until explicitly authorized. Do not expose secrets in output, logs, docs, commits, or screenshots.
- Preserve existing branding and working Stage 1–27 functionality. Do not push, deploy, purchase services, or access production systems without explicit authorization.
- Before substantial application changes, present the requirements assessment, risks, dependencies, and acceptance criteria. Update the traceability matrix, tests, state, roadmap, and learning material as work is verified.
- Explain significant findings in clear language first, then technical detail with Green Buffet file and function references.

## Continuation documents

- `documentation/MASTER-PRODUCTION-SPECIFICATION.md` — authoritative specification, to create only from the complete user-supplied text.
- `documentation/REQUIREMENTS-TRACEABILITY.md` — per-requirement source and test mapping.
- `documentation/POST-AUDIT-DEVELOPMENT-STATE.md` — checkpoint, verification and next work.
- `documentation/DATABASE-MIGRATION-REVIEW.md` — destructive schema inventory and safe migration approach.
- `documentation/TEST_REPORT.md` — verified test outcomes and limitations.
- `documentation/STAGE-28B-REPORT.md` — critical fixes and Stage 28B features, simple then technical.
- `documentation/LENCO-INTEGRATION-PLAN.md` — Lenco foundation, safety rules, and what sandbox and live need.
- `documentation/BUSINESS-ANALYTICS-GUIDE.md` — every analytics section, figure, permission and test.
- `documentation/DEVELOPMENT_PLAN.md`, `ROADMAP.md` — historical plans to reconcile against actual requirements.
- `documentation/CODEBASE-GUIDE.md`, `DEVELOPER-LEARNING-GUIDE.md` — architecture and learning references.
