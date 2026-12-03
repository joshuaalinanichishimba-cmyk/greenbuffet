# Go-live checklist

Version 1.35.0. Every box is ticked with evidence (a date, a name, a screenshot or a report) before real trading on the hosted system. Items marked **[done]** were completed and verified in development; everything else is open.

## Decisions (owners)

- [ ] Hosting option A or B and plan sizes approved (INFRASTRUCTURE-COST-PLAN.md)
- [ ] Workspace: Render Hobby (3-day recovery) or Pro (7-day) chosen
- [ ] Domain name chosen and bought
- [ ] Service levels agreed (MONITORING-AND-ALERTING-GUIDE.md), including RPO 15 min / RTO 2 h or the owners' own figures
- [ ] Who is IT on duty, who is the developer on call (INCIDENT-RESPONSE-PLAN.md)
- [ ] Lenco: stay off at launch, or sandbox sign-off first (LENCO-INTEGRATION-PLAN.md)
- [ ] Data protection: lawyer's advice on the Data Protection Act 2021 duties (registration, breach notice)

## Accounts and secrets

- [ ] Render, (Vercel), GitHub, Brevo, registrar accounts in the business's name; two-step sign-in on each; two owners on each
- [ ] Secrets entered by an owner in the provider dashboards only (SECRET-MANAGEMENT-GUIDE.md)
- [ ] `EMAIL_TEST_MODE`, `EMAIL_TEST_RECIPIENT`, `SYSTEM_LIVE`, `DEMO_TWO_STEP` not set in production (the server refuses the first two) **[code done]**

## Hosting

- [ ] Paid, always-on web service; paid database with backups and point-in-time recovery
- [ ] `render.yaml` plan names checked against the dashboard
- [ ] `CORS_ORIGINS` and `APP_URL` are the exact `https://` address
- [ ] `CLIENT_IP_HEADER=cf-connecting-ip` **[in render.yaml]**
- [ ] Health check passes; `/api/v1/health` shows the expected version
- [ ] Certificates issued; `http://` redirects to `https://`
- [ ] Response time from the restaurant measured (UAT D5)
- [ ] Uptime monitor and alerts set (MONITORING-AND-ALERTING-GUIDE.md)

## Email

- [ ] Sender on the business's domain verified in Brevo, SPF/DKIM/DMARC records added
- [ ] Test email to each owner arrives in the inbox, not Spam
- [ ] Sign-in code and reset link received within 2 minutes (UAT O3, O5)
- Hosted test system: Brevo accepted the sends (HTTP 201) on 3 Dec; delivery to the test inbox not yet confirmed by the owner

## Data

- [ ] Empty production database; no staging data copied
- [ ] PRODUCTION-DATA-INITIALIZATION.md steps 1 to 14 done and checked
- [ ] Opening stock count and opening balances entered and approved
- [ ] Trial balance balances on day 0

## Backups and recovery

- [ ] Point-in-time recovery confirmed on in the Render dashboard
- [ ] Off-site export job running, first copy checked
- [ ] One restore from Render's backup into a separate database, checked and timed (BACKUP-AND-RESTORATION-GUIDE.md)
- [x] Restore procedure measured on a 1,000,000-order copy in development **[done: see BACKUP-AND-RESTORATION-GUIDE.md]**

## Quality

- [x] Automated tests pass on 1.35.0 **[done: FINAL-TEST-REPORT.md]**
- [x] Role permissions checked by direct API calls for six roles **[done: test_role_matrix.py]**
- [x] Screens fast at 1,000,000 orders of history **[done: DATABASE-PERFORMANCE-REPORT.md]**
- [x] Load test with the server surviving a sign-in burst **[done: PERFORMANCE-TEST-REPORT.md]**
- [ ] GitHub Checks green on the release commit
- [ ] UAT signed off (USER-ACCEPTANCE-TESTING.md)
- [ ] Staff trained, records complete (EMPLOYEE-TRAINING-GUIDE.md)

## On site

- [ ] Backup internet (4G) tested
- [ ] UPS for router and counter computer
- [ ] Every till: installed app, USB receipt printer, offline registration approved, offline pass prepared
- [ ] Kitchen screen in place
- [ ] Paper ticket pads and a printed copy of the incident contacts at the counter

## Day 0

- [ ] Release in the quiet hours; smoke test (RELEASE-AND-ROLLBACK-GUIDE.md)
- [ ] First sale, first kitchen ticket, first card sale checked by the owner
- [ ] End of day: tills closed and counted, integrity check green, manual export taken

## Not to do at go-live

- Do not switch Lenco to live without the sandbox sign-off.
- Do not leave the free plans in place for real trading.
- Do not give anyone a shared login.
