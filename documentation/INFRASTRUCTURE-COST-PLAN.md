# Infrastructure cost plan

Version 1.35.0. Prices checked on 3 December 2026 from render.com/pricing and vercel.com/pricing and Vercel's terms. Prices are in US dollars per month, before tax, and change; check them again on the day of purchase. Nothing has been bought.

## In plain words

For one restaurant, a reliable hosted set-up costs about **$32 to $52 a month** (roughly K850 to K1,400 at about K26.5 per dollar; check the rate). The free plans used for the test system are not suitable for real trading: the free server sleeps when idle and takes up to a minute to wake, the free database is small and temporary, and Vercel's free plan is for personal, non-commercial use only.

## Low-cost production (1.35.5, owners' budget 7 Dec 2026)

Decision on 7 December 2026: **$6 a month now** (upgrade the existing staging
database so it stops expiring), **no production services until approved**.
Prices re-checked that day on render.com/pricing and vercel.com.

### Now: about $6.30 a month

| Item | Monthly | Status |
|---|---|---|
| Upgrade `greenbuffet-staging-db-mzae` from Free to Basic-256mb | $6.00 | Approved; done by the owner in the dashboard |
| Its storage, 1 GB | about $0.30 | Comes with the upgrade |
| Staging API (free), Vercel (free) | $0 | Testing only: not for real trading |

The upgrade keeps all data, removes the 1 January 2027 expiry and adds
point-in-time recovery (3 days on a Hobby workspace).

### Go-live: about $13.55 a month (instead of $48)

| Item | Monthly | Mandatory? | Why |
|---|---|---|---|
| Render Starter web service (0.5 CPU, 512 MB) | $7.00 | Yes | Never sleeps (free sleeps after 15 min and takes about a minute to wake). Serves the screens and the API (`deploy/Dockerfile`). |
| Render PostgreSQL Basic-256mb (0.1 CPU, 256 MB) | $6.00 | Yes | No expiry, backups, point-in-time recovery |
| Database storage, 1 GB | $0.30 | Yes | Grows in steps when needed |
| Render disk, 1 GB (uploads) | $0.25 | Yes | Staff photos and receipt pictures survive restarts |
| Cloudflare free plan, proxied | $0 | Yes | Airtel users reach Cloudflare, not Render's refused addresses. Replaces the $20 Vercel Pro relay. |
| Brevo free (300 emails a day) | $0 | Yes | Sign-in codes, reset links |
| **Total** | **about $13.55** | | |

Proof needed first, at no cost: the Airtel test through Cloudflare on staging
(DOMAIN-AND-DNS-GUIDE.md section 7). If Airtel still refuses, keep Vercel Pro
for production instead (+$20, about $33.55 total).

### Limits of the cheaper choices

| Choice | Limit | Upgrade when |
|---|---|---|
| Basic-256mb database (0.1 CPU) | Long reports over many months are slower; 3-day recovery window | Reports feel slow or memory is high: Basic-1gb, +$13 |
| Starter server (512 MB, one worker) | Today about 140 MB used; load tests showed one worker is enough for one restaurant | Memory above about 400 MB, or a second branch: Standard, +$18 |
| No Vercel | Updating the screens restarts the server (a pause of a few seconds with the disk); deploy outside trading hours | Never needed for one restaurant |
| Cloudflare proxy | Must stay DNS-only until Render's certificate is issued; SSL must be Full (strict); bot challenges off | Not applicable |
| Hobby workspace | One person on the account; 3-day recovery | Another person needs access, or 7-day recovery: Pro workspace, +$25 |
| Brevo free | 300 emails a day | Customer emails: from about $9 |

Also keep the in-app backup exports (Settings > Backups, then download the file) at least weekly,
because 3 days of point-in-time recovery is short for a business.

## Verified prices

### Render (render.com/pricing, fetched 3 Dec 2026)

| Item | Plan | Price | Notes |
|---|---|---|---|
| Workspace | Hobby | $0 | paid services allowed; point-in-time recovery 3 days |
| Workspace | Pro | $25 | 7 days point-in-time recovery; team features |
| Web service | Free | $0 | 512 MB, sleeps when idle, outbound SMTP ports blocked (observed on staging) |
| Web service | Starter | $7 | 0.5 CPU, 512 MB |
| Web service | Standard | $25 | 1 CPU, 2 GB |
| Web service | Pro | $85 | 2 CPU, 4 GB |
| PostgreSQL | Free | $0 | 256 MB, expires; never for real data |
| PostgreSQL | 0.1c-256mb | $6 | under 1 CPU, 256 MB |
| PostgreSQL | 0.5c-1g | $19 | under 1 CPU, 1 GB |
| PostgreSQL | 1c-2g | $40 | 1 CPU, 2 GB |
| PostgreSQL | 1c-4g | $55 | 1 CPU, 4 GB |
| PostgreSQL | 2c-4g | $75 | 2 CPU, 4 GB |
| PostgreSQL | 2c-8g | $100 | 2 CPU, 8 GB |
| Database storage | | $0.30 per GB | billed on what is provisioned |
| Persistent disk | | $0.25 per GB | uploads; `render.yaml` asks for 1 GB |
| Read replicas, high availability | | available on every workspace tier | each replica or standby is another database instance on the bill |

Hobby workspace limits that matter here: one team seat, 5 GB of bandwidth a month ($0.15 per GB over), 500 build minutes, 7 days of logs. Render's page describes Hobby as for individuals and prototypes but states no commercial-use ban; a Pro workspace ($25) gives more seats, 7 days of recovery and longer logs.

### Vercel

- Hobby: free, but Vercel's terms say: "You shall only use the Services under a Hobby plan for your personal or non-commercial use." A restaurant's till is commercial use.
- Pro: $20 per developer seat per month, includes the usage a single restaurant needs.

### Email (Brevo)

- Free plan: 300 emails a day. Sign-in codes, reset links and alerts for 15 to 30 staff are well under that. A daily limit reached in an incident would stop codes, so watch it (MONITORING-AND-ALERTING-GUIDE.md).
- Paid plans start around $9 a month for 5,000 emails (check on Brevo's pricing page; not fetched).

### Domain

A `.co.zm` or `.zm` name from a ZICTA-accredited registrar, or a `.com`. Price not checked: ask two registrars. DNS can stay at the registrar or move to Cloudflare's free plan.

## Recommended starting set-up

Two options, both deliberately small.

### Option A: as built (Vercel for screens, Render for API and database)

| Item | Monthly |
|---|---|
| Vercel Pro, 1 seat | $20 |
| Render Starter web service | $7 |
| Render 0.5c-1g PostgreSQL | $19 |
| Database storage 5 GB | $1.50 |
| Render disk 1 GB | about $0.25 |
| Brevo free | $0 |
| **Total** | **about $48** |

### Option B: one Render service serves both screens and API (superseded by "Low-cost production" above)

The API already serves the built screens when `frontend/dist` is present (`app/main.py`), as it does on the restaurant PC. On one address the sign-in can use the HttpOnly cookie instead of a bearer token, and there is no Vercel bill.

| Item | Monthly |
|---|---|
| Render Starter web service | $7 |
| Render 0.5c-1g PostgreSQL | $19 |
| Database storage 5 GB | $1.50 |
| Render disk 1 GB | about $0.25 |
| Brevo free | $0 |
| **Total** | **about $28** |

What needs doing first: the Render build must also build the screens (Node is needed in the build; check Render's Python environment or use a Docker build), and a staging run on one address. This is a small change but it is a change to the deployment: owners to approve.

Add **$25 for a Render Pro workspace** if the owners want 7 days of point-in-time recovery instead of 3. For a restaurant that closes its books monthly, 7 days is the safer choice: an error noticed on Monday after a long weekend is still recoverable.

## Why these sizes

- **Web service, Starter (0.5 CPU, 512 MB).** One worker used about 220 MB of memory in the load tests and the heaviest screens finish in under half a second on a full year of trade (PERFORMANCE-TEST-REPORT.md). Move to Standard (1 CPU, 2 GB, two workers) when the triggers below are hit.
- **Database, 0.5c-1g.** A year of one restaurant's trade at 400 orders a day is about 150,000 orders: roughly 1 GB on disk with indexes (the 1,000,000-order test database is 6.9 GB). 1 GB of memory keeps the recent months in cache. 0.1c-256mb would work for the first months but would start reading from disk for reports.
- **No read replica or HA standby at the start.** The tills keep selling cash when the database is unreachable, and point-in-time recovery covers loss. HA doubles the database bill; it becomes worth it with several branches.

## Growth levels and their triggers

| Level | Situation | Set-up | Monthly (Option B) | Move up when |
|---|---|---|---|---|
| 1 | one restaurant, up to about 25 staff | Starter web + 0.5c-1g database | about $28 (+$25 Pro workspace) | p95 of till requests over 500 ms at lunch for a week; web memory over 400 MB; database CPU over 70 % at peak |
| 2 | one busy restaurant or 2 to 3 branches | Standard web (2 workers) + 1c-4g database | about $82 | database over 3 GB of data or cache hit ratio under 99 %; more than 60 people working at once |
| 3 | 4 to 10 branches | Pro web or two Standard instances + 2c-4g database with HA | about $250 to $350 | analytics slowing the tills (then add a read replica for analytics); a branch-level outage cost higher than the HA bill |
| 4 | 10+ branches | separate reporting database, background job worker, object storage for uploads | to be designed | |

Multi-branch operation is not built yet: there is no branch column on sales, stock or the books. Level 2 and above need that work first (FUTURE-GROWTH-ROADMAP.md).

## Costs outside hosting

- Receipt printers, tills, tablets, a UPS for the router and counter computer, a backup 4G router: see INFRASTRUCTURE-REQUIREMENTS.md.
- Lenco transaction fees: from Lenco's agreement, not checked.
- Developer support and maintenance: by agreement.
