# Backup and restoration guide

Version 1.35.0. How the data is backed up, how to restore it, how long that takes, and how to prove a restore is complete. Recovery decisions and targets: DISASTER-RECOVERY-PLAN.md.

## In plain words

Three layers protect the records. The hosting provider keeps continuous backups of the database for a few days, so it can be wound back to any minute. Once a week a full copy is taken off the provider and kept in two other places. And every restore is done into a new, separate database and checked before anyone uses it. A backup that has never been restored is only a hope, so a restore is practised every month.

## The layers

| Layer | What | Where | Kept | Status |
|---|---|---|---|---|
| 1 | Render point-in-time recovery (continuous) | Render | 3 days (Hobby) or 7 days (Pro workspace) | comes with any paid Render database; not yet created |
| 2 | Weekly logical export (`pg_dump -Fc`), encrypted | owners' cloud drive and an external drive in the safe | 12 weekly, 12 monthly | procedure below; not yet scheduled |
| 3 | Uploads (photos, receipts) | Render disk | with layer 2 | Render's database backups do not include the disk |
| PC | `scripts\backup.ps1` nightly (`schedule-backup.ps1`), 30 days | counter computer `backups\` | 30 days | in use on the restaurant PC set-up |

## Measured on 1,000,000 orders (development, 3 Dec 2026)

Database of 6.6 GB (1,006,336 orders, 986,182 payments, 5,031,110 journal lines, 5,015,925 stock moves, 248 indexes) on the 2-CPU development machine:

| Step | Time | Result |
|---|---|---|
| `pg_dump -Fc -Z 6` | 49 s | 865 MB file |
| `pg_restore -j 2` into a new database | 103 to 114 s | complete |
| `ANALYZE` | 3 s | |
| Checks (below) | about 10 s | every count and total identical; ledger summary equals journal; 3 ledger triggers present; trial balance balanced; all 11 integrity checks clear (7.8 s) |

One restaurant's first year is about a seventh of this size, so expect well under a minute for both steps. Render's own point-in-time restore time was not measured (no paid database exists yet); time it at the first rehearsal.

Lesson from the test: restoring as the database superuser with `--no-owner` left every table owned by the superuser, and the application was refused access ("permission denied for table login_attempts"). Restore with `--role=<application user>` as below.

## Taking the weekly export (hosted)

From a computer with PostgreSQL 16 client tools, using the database's **external** connection string from the Render dashboard (allow that computer's address under the database's access control for the duration, then remove it):

```
pg_dump -Fc -Z 6 -f greenbuffet-YYYY-MM-DD.dump "<external connection string>"
sha256sum greenbuffet-YYYY-MM-DD.dump > greenbuffet-YYYY-MM-DD.dump.sha256
gpg --symmetric --cipher-algo AES256 greenbuffet-YYYY-MM-DD.dump
```

Keep the `.gpg` file and the `.sha256` in both places. The passphrase lives with the owners, not with the file. Delete the unencrypted `.dump`.

Automating this (a Render cron job that dumps and uploads to object storage) is roadmap step 2.

## Restoring

Always into a new database. Never over the live one.

### From Render point-in-time recovery

Render dashboard > database > Recovery > choose the time > restore to a **new** database. Then run the checks below against it, and only then change the API's `DATABASE_URL` to it.

### From an export

```
gpg --decrypt greenbuffet-YYYY-MM-DD.dump.gpg > restore.dump
sha256sum -c greenbuffet-YYYY-MM-DD.dump.sha256
createdb -O <app user> greenbuffet_restore
pg_restore -j 2 --no-owner --role=<app user> -d greenbuffet_restore restore.dump
psql -d greenbuffet_restore -c "ANALYZE"
```

An error about the `pg_stat_statements` extension's comment can be ignored; nothing else should fail. On the restaurant PC, `scripts\restore.ps1` does this into `greenbuffet_restoretest` and compares row counts.

## Checks after every restore

Run against both the source (or the last known figures) and the restored copy; they must match:

```
select (select count(*) from orders),
       (select count(*) from payments),
       (select count(*) from journal_lines),
       (select count(*) from stock_moves),
       (select coalesce(sum(total_ngwee),0) from orders where status='paid'),
       (select coalesce(sum(amount_ngwee),0) from payments where status<>'failed'),
       (select sum(debit_ngwee) - sum(credit_ngwee) from journal_lines),           -- must be 0
       (select sum(debit_ngwee) from ledger_day_totals),
       (select sum(debit_ngwee) from journal_lines jl
          join journal_entries je on je.id = jl.entry_id where je.status='posted'), -- equals the line above
       (select count(*) from pg_trigger where tgname like 'ledger_%' and not tgisinternal); -- 3
```

Then point a copy of the API at it and check: sign in, trial balance balanced, IT > Integrity all clear, the last day's sales on the dashboard. `tests/test_backup_restore.py` automates a restore check on the test stack.

## Record of restore tests

| Date | Source | Size | Restore time | Checks | By |
|---|---|---|---|---|---|
| 3 Dec 2026 | synthetic, 1,006,336 orders | 6.6 GB | 103 to 114 s | all match | development |
