# Maintenance guide

Version 1.35.0. The routine that keeps the system healthy. Each task names who does it and how long it takes.

## Daily (IT or the manager on duty, 10 minutes)

| Task | Where | Look for |
|---|---|---|
| Health | IT > Health | version, database connected, no red |
| Integrity | IT > Integrity > run | every check green; any critical one is an incident (INCIDENT-RESPONSE-PLAN.md) |
| Error log | IT > Error log | new errors since yesterday; note the reference and what the person was doing |
| Offline tills | IT > Offline devices | sales still waiting to send, tills not seen today |
| Security | IT > Security centre | locked accounts, suspicious sign-ins, "not me" reports |
| Accounting tasks | Books > Accounting tasks | failed postings (they block month end) |
| End of day | Dashboard > End of day | every till closed and counted; variances explained |

## Weekly (IT, 30 minutes)

- Backup export off Render, copied to two places; check the file size grew sensibly (BACKUP-AND-RESTORATION-GUIDE.md).
- Email: IT > Email failures; Brevo daily usage.
- Render metrics: web memory, database CPU, storage used; compare with the triggers in CAPACITY-PLANNING.md.
- Slow requests: search Render logs for `slow request`; anything regularly over 1 second goes on the developer's list.
- Support tickets: IT > Support.

## Monthly

- Restore test: restore last week's export into a scratch database, run integrity, compare the trial balance (IT, 1 hour). Record the date and result.
- Month end in Books (accountant), after accounting tasks are clear.
- Review users: anyone who left is suspended here and removed from Render, Vercel, GitHub and Brevo.
- Review trusted devices and offline devices; revoke any not recognised.
- Dependency check: `pip-audit -r requirements.txt` and `npm audit --omit=dev` (developer). Apply security fixes through the normal release path.

## Quarterly

- Update the plan sizes if a capacity trigger was hit.
- Review the incident log and this guide.
- Rotate the Brevo key; check the domain and certificates renew automatically.
- Check the provider prices in INFRASTRUCTURE-COST-PLAN.md.

## Yearly

- Rotate `JWT_SECRET` during a quiet hour with the internet up (everyone signs in again; cashiers prepare new offline passes).
- Disaster recovery rehearsal: restore to a new database and point a staging copy of the API at it; time it against the 2-hour target.
- Review data retention with the owners (nothing is deleted automatically).
- Renew the domain.

## Data growth

Nothing is deleted automatically, by design. At 400 orders a day the database grows about 1 GB a year including indexes. The screens were tested at 1,000,000 orders (about seven years at that rate) and stay fast because they ask the database for totals and use indexed date ranges. Archiving old years is not needed for a long time; if it becomes needed, it is a planned project with the accountant, not a script (FUTURE-GROWTH-ROADMAP.md).

## Database housekeeping

PostgreSQL's autovacuum handles routine clean-up. After a very large import, run `ANALYZE` (Render shell: `psql $DATABASE_URL -c 'ANALYZE'`) so the planner sees the new sizes. Do not run `VACUUM FULL` during trading hours: it locks tables.
