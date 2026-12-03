# Infrastructure architecture

Version 1.35.0. Where each part runs, how they connect, and what happens when one fails. Costs: INFRASTRUCTURE-COST-PLAN.md. Steps: DEPLOYMENT-GUIDE.md.

## Today

| Set-up | Screens | API | Database | Status |
|---|---|---|---|---|
| Restaurant PC | served by the API on the counter computer | Windows service (`install-service.ps1`) | PostgreSQL on the same computer | the original set-up; scripts for backup, restore, update |
| Hosted test system (staging) | Vercel Hobby, `greenbuffet-staging.vercel.app` | Render free web service, Frankfurt | Render PostgreSQL | running 1.34.3; test accounts only; free plans sleep |
| Production | not created | not created | not created | waits for the owners' decision and accounts |

## Recommended production shape (Option B)

```
 Tills, phones, laptops (installed app; works offline for cash)
        |
        | https://app.<domain>   (screens and API on one address)
        v
 Cloudflare edge (Render's)  -- sets cf-connecting-ip, terminates TLS
        |
        v
 Render web service, Frankfurt, Starter (0.5 CPU, 512 MB)
   uvicorn, 1 worker; pre-deploy: python -m app.migrate (add-only)
   health check /api/v1/health (503 when the database is unreachable)
   1 GB disk at /var/data for uploads
        |
        | private network, same region
        v
 Render PostgreSQL 16, 0.5c-1g, no public access
   daily backups + point-in-time recovery (3 or 7 days)
        |
        | weekly logical export, encrypted, kept off Render
        v
 Owners' storage (two places: an external drive in the safe, and a cloud drive)

 Outbound from the API: Brevo (HTTPS 443) for email; Lenco (HTTPS) once approved.
```

Option A is the same with the screens on Vercel Pro at a second address and the API at `api.<domain>`. The tills then use a bearer token instead of the HttpOnly cookie.

## Network and region

- Frankfurt is Render's nearest region to Zambia. Round trip from Kitwe was not measured from here (this sandbox cannot reach Render). Measure it from the restaurant's connection before go-live: `curl -w '%{time_total}' https://<api>/api/v1/health` ten times. Expect roughly 150 to 250 ms; the till's own work on the server is 20 to 170 ms (PERFORMANCE-TEST-REPORT.md).
- The restaurant needs its internet to sell by card and mobile money and to see the kitchen board live. Cash sales continue offline. A second connection (4G router on another network) is the cheapest resilience (INFRASTRUCTURE-REQUIREMENTS.md).

## What fails, and what happens

| Failure | Effect | Recovery |
|---|---|---|
| Restaurant internet down | tills sell cash offline, kitchen tickets print at the till; card and mobile money stop | sales send themselves when it returns |
| API process crashes | Render restarts it; tills go offline for the gap | automatic |
| A bad deploy | the health check fails and Render keeps the old version; if it passes but misbehaves, roll back | RELEASE-AND-ROLLBACK-GUIDE.md |
| Database unreachable | API answers 503 quickly (10 s connect limit), tills go offline | Render recovers the instance, or restore |
| Database data lost or damaged | | point-in-time restore to a new database, check, switch (DISASTER-RECOVERY-PLAN.md) |
| A slow query | stopped after 30 s (`DB_STATEMENT_TIMEOUT_MS`), the screen says so; others are not held | fix the query |
| Render region outage | everything online stops; tills offline | wait, or restore the latest export to another region (hours) |
| Brevo down or key revoked | email codes stop; authenticator app and recovery codes still work | INCIDENT-RESPONSE-PLAN.md |

## Infrastructure as code

- `render.yaml`: the API, its disk, the database, health check, pre-deploy command and every environment variable (secrets marked `sync: false`). Plan names must be checked against Render's current list before applying.
- `frontend/vercel.json`: build, routing, security headers, caching (Option A).
- `.github/workflows/checks.yml`: tests and build on every push; Render deploys only when checks pass.
- `deploy/` (Dockerfile, docker-compose.yml, Caddyfile, backup.sh): a single-server Docker alternative.

Not in code: DNS records, provider accounts, alert rules, backup export schedule. They are listed in GO-LIVE-CHECKLIST.md.
