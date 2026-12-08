# Deployment guide

Version 1.35.0. Which deployment to use and where its steps are. Nothing here creates, buys or deploys anything by itself; each step that does is done by an owner or with an owner's approval.

| Deployment | Use it for | Steps |
|---|---|---|
| Restaurant PC (Windows) | today's counter computer; the fallback if the internet is down for days | `scripts/setup.ps1`, then `install-service.ps1`, `schedule-backup.ps1`. Updates: `update.ps1` (backs up first). See TECHNICAL-HANDOVER.md |
| Render + Vercel (Option A) or Render alone (Option B) | the hosted system | CLOUD-DEPLOYMENT-GUIDE.md, with the plan sizes from INFRASTRUCTURE-COST-PLAN.md |
| Single server with Docker | a rented virtual server | `deploy/DEPLOY.md` |

## The hosted system, in order

1. **Decide** Option A or B and the plan sizes (INFRASTRUCTURE-COST-PLAN.md). Owners approve the monthly bill.
2. **Accounts** in the business's name, with two-step sign-in: GitHub, Render, (Vercel), Brevo, the domain registrar. Owners hold the passwords (SECRET-MANAGEMENT-GUIDE.md).
3. **Domain.** Buy it. Records: `app` (and `api` for Option A) as CNAME to the Render/Vercel names those dashboards give. Let Render/Vercel issue the certificates.
4. **Email.** Brevo: verify a sender on the business's domain (SPF, DKIM and DMARC records at the registrar; Brevo shows the exact values). A Gmail sender works for testing but lands in Spam more often.
5. **Render Blueprint** from `render.yaml`. Before approving: check plan names against the dashboard, set `CORS_ORIGINS` and `APP_URL` to the exact `https://app.<domain>`, `EMAIL_MODE=brevo`, paste `BREVO_API_KEY` and `EMAIL_FROM`. Never set `EMAIL_TEST_MODE`, `EMAIL_TEST_RECIPIENT` or `SYSTEM_LIVE` in production.
6. **First owner:** Render shell, `python -m app.reset_owner <owner email>` prints a one-time link, not a password (CLOUD-DEPLOYMENT-GUIDE.md section 3).
7. **Screens.** Option A: Vercel project from `frontend/`, `VITE_API_BASE_URL=https://api.<domain>/api/v1`. Option B: the Render build also runs `npm ci && npm run build` in `frontend/`.
8. **Checks before anyone uses it:** GO-LIVE-CHECKLIST.md, section "Hosting".
9. **Load the real data:** PRODUCTION-DATA-INITIALIZATION.md.
10. **Backups:** confirm point-in-time recovery is on; schedule the weekly off-site export; do one restore test and record it (BACKUP-AND-RESTORATION-GUIDE.md).

## The hosted test system (staging) today

- Render service `greenbuffet-staging-api-mzae` (free plan, Frankfurt), Vercel `greenbuffet-staging.vercel.app`.
- Deployed by the developer from the `analytics` branch: `scripts\push-to-github.ps1 -Branch analytics`, then a Render deploy, then `npx vercel deploy --prod` from `D:\The Green Buffet`. The server address (`VITE_API_BASE_URL=/api/v1`, relayed to Render by `frontend/vercel.json`) is saved in the Vercel project, never typed into the command. Since 1.35.3 a build with no address, or one pointing at localhost, stops with "The screens were NOT built" instead of going live broken.
- Render does not always deploy by itself on push; start a manual deploy from the dashboard.
- It sends every email to one test inbox, marked `[SANDBOX TEST for ...]`.

## Domain

Addresses on thegreenbuffet.com (staging now, pos and api once production exists) are set up as described in `DOMAIN-AND-DNS-GUIDE.md`.
