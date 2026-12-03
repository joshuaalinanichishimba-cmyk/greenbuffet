# Disaster recovery plan

Version 1.35.0. How the business recovers from losing the hosted system or its data, with the targets and what has and has not been tested. Day-to-day fixes: EMERGENCY-RECOVERY.md. Backups in detail: BACKUP-AND-RESTORATION-GUIDE.md.

## Targets (proposed; owners to approve)

| Target | Proposed | What delivers it | Tested? |
|---|---|---|---|
| Recovery point (RPO): most data that may be lost | 15 minutes | Render point-in-time recovery on a paid database (continuous; 3 days on Hobby, 7 on Pro). Offline tills keep their own unsent sales | Not tested on Render from here (no paid database exists). Restore of a dump tested in development |
| Recovery time (RTO): longest the restaurant runs without the online system | 2 hours | restore to a new Render database and point the API at it; cash continues offline meanwhile | Restore of a 1,000,000-order dump timed in development (BACKUP-AND-RESTORATION-GUIDE.md). Render's own restore time not measured |
| Off-site copy | weekly, two places | logical export (`pg_dump -Fc`), encrypted | Script not yet scheduled (needs the owners' storage account) |

## Scenarios

### 1. Wrong data written (a bug, a mistaken bulk change)

1. Stop the harm: read-only mode (IT > Emergency controls) or roll back the code.
2. Find when it started (audit log, error log).
3. Restore a point-in-time copy from just before into a **new** database. Never over the live one.
4. Compare the affected records between the copy and live. Correct the live records by reversal entries or a reviewed, tested script.
5. Integrity check; owners and accountant sign off.

### 2. Database lost or unusable

1. Tills sell cash offline. Card and mobile money stop: tell customers.
2. Render > database > Recovery: restore to a new instance at the latest point.
3. Point the API's `DATABASE_URL` at the new database (Render redeploys).
4. Health check, integrity check, trial balance, compare the day's takings with till counts.
5. Tills send their offline sales automatically; check none are left in IT > Offline devices.

### 3. Render account or region unavailable for hours

1. Cash offline; paper for anything else.
2. If longer than half a day: bring up the restaurant PC set-up (DEPLOYMENT-GUIDE.md) from the latest off-site export, on the counter computer, and point tills at it on the local network. Offline sales made against the hosted system will be refused by the PC server (different signing key) unless `JWT_SECRET` is the same: keep a sealed copy of the production `JWT_SECRET` with the owners for this case, or enter those sales by hand.
3. When the hosted system returns, bring the PC's new sales across (a rehearsed export/import; not built).

This scenario is the weakest: the off-site export and the PC fallback have not been rehearsed together.

### 4. Ransomware or a break-in on the counter computer

The hosted system is unaffected. Wipe and reinstall the PC; remove its offline registration under IT > Offline devices; change any password used on it.

### 5. A secret leaked

SECRET-MANAGEMENT-GUIDE.md "If a secret leaks".

## Rehearsal

Once before go-live and once a year: scenario 2 against a copy, timed from "database gone" to "first sale recorded". Record the date, time taken and problems in this file.

| Date | Scenario | Time to first sale | Notes |
|---|---|---|---|
| 3 Dec 2026 | export and restore only, development, 1,006,336 orders (6.6 GB) | dump 49 s, restore 103 to 114 s, checks and API sign-in about 1 minute: under 5 minutes in all | no Render involved; every count and total matched; integrity all clear |
