# Green Buffet — Disaster Recovery Guide

Kept in the GitHub repository so it can be read when the Green Buffet system itself is down.
Last reviewed: 12 December 2026 (release 1.46.0).

## 1. What protects the business records

| Layer | What it is | Where | Retention | Who can use it |
|---|---|---|---|---|
| 1. Render point-in-time recovery | Continuous backup of the paid database (`greenbuffet-staging-db-mzae`, plan basic-256mb) | Render, same region as the database | 3 days (Hobby workspace), 7 days on Pro | Owner with the Render login |
| 2. Render on-demand export | "Create export" on the database's Recovery page; a `.dir.tar.gz` | Render | 7 days; download to keep longer | Owner with the Render login |
| 3. Encrypted backup from the system | IT Operations Centre → Backups → **Create backup now**. Whole database, encrypted with the owner's passphrase (AES-256-GCM, scrypt), SHA-256 recorded | The owner's own device (and wherever they copy it) | As long as the owner keeps it | Owners only |
| 4. Uploaded files | Kept inside the database since 1.46.0, so layers 1–3 include them | Database | As above | — |
| 5. Source code | GitHub `joshuaalinanichishimba-cmyk/greenbuffet`, branch `analytics` | GitHub | Full history | Owner / developer |
| 6. Configuration and secrets | Render and Vercel environment variables | Render, Vercel dashboards | — | Owner with those logins |

**Not protected by any database backup:** sales still waiting on a till that has not reached the server. They live in that device's browser storage until it syncs. Never clear a till's browser data, uninstall the app, or reset the device while it shows sales waiting.

**Never** put a database backup, payroll export or secret in a GitHub repository, email or chat.

## 2. Recommended routine (proposed; owners decide)

- Weekly: an owner takes **Create backup now**, saves the file in two places (e.g. laptop and a USB stick or personal cloud drive), then uses **Check file** on it.
- Before any big change (a migration, a data cleanup, a high-risk repair): take a backup of kind *Before a big change*. High-risk repairs in the IT centre are refused without a backup from the last 24 hours.
- Monthly: restore the latest backup into a scratch database (section 4) and record the result.
- Keep the backup passphrase written down **apart from** the files. Without it nobody can open a backup. Two owners should each know where it is.

Automatic scheduled backups are **not** running: the free web service sleeps when idle and has no scheduler, and there is no paid off-site storage. Options, if wanted (owners to approve any cost):
- A Render cron job (paid per minute of run time) uploading the encrypted file to Cloudflare R2 (10 GB free per month, then about US$0.015 per GB-month) or Backblaze B2.
- GitHub Actions on a schedule (blocked while the GitHub account's billing lock lasts).

## 3. Recovery objectives (honest estimates)

- **RPO (data that could be lost):** with Render PITR, minutes, if the problem is noticed within 3 days. From layer-3 backups only: everything since the last one (up to 7 days with weekly backups).
- **RTO (time to be back):** not yet measured on live data. Expect 1–3 hours: a new database, restoring, checking, and pointing the server at it. The 716,000-row test database restored and checked in about 15 seconds; the rest is setup.

## 4. Restoring a layer-3 backup (always into a separate database first)

1. Create an **empty** PostgreSQL database that is *not* the live one. Options: a temporary Render database (billed; owner approval), or PostgreSQL 16+ on a computer you control.
2. On a computer with the repository and Python 3.13:
   ```
   cd backend
   python -m venv .venv && .venv/bin/pip install -r requirements.txt
   DATABASE_URL=<the LIVE address, only so the tool can refuse it> \
   .venv/bin/python -m app.restore_backup GB-BKP-YYYYMMDD-NNNN.gbbak --check-only
   .venv/bin/python -m app.restore_backup GB-BKP-YYYYMMDD-NNNN.gbbak --target postgresql+psycopg://USER:PW@HOST:5432/RECOVERY_DB
   ```
   The passphrase is asked for on the keyboard. The tool refuses the live database and a target that has any tables.
3. Read the printed checks. All must be `ok`: row counts match the backup, journals balance, owner accounts present, staff numbers unique, payments belong to orders, stock moves belong to items.
4. Spot-check in the recovered copy: owners and staff, recent sales and payments, the trial balance, stock on hand, a few uploaded files.
5. **Switching over** (only after 3–4, owner decision): in Render set the web service's `DATABASE_URL` to the recovered database, redeploy, and check `https://pos.thegreenbuffet.com/api/v1/health` shows `"database":"connected"`. Keep the old database untouched until the business has run normally for some days.
6. After switching: sign in on every till so waiting offline sales sync. Each sale has its own id, so a sale already in the restored data is not entered twice. Check the till totals against the cash.

The backup must come from the same release as the code doing the restore (the tool checks the schema revision). For an older backup, check out the matching release tag or commit first.

## 5. Scenarios

### Render backend down (site says "cannot reach the server")
- **Detect:** login page shows the connection status; `/api/v1/health` fails; Render dashboard shows the service failed or suspended.
- **Contain:** tills keep selling cash offline on approved devices. Do not clear device data.
- **Recover:** Render dashboard → service `greenbuffet-staging-api-mzae` → Events/Logs. If a deploy failed, roll back to the previous deploy. If suspended for billing, the owner resolves billing.
- **Validate:** health shows connected; tills sync their waiting sales.

### Database failure, accidental deletion or corruption
- **Contain:** stop changes (IT → Controls, or switch the service off in Render if data is being damaged).
- **Recover:** prefer Render PITR (Recovery page → *Restore database* to a time just before the problem; this creates a new database, billed). Otherwise section 4 with the newest checked backup.
- **Validate:** section 4, steps 3–4. Reconcile offline sales and cash.
- **Communicate:** tell staff which records may have to be re-entered (anything after the recovery point).

### Failed database migration after a deploy
- The server stays on "starting" and logs "database update failed". Migrations here are additive; roll the Render deploy back to the previous release. If data was changed, use PITR to just before the deploy.

### Vercel (screens) deployment failure
- Vercel dashboard → project `greenbuffet-staging` → Deployments → promote the previous Ready deployment. Check the screens' version against `/api/v1/health` version: an older screen may not know newer server features, but the server keeps old endpoints.

### Loss of GitHub access
- Render and Vercel keep running the last deployed code. Every developer clone holds full history. Contact GitHub Support for account recovery; do not create a new account to evade a billing lock.

### Uploaded files missing
- Since 1.46.0 they are in the database and come back with it. Files uploaded **before** 1.46.0 were on the server's temporary disk and were lost at each deploy; re-upload them.

### Domain problems (pos.thegreenbuffet.com)
- Vercel project → Domains shows the status. `greenbuffet-staging.vercel.app` keeps working meanwhile. API at `api.thegreenbuffet.com` is on Render → Settings → Custom domains.

### Compromised credentials or security incident
- Change the affected secret at its source (Render env var, Brevo key, database password via Render), redeploy. Rotating `JWT_SECRET` signs everyone out.
- In the system: Team → suspend affected accounts; IT → Repairs → *Sign one account out everywhere*; owners sign each other out from Team.
- Remove leftover variables not in use (`DEMO_PUBLIC_PASSWORD`, `DEMO_LINK_KEY`, `BOOTSTRAP_OWNER_PASSWORD`).

### Failed application update on a till
- The app keeps the old version until the new one is ready. If a till misbehaves, reload; never clear site data while sales are waiting (the till shows a count).

## 6. Escalation

1. IT administrator: diagnose with IT → Run diagnostics; repairs from the fixed list only.
2. Owner(s): anything touching money, pay, restoring data, deleting backups, or spending.
3. Providers: Render support (database recovery), Vercel support, GitHub support, Brevo support.
4. Developer: Joshua Chishimba (Altiora Technologies).
