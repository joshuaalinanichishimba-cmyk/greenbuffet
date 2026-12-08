# Domain and DNS Guide: thegreenbuffet.com

Written 7 December 2026 (version 1.35.4, branch `domain`; updated for the low-cost one-server set-up in 1.35.5). This guide records
the baseline before any DNS change, the plan for each address, the exact steps,
how to check each one, and how to undo it. Nothing in it is a secret: no
passwords, tokens or keys belong in this file.

## 1. Status at a glance

| Address | Purpose | Points to | Status |
|---|---|---|---|
| thegreenbuffet.com | Future restaurant website | nothing yet | Reserved for future development |
| www.thegreenbuffet.com | Future website alias | nothing yet | Reserved for future development |
| order.thegreenbuffet.com | Future customer ordering | nothing yet | Reserved for future development |
| status.thegreenbuffet.com | Future status page | nothing yet | Reserved for future development |
| staging.thegreenbuffet.com | Staff app, testing copy | Vercel project `greenbuffet-staging` | Ready to configure (free); steps in section 4 |
| staging-api.thegreenbuffet.com | Testing API (Lenco sandbox webhooks, direct checks) | Render service `greenbuffet-staging-api-mzae` | Ready to configure (free); steps in section 4 |
| pos.thegreenbuffet.com | Staff app (screens and API), production | one Render service, behind Cloudflare's free proxy (not created) | Blocked: needs the production service and the owners' approval (about $14/month) |
| api.thegreenbuffet.com | Same production service, for Lenco and machines | the same Render service, behind Cloudflare (not created) | Blocked: as above |

The code is ready for `pos` and `api` (section 3). They can only be connected
once the services behind them exist: a DNS record for a service that does not
exist gives staff a certificate error or a blank page.

## 2. Baseline recorded on 7 December 2026, before any change

**Render** (workspace "Joshua's workspace", Frankfurt)
- Web service `greenbuffet-staging-api-mzae` (`srv-dc7mlp6i0phs73dj7mf0`):
  free plan, branch `analytics`, live on commit `a63b0d4` (1.35.3),
  address https://greenbuffet-staging-api-mzae.onrender.com.
- Environment variable names (values never recorded here): APP_URL,
  BOOTSTRAP_OWNER_EMAIL, BOOTSTRAP_OWNER_PASSWORD, BREVO_API_KEY,
  CLIENT_IP_HEADER (x-real-ip), CORS_ORIGINS, DATABASE_URL, DEMO_TWO_STEP,
  EMAIL_FROM, EMAIL_FROM_NAME, EMAIL_MODE, EMAIL_TEST_MODE,
  EMAIL_TEST_RECIPIENT, ENVIRONMENT, JWT_EXPIRE_MINUTES, JWT_SECRET,
  LENCO_MODE, MALLOC_ARENA_MAX (2), PYTHON_VERSION, SYSTEM_LIVE,
  TWO_STEP_PAUSED (true).
- Database `greenbuffet-staging-db-mzae` (`dpg-dc7ml76i0phs73dj5hag-a`):
  PostgreSQL 18, free plan, no connection pool, **expires 1 January 2027**
  (Render deletes free databases after 30 days). Staging data only.
- No production web service and no production database exist.

**Vercel**
- Project `greenbuffet-staging`, deployed from `D:\The Green Buffet` with
  `npx vercel deploy --prod`; address https://greenbuffet-staging.vercel.app.
- `VITE_API_BASE_URL=/api/v1` saved in the project (Production).
- `frontend/vercel.json` relays `/api/*` to Render (Airtel refuses Render's
  addresses directly: ISS-19).
- No production project exists.

**Cloudflare**: not inspected. No connector here can read or change Cloudflare
DNS, and the browser could not be connected on 7 Dec. Before the first change,
export the zone (DNS > Records > Import and Export > Export) and keep the file
with the business records. Sections 4 and 6 say what to look for.

**GitHub**: `joshuaalinanichishimba-cmyk/greenbuffet`, branches `analytics`
(what staging runs) and `domain` (this work).

## 3. How the addresses fit together

**Production (low-cost, 1.35.5): one Render service, Cloudflare in front, no Vercel.**

```
Staff phone / till / kitchen tablet
   |  https://pos.thegreenbuffet.com
   v
Cloudflare (free plan, proxied "orange cloud"): Airtel connects here
   v
Render web service (Starter, Docker image from deploy/Dockerfile):
   the screens (frontend/dist) and the API (/api/v1) on the same address
   v
Render PostgreSQL (Basic-256mb, private: no public address)

Lenco -> https://api.thegreenbuffet.com/api/v1/lenco/webhook (same service, also proxied)
```

**Staging (unchanged, free): Vercel for the screens and relay, free Render API.**

```
https://staging.thegreenbuffet.com (Vercel) --/api/*--> greenbuffet-staging-api-mzae.onrender.com
Lenco sandbox -> https://staging-api.thegreenbuffet.com/api/v1/lenco/webhook
```

Why this shape:

- **Airtel refuses Render's own addresses (ISS-19).** Phones must never
  connect to Render directly. Staging solves this with Vercel's relay. Production
  uses Cloudflare's free proxy instead, because Vercel's free plan is for
  non-commercial use and Pro costs $20 a month. Cloudflare's proxy also passes
  the kitchen board's live connection (WebSocket), which Vercel's relay cannot.
- **One address for screens and API.** The sign-in cookie is HttpOnly,
  SameSite=Strict and has no Domain attribute, so it belongs to
  `pos.thegreenbuffet.com` alone. No CORS is needed for staff. A future
  `order.` or main-domain site cannot read or send staff sessions. Customer
  sign-in must be a separate system (section 9).
- **The visitor's address is trusted only from Cloudflare.** Production sets
  `CLIENT_IP_HEADER=cf-connecting-ip`. Cloudflare overwrites that header on every
  request, including requests to the `onrender.com` address (Render's own edge is
  Cloudflare), so nobody can type a false address to dodge the sign-in limits.
  This closes SEC-12 for production. The sign-in email's town and country also
  come only from the trusted proxy's headers (`net.approximate_location`).
- **Staging can never touch production records.** Every Vercel address relays
  to the staging API only. Production has its own service and database.
- **HSTS** is `max-age=31536000` without `includeSubDomains`. No domain is
  on the preload list.
- **Search engines**: every response, from Vercel and from the API, sends
  `X-Robots-Tag: noindex, nofollow, noarchive`, and `index.html` has the meta tag.
  That is not protection: every screen and endpoint still requires sign-in and
  a role.

## 4. Steps now (free): staging on the domain

Do these in order, and check each step before moving to the next.

### 4.1 Cloudflare first look (5 minutes)
1. Cloudflare > thegreenbuffet.com > Overview: the zone must say **Active**.
   If it says Pending, the domain's nameservers are not yet Cloudflare's, and
   nothing below will work until they are.
2. DNS > Records > Export, and keep the file (that is the rollback baseline).
3. Note any existing records. **Keep MX, SPF (`v=spf1`), DKIM and DMARC
   records**: they belong to email. Look for:
   - existing `staging`, `staging-api`, `pos` or `api` records, which would
     conflict. Tell me before deleting any.
   - a wildcard `*` record. It can send unknown addresses somewhere unexpected.
   - **CAA records**. If any exist, they must allow `letsencrypt.org` (Vercel)
     and `letsencrypt.org` / `pki.goog` (Render), or certificates will fail.
4. Account security: Cloudflare > My Profile > Authentication: turn on
   two-step sign-in. Domain Registration > thegreenbuffet.com: confirm the
   transfer lock is on. Both are free.

### 4.2 staging.thegreenbuffet.com -> Vercel
1. Vercel > greenbuffet-staging > Settings > Domains > Add
   `staging.thegreenbuffet.com`. (Or from `D:\The Green Buffet`:
   `npx vercel domains add staging.thegreenbuffet.com`.)
2. Vercel shows the record to create. Copy **its** target exactly, usually a
   CNAME such as `cname.vercel-dns.com` or a project-specific
   `….vercel-dns-0xx.com`.
3. Cloudflare > DNS > Add record: Type CNAME, Name `staging`, Target = what
   Vercel showed, **Proxy status: DNS only (grey cloud)**, TTL Auto.
   Vercel's guidance is to leave its domains unproxied. A proxied record
   breaks its certificate renewal and adds a second cache.
4. Wait until Vercel shows "Valid Configuration" and a certificate (minutes,
   sometimes up to an hour).

### 4.3 staging-api.thegreenbuffet.com -> Render
1. Render > greenbuffet-staging-api-mzae > Settings > Custom Domains > Add
   `staging-api.thegreenbuffet.com`.
2. Render shows the record: a CNAME to
   `greenbuffet-staging-api-mzae.onrender.com`. Use exactly what Render shows.
3. Cloudflare: CNAME, Name `staging-api`, Target as shown, **DNS only (grey)**.
4. Click Verify in Render and wait for the certificate.

### 4.4 Tell the server its new address
Once 4.2 shows a certificate, I set these on Render (or you can in Settings >
Environment). Each change redeploys the service:
- `APP_URL=https://staging.thegreenbuffet.com` (the link in reset emails)
- `CORS_ORIGINS=https://staging.thegreenbuffet.com,https://greenbuffet-staging.vercel.app`

### 4.5 Checks (paste the output back)
```powershell
nslookup staging.thegreenbuffet.com 1.1.1.1
nslookup staging-api.thegreenbuffet.com 1.1.1.1
curl.exe -s https://staging-api.thegreenbuffet.com/api/v1/health
curl.exe -sI https://staging.thegreenbuffet.com/till
curl.exe -s https://staging.thegreenbuffet.com/api/v1/health
```
Expected:
- the health call returns JSON with `"ok"` and version 1.35.4.
- `/till` returns `200` with `x-robots-tag: noindex`, so a refresh on any
  screen works.
- the relayed health call gives the same JSON.
- on phones: sign in at https://staging.thegreenbuffet.com on Airtel, MTN and
  Zamtel; Profile > This device shows 1.35.4; install to the home screen works.

**Airtel note:** `staging-api.thegreenbuffet.com` resolves to Render's
addresses, which Airtel refuses. That is expected and harmless: phones use
`staging.thegreenbuffet.com/api`, and only Lenco and checks from a computer use
`staging-api` directly.

## 5. Email from the domain (lets two-step sign-in come back)

Sign-in codes were paused (`TWO_STEP_PAUSED=true`) because mail from a free
address was not delivered. With the domain:
1. Brevo > Senders, Domains & Dedicated IPs > Domains > Add
   `thegreenbuffet.com`. Brevo lists the records: a `brevo-code` TXT, DKIM
   records and a DMARC TXT.
2. Add each one in Cloudflare exactly as Brevo shows it, DNS only. **If an
   SPF record already exists, merge `include:spf.brevo.com` into it**, because
   a domain may have only one SPF record.
3. When Brevo shows the domain as authenticated, set on Render
   `EMAIL_FROM=no-reply@thegreenbuffet.com` (a sender on the authenticated
   domain).
4. Send a test from the IT screen (Send me a test email). Check it arrives in the
   inbox, not spam, on Gmail and on the restaurant's own address.
5. Only then set `TWO_STEP_PAUSED=false` and sign in once with a code.
   `TWO_STEP_PAUSED` is refused by the server in production.

## 6. Cloudflare settings

| Setting | Value | Why |
|---|---|---|
| staging (Vercel) | **DNS only** | Vercel issues its own certificate and recommends no proxy. |
| staging-api, pos, api (Render) | **DNS only while adding the domain, then Proxied** | Render issues the certificate first over DNS-only. After that, Cloudflare's proxy is what lets Airtel users in. |
| SSL/TLS mode | **Full (strict)** | Cloudflare checks Render's real certificate. Never use Flexible: it causes redirect loops and drops encryption. |
| Always Use HTTPS | On | |
| Minimum TLS version | 1.2 | |
| Bot Fight Mode, "I'm Under Attack", browser challenges | **Off** | A challenge page would block the tills' API calls and Lenco's webhook. |
| Caching | Default (no "cache everything" rule) | Cloudflare caches only static files by extension. Pages, `/api/*` and `sw.js` send `no-cache`, and authenticated responses are never cached. |
| WebSockets | On (default) | Lets the kitchen board use its live connection. |
| DNSSEC | On, once records are settled | |
| Wildcard records | None | |
| Account | Two-step sign-in on; transfer lock on | |

Rate limiting is done by the API itself (per address and per account). Do not
add Cloudflare rate-limiting rules for `/api/v1/lenco/webhook`.

## 7. Production (pos and api): when approved, about $14 a month

Costs and limits: `INFRASTRUCTURE-COST-PLAN.md`, "Low-cost production".

**Before creating anything, prove the Cloudflare route on staging (free):**
after 4.3, switch the `staging-api` record to **Proxied**, set SSL/TLS to Full
(strict), wait 2 minutes, then on Airtel data **with WARP off** run
`curl.exe -s https://staging-api.thegreenbuffet.com/api/v1/health`. JSON with
`"ok"` means Airtel reaches Render through Cloudflare, and this design works.
`Connection refused` means it does not: keep Vercel (Pro, +$20) for production.

Then, with the owners' approval:
1. Render > Blueprints > New > this repository. Blueprint `render.yaml`
   creates `greenbuffet-api` (Docker, Starter, 1 GB disk) and `greenbuffet-db`
   (Basic-256mb). Enter the `sync: false` values (owner email, Brevo key,
   sender) in the dashboard, never in Git. The staging database is not reused.
2. Wait for the first deploy. Check `https://greenbuffet-api.onrender.com/api/v1/health`
   shows `"database":"connected"` before any DNS. A custom domain does not fix
   an unhealthy service.
3. Render > greenbuffet-api > Custom Domains: add `pos.thegreenbuffet.com`
   and `api.thegreenbuffet.com`. In Cloudflare add the two CNAMEs Render shows,
   **DNS only**. When Render shows both as verified with certificates, switch
   both records to **Proxied**.
4. Checks: the screens load at https://pos.thegreenbuffet.com, a refresh on
   /till works, sign-in works on Airtel, MTN and Zamtel, the kitchen board
   updates live, and Profile > This device shows the version.
5. Lenco (only when the owners approve live use): webhook URL
   `https://api.thegreenbuffet.com/api/v1/lenco/webhook`. The server checks the
   `X-Lenco-Signature` header and then asks Lenco's status API before believing
   any payment. Live mode also needs
   `LENCO_LIVE_APPROVED=approved-by-both-owners`. Sandbox keys go on staging only.

The image (`deploy/Dockerfile`) builds the screens with `/api/v1`, installs
`pg_dump` 18 for the backup button, and starts as root only to make the
uploads folder on Render's disk writable. It then runs as the `greenbuffet` user.
`.dockerignore` keeps `.env` files, `.venv`, `node_modules`, uploads and
backups out of the image.

## 8. Moving staff to a new address (offline data)

Browser storage belongs to one address. `staging.thegreenbuffet.com` (and
later `pos.…`) starts empty: no saved sign-in, no offline sales.

Before anyone switches:
1. On every till, tablet and phone, open the app at the **old** address and
   confirm nothing shows "waiting to send". If something does, connect and
   wait until it is sent.
2. Then open the new address, sign in, and install it to the home screen.
   Remove the old icon.
3. Keep `greenbuffet-staging.vercel.app` working (it is not removed) until
   every device has moved.

## 9. Future expansion (reserved addresses)

- `thegreenbuffet.com` and `www`: a separate small Vercel project (static
  menu, hours, location). It reads a public menu endpoint and nothing else.
- `order.thegreenbuffet.com`: a separate front end with its own customer
  accounts. Customer sign-in must use its own token audience or table and its
  own cookie, and must never be accepted by staff endpoints. Planned routes go
  under `/api/v1/public/` and `/api/v1/customers/`, each with an explicit list
  of the fields it may return (no costs, margins, payroll, staff or audit data).
  Orders go through the existing order and stock services with an
  idempotency key, so the kitchen, stock and books stay one system. Details and
  required database changes are in `FOR-ONLINE-ORDERS.md` and
  `FUTURE-GROWTH-ROADMAP.md`. No speculative tables were added now.
- Mobile apps use `https://api.thegreenbuffet.com` with the customer
  authentication above. No extra domain is needed.
- `status.thegreenbuffet.com`: an external status page (for example a free
  uptime-monitor page) as a CNAME when chosen.

## 10. Rollback

| What went wrong | Undo |
|---|---|
| A new record breaks something | Cloudflare: delete that record (or restore from the export in 4.1). The old `*.vercel.app` and `*.onrender.com` addresses keep working throughout. |
| Reset emails point at the wrong address | Render: set `APP_URL` back to `https://greenbuffet-staging.vercel.app`. |
| 1.35.4 code misbehaves | Deploy `analytics` (1.35.3) again: `git checkout analytics`, then the usual push and deploy. |
| Email records cause delivery problems | Remove the Brevo records, and set `EMAIL_FROM` back and `TWO_STEP_PAUSED=true`. |

## 11. Open items

- Cloudflare zone not yet inspected (no access from here). Done in 4.1.
- SEC-12: closed for production by the Cloudflare design (section 3).
  It remains on staging, where `x-real-ip` from Vercel's relay is trusted and a
  direct caller to the `onrender.com` address could type it. That is acceptable
  for test data. Per-account sign-in limits still apply.
- The production Docker image has not been built yet. Docker Hub is unreachable
  from the development sandbox. The same layout (entrypoint, built screens,
  headers, uploads ownership) was run and checked directly. The first real build
  happens on Render when production is created.
- Staging database is deleted by Render on 1 January 2027 unless upgraded.
- Kitchen board live socket cannot pass Vercel's relay; it polls every few
  seconds (known since 1.35.2).
