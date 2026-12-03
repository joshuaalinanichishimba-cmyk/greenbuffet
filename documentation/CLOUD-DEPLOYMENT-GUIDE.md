# Cloud deployment: Vercel and Render

How The Green Buffet runs on the internet:
- **Vercel** serves the screens.
- **Render** runs the API.
- **Render PostgreSQL** keeps the data.

Everything this needs is in the repository, but **nothing has been created, bought or deployed**. Each step marked *Owner* needs an owner's account, card or approval.

The single-server Docker plan in `deploy/DEPLOY.md` still works. The restaurant computer set-up in `scripts/` is unchanged and remains the fallback if the internet is down.

## The shape

```
 staff phones, tills, laptops
        |
        |  https://app.<domain>        (screens, from Vercel)
        |  https://api.<domain>/api/v1 (data, from Render)
        v
 Vercel  ---- serves the built screens only; holds no secret
 Render web service "greenbuffet-api" (one worker, Frankfurt)
        |  private connection, same region
        v
 Render PostgreSQL "greenbuffet-db" (no public access)
```

**How the screens find the API.** They learn the API's address once, at build time, from `VITE_API_BASE_URL`. Sign-in uses a bearer token, not cookies, so the two addresses being different needs no cookie settings.

**What each side enforces:**
- The API accepts requests only from the screens' exact address (`CORS_ORIGINS`).
- The screens' page carries a policy that lets it talk to that API address and nothing else.

## What is in the repository

| File | What it does |
|---|---|
| `render.yaml` | Render Blueprint: the API service and the database, health check, pre-deploy update, environment variables. Secrets are asked for in the dashboard, never stored in the file |
| `backend/app/migrate.py` | The pre-deploy step. Adds new tables and columns, never removes anything, never creates an owner, never prints a password |
| `frontend/vercel.json` | Build settings, single-page routing, security headers, caching (screens' code cached for a year, the page and the service worker always checked) |
| `frontend/vite.config.ts` | At build time: writes the page's security policy for the chosen API address, and gives the service worker a fresh cache name for every build |
| `frontend/.env.example` | The one front-end setting |
| `.github/workflows/checks.yml` | Runs every API test, the security probe and the screens' build on each push. It uses a throwaway database and throwaway keys |

## Before anything is bought (Owner)

1. **Domain.** Decide the domain and who holds it. Use two names on it: `app.` for the screens and `api.` for the API.
2. **Plans.** Open Render's pricing page and choose the plans. `render.yaml` names a small paid web plan and a small paid database plan. Check those names against the dashboard, because Render renames plans.
   - **Do not use the free database for real sales.** It expires.
   - **The free web plan is too slow for a till.** It sleeps when idle.
3. **Region.** Frankfurt is written in. Measure the delay from Kitwe before choosing: open a Render test service in two regions and time a request from the restaurant. A region cannot be changed after creation.
4. **Approval.** Both owners agree the monthly cost in writing.

## Order of work

Do this twice: first as **staging** with made-up data, then as **production**. Staging uses `ENVIRONMENT=staging`, a separate database and separate addresses. All the production safety checks apply to staging too.

### 1. GitHub (Owner approves the push)

1. Push the branch.
2. In the repository's settings, protect the main branch so a pull request needs the **Checks** workflow to pass.
3. Turn on secret scanning.

### 2. Render: database and API

1. In Render: **New, then Blueprint**. Choose the repository and the branch.
2. Render reads `render.yaml`, shows the plan and the price, and asks for every value marked `sync: false`:

| Variable | Value |
|---|---|
| `CORS_ORIGINS` | The screens' exact address, e.g. `https://app.greenbuffet.co.zm`. Several are separated by commas. No `*`; the API refuses to start with one |
| `APP_URL` | The same address. Reset links point here. Must be https |
| `SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM` | The mail account. For Gmail this is an App Password, typed by the owner, never sent to anyone |

3. Render fills in the rest itself:
   - `DATABASE_URL` comes from the database. It is never typed or copied.
   - `JWT_SECRET` is a random value Render makes once.
   - `ENVIRONMENT=production` and `LENCO_MODE=off` are set by the Blueprint.
4. On each deploy, Render does three things in order:
   - It runs `python -m app.migrate`. If that fails, the old version keeps running.
   - It starts the API.
   - It waits for `/api/v1/health` to answer. The health check fails if the database cannot be reached.

The API also refuses to start, with a plain message in the Render log, if any of these is unsafe:
- a weak or missing `JWT_SECRET`;
- test sign-in switched on;
- file email;
- an http address for anything other than a local network;
- `CORS_ORIGINS=*`.

### 3. The first owner

The pre-deploy step deliberately creates no owner. Once, and only once:

1. In the Render dashboard, open the API service and go to **Shell**.
2. Run:
   ```
   python -m app.seed owner-one@example.com
   ```
3. A temporary password is shown once, in that shell only. The owner must change it on first sign-in.
4. The second owner is then added from **Team** in the system. It is never added from the shell.

Do not run `python -m app.starter_accounts` or switch on test sign-in on staging or production. Both are refused there anyway.

### 4. Vercel: the screens

1. In Vercel: **Add New, then Project**, then import the repository.
2. Set **Root Directory** to `frontend`. Vercel then reads `frontend/vercel.json`.
3. Add one environment variable, `VITE_API_BASE_URL`, as `https://api.<domain>/api/v1`.
   - Set it for Production.
   - Set a staging value for Preview, so preview builds never talk to the production API.
   - It is not a secret. It is visible in the built page.
4. Deploy. Then, under **Settings, then Domains**, add `app.<domain>`.

### 5. Domain records (Owner, at the domain registrar)

| Name | Type | Points to |
|---|---|---|
| `app` | CNAME | The value Vercel shows under Domains |
| `api` | CNAME | The value Render shows under the service's Custom Domains |

**After the records are in:**
- Add `api.<domain>` as a custom domain on the Render service. Render and Vercel both issue the https certificates themselves.
- If the API address changed, set `VITE_API_BASE_URL` to it and redeploy the screens, because it is fixed at build time.

### 6. Checks before anyone uses it

- `https://api.<domain>/api/v1/health` answers `ok`.
- The screens open. The browser console shows no "Content Security Policy" refusals.
- Sign in, then:
  - make a test sale on staging;
  - open the kitchen screen and check it says it is live;
  - sign out.
- **Forgot your password** sends a link that opens on `app.<domain>`.
- An outside uptime monitor checks `/api/v1/health` every few minutes and emails both owners if it fails. UptimeRobot and Better Stack both have free plans. *(Owner)*

## Updating

**The normal path:**
- Merge to the deployed branch.
- GitHub runs **Checks**.
- Render deploys only when they pass (`autoDeployTrigger: checksPass`). Vercel builds the screens on every push.
- Installed apps on phones and tills pick up the new screens the next time they open with the connection up. Each build has its own cache name.

**When things go wrong:**
- **A database update fails:** the deploy stops and the previous version keeps running.
- **A deploy turns out bad:** use **Rollback** on the previous deploy, in Render and in Vercel.
  - Rolling back the API does not undo database additions. That is safe, because updates only ever add.

## Backups (Owner decides before real data)

Render's paid database keeps automatic backups for a limited period, which depends on the plan. That is not enough on its own.

Before real sales:
1. Restore a backup into a separate database and check the totals: sales, payments, refunds, stock and the ledger.
2. Write down the result.
3. Keep an independent encrypted copy outside Render.

`DATABASE-MIGRATION-REVIEW.md` has the plan.

## What is not done, and why

| Item | Why |
|---|---|
| Accounts, plans, domain, deploys | Need the owners' accounts, money and approval |
| The **Checks** workflow has not run on GitHub | The branch has not been pushed. Its steps mirror the local test stack, where they pass |
| Lenco webhook | `LENCO_MODE` stays `off`. When sandbox keys exist, Lenco's webhook address will be `https://api.<domain>/api/v1/lenco/webhook` |
| Several API workers | Safe since 1.34.0 (sign-in limits are in the database). One worker fits the 512 MB plan; two need about 800 MB (CAPACITY-PLANNING.md) |
| Kitchen socket token in the address | Browsers cannot send headers on a WebSocket, so the kitchen screen passes its sign-in token in the address. The API's own log blanks it. Render's request log may still record it, so limit who can read those logs |
| Push notifications | Need a push service. In-system and email notices work |
| Uploaded files | Kept on a 1 GB Render disk (`UPLOADS_DIR=/var/data/uploads`). A disk means each deploy has a short pause, so deploy outside trading hours. Render's database backups do not include the disk; the off-site copy must take both |
