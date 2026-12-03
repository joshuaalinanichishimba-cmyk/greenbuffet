# Release and rollback guide

Version 1.35.0. How a new version reaches the restaurant, and how to go back if it is wrong.

## In plain words

Every version is tested before it goes out. It is released outside trading hours. If something is wrong after release, the previous version is put back with one button, and nothing the restaurant recorded in between is lost, because updates only ever add to the database.

## Version numbers

`MAJOR.MINOR.PATCH`, kept in three places that must match: `backend/app/services/ops.py` (`APP_VERSION`), `frontend/src/services/api.ts` and `frontend/public/sw.js`. Each release adds a line to CHANGELOG.md. IT > Health and `/api/v1/health` show the running version; the screens show theirs under Profile > This device.

## Before a release

1. All tests pass on the isolated stack: `python -m pytest -q -p no:cacheprovider --ignore=tests/browser --ignore=tests/scale` from `backend/`, and the browser tests in `tests/browser/`.
2. `npm run build` in `frontend/` succeeds.
3. If the database changes: a new Alembic revision in `backend/alembic/versions/` and the add-only steps in `core/schema_update.py`. Run `python -m app.migrate` on a restored copy of real data first, and time it. No column or table is ever dropped or renamed in the same release that stops using it.
4. Version bumped in the three places; CHANGELOG line written.
5. GitHub Checks green on the commit.

## Releasing (hosted)

1. Pick a quiet time (after 21:00 or before 07:00 Lusaka time). The Render disk means a deploy has a short pause.
2. Tell the shift: "the system will update; cash sales continue".
3. Push to the deployed branch. Render runs `python -m app.migrate` as its pre-deploy step; if it fails, the deploy stops and the old version keeps running. Render then starts the new version and switches only when `/api/v1/health` answers 200.
4. Screens: Option A, Vercel builds on push; Option B, they come with the API. Installed apps pick up the new screens next time they open with the connection up; a till with a sale open waits.
5. Smoke test (5 minutes): sign in as a cashier, make a cash sale and a refund request, see it on the kitchen board, open the owner dashboard and the trial balance, run IT > Integrity.

## Releasing (restaurant PC)

Extract the new package over the project folder, then `.\scripts\update.ps1`: it takes a backup labelled `before-update`, refreshes the Python and front-end packages, runs the add-only update, restarts the service, and waits for `/api/v1/health` to answer. It leaves `backend\.env`, the database and the backups alone.

## Rolling back

| What is wrong | Do |
|---|---|
| API misbehaves after deploy | Render > service > Deploys > the previous deploy > Rollback. The database keeps the new tables and columns; the old code ignores them |
| Screens misbehave (Option A) | Vercel > Deployments > previous > Promote to Production |
| Restaurant PC | extract the previous package over the folder, then `update.ps1` |
| Data was written wrongly by the bad version | do not roll the database back over good sales. Find the affected records (audit log, IT > Integrity), correct them by reversal, or restore a copy to compare (DISASTER-RECOVERY-PLAN.md) |

Rollback never runs a database downgrade: Alembic revisions after the baseline raise instead of dropping anything.

## Zero-downtime

On the hosted set-up without a disk, Render starts the new version alongside the old and switches traffic when healthy: no gap. With the 1 GB uploads disk, Render must stop the old one first: a gap of tens of seconds, during which tills sell offline. Moving uploads to object storage (FUTURE-GROWTH-ROADMAP.md) removes the gap.

## After a release

Watch IT > Error log and Render's metrics for an hour. Record the release in IT > Incidents only if something went wrong.
