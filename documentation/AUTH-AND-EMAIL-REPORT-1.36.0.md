# Authentication, email delivery and commercial readiness: report for 1.36.0

8 December 2026. Branch `auth-commercial` (from `domain`, with the overnight
`fix/public-login-privacy-loading` merged in). Status words: **Verified** (a test or
a log proves it), **Built, awaiting staging** (code and tests pass, not yet live),
**Needs action** (someone has to do something), **Not done**.

## 1. Root cause of the email delivery failure (Verified, from Brevo's log and Render's log)

Two separate causes.

1. **Codes, until 4 December: the sender was a Gmail address.** `EMAIL_FROM` was
   `alichishimba4@gmail.com`. Brevo marked every one of those messages **Error**.
   A Gmail address cannot send through another provider. On 8 Dec at 02:19 the
   sender became `noreply@thegreenbuffet.com`; Brevo lists `thegreenbuffet.com` as
   **Authenticated** (DKIM, DMARC, branded `mail` subdomain), and messages since then
   show **Delivered** to the authorised test inbox.
2. **Password reset: no reset email ever reached Brevo.** Render's log shows the reset
   requests (8 Dec 02:26) answered 200 with no call to Brevo. A link only goes to a
   **confirmed** address of an **active** account, and the address typed was not one:
   every demo account uses a made-up `@greenbuffet.zm` address, and the attempts to
   move an account to a real Gmail address (01:54–02:25) were refused ("already has an
   account" / wrong password). The screen deliberately says the same thing either way,
   so it gave no clue.

Also found: **live sign-in codes were in email subjects** ("527772 is your Green Buffet
code"), so they were stored in Brevo's logs. Fixed.

The `@greenbuffet.zm` addresses are not real mailboxes. Their "Confirmed" status was set
by the demo loader (`DEMO_TWO_STEP=email`), not by a person; it is not proof of a mailbox.

## 2. Corrections implemented

| Area | What | Status |
|---|---|---|
| Email | Delivery states (queued, accepted, delivered, bounced, blocked, spam, deferred, failed, invalid, skipped); "delivered" only from Brevo events; message id, correlation id, failure category, attempts, last check | Built, awaiting staging |
| Email | One retry on network failure or Brevo 5xx; refusals categorised | Built, awaiting staging |
| Email | Codes only in the body, never the subject; `textContent` sent too | Built, awaiting staging |
| Email | Sandbox redirect only for made-up addresses (`EMAIL_TEST_DOMAINS`, demo accounts); real addresses never redirected; never in production | Built, awaiting staging |
| IT | Email page: provider check (key + sender, sends nothing), delivery check, 7-day summary by kind, state and failure in words per message; test email to own confirmed address, 3 in 10 min, no code/link, audited | Built, awaiting staging |
| Sign in | No role choice, no account list, no names, addresses or passwords; demo server only shows made-up accounts (folded), which the server also enforces | Built, awaiting staging |
| Sign in | Show/hide password, email format check, loading, connection and error states, help, footer | Built, awaiting staging |
| Forgot | Own page; then "Check your inbox" with masked address, resend with the server's wait, change address, back to sign in, troubleshooting; no countdown of a link that may not exist | Built, awaiting staging |
| Reset | Link checked first; new + confirm with show/hide, checklist, strength; expired/invalid/used handling; success screen; never asks for the forgotten password; emailed notice; sessions ended; open links cancelled; audited | Built, awaiting staging |
| Temporary password | Separate page that explains why; show/hide on every field; checklist; "Sign out" the only way back; dashboards blocked until done (router) | Built, awaiting staging |
| Normal password change | Emailed notice added (not for the first, required change) | Built, awaiting staging |
| Email change | Four steps; both addresses verified with separate codes, expiry, resend, wait, attempt limit; cancel; both addresses told; other sessions ended; reset links cancelled; audited | Built, awaiting staging |
| Lost mailbox | Owner-only replacement with identity note and reason; new address unconfirmed; sessions end; old address told; owner accounts need the other owner's approval; IT and managers refused | Built, awaiting staging |
| Authenticator app | No new setups (410); accounts on it move to email codes at next sign-in if their address is confirmed (secret kept unused, recovery codes still work), otherwise keep it (no lockout); start-up log counts how many still use it | Built, awaiting staging |
| Navigation | Back hidden on main menu screens; otherwise previous page or one level up; unsaved-change warnings (Settings, menu item editor, email change, reset, recovery); offline sign-in has a way back | Built, awaiting staging |
| Repository | `.vercel` link folder removed from version control | Built |

## 3. Files modified (main ones)

- Backend: `app/services/email.py` (delivery evidence, retry, categories, provider and delivery checks, redirect rule, code-free subjects), `app/models/access.py` (email log columns), `alembic/versions/9a4e2c7b1d63_email_delivery_evidence.py`, `app/migrate.py` (head), `app/core/config.py` (`EMAIL_TEST_DOMAINS`), `app/api/v1/auth.py` (forgot answer, reset and change notices, email change resend/cancel, authenticator retirement), `app/api/v1/team.py` (email recovery, two-step reset for email), `app/api/v1/it.py` (email diagnostics), `app/retire_authenticator.py`, `staging-start.sh`.
- Frontend: `views/LoginView.vue`, `views/ForgotPasswordView.vue` (new), `views/ResetPasswordView.vue`, `views/ChangePasswordView.vue`, `views/ProfileView.vue`, `views/ITView.vue`, `views/SettingsView.vue`, `views/OfflineUnlockView.vue`, `components/auth/{AuthLayout,PasswordInput,PasswordRules,EmailChange}.vue` (new), `components/AppShell.vue`, `components/ProductEditor.vue`, `services/unsaved.ts` (new), `services/icons.ts`, `router.ts`.
- Tests: `test_email_delivery.py` (new, 16), `test_account_recovery.py` (new, 4), `test_profiles.py` (authenticator tests rewritten), `test_email.py`, `test_signin_protection.py`, `test_migrations.py`, browser `password_reset.py`, `sign_in_code.py`, `everyday_ux.py`.

## 4. Database migrations

`9a4e2c7b1d63`: adds seven columns and one index to `email_messages`, all with defaults.
Nothing is changed or removed; the downgrade refuses. The staging database is on a paid
plan with 3-day point-in-time recovery, and this change cannot lose data.

## 5–9. Authentication, security, UI, navigation and email change

See section 2. Unchanged and still in force: argon2 hashing (2 at a time), 10-character
minimum with common-password, name and email checks, per-address and per-account sign-in
limits and lockouts, one-time codes stored as HMAC, 5-minute codes and links, 4 codes per
15 minutes, 3 reset links per hour, HttpOnly SameSite=Strict session cookie (no Domain),
session revocation, suspended accounts lose access, server-side role checks, two-owner
approval for sensitive owner actions.

## 10. Authenticator app retirement

Inspection: the staging database is private (correctly), so it could not be queried from
here. `python -m app.retire_authenticator` now runs at staging start-up and logs only the
counts of accounts still on the app. The migration is per account, at sign-in, and never
locks anyone out.

## 11. Performance

- The sign-in page no longer calls `/auth/roles` (one public request and a full account
  scan per visit removed), except on a demo server.
- Slow requests in the logs (1.4–1.7 s on `/auth/email/change/start`) are the deliberate
  password check (argon2) plus two calls to Brevo, on the free 0.1-CPU plan. Not
  weakened. The free server's first request after sleep (up to 16 s) remains until a paid
  plan.

## 12. Test results (all run here, 8 Dec)

| Suite | Result |
|---|---|
| Backend (pytest, isolated database) | **360 passed** |
| Browser: password reset | **26 checks passed** |
| Browser: sign-in code | **19 checks passed** |
| Browser: everyday use (incl. new Back rules) | **26 checks passed** |
| Browser: payments and stock | **25 checks passed** |
| Browser: offline day / extras | **18 / 8 checks passed** |
| Type check (vue-tsc), production build | Clean |
| npm audit (production) / pip-audit | No known vulnerabilities |
| Secret scan of tracked files | No secrets (one deliberate fake in a redaction test) |

Not run: tests against staging, and real delivery of the new messages (section 16).

## 13. GitHub

Branch `auth-commercial`: `61c2527` (merge), `b8cec20` (email), `6fb82e3` (screens and
authenticator), `9fbae38` (navigation, tests, docs). **Not pushed from here**: GitHub
refused this session (403, the Claude GitHub app is not installed for the account).
No pull request could be created for the same reason.

## 14–15. Render and Vercel

Not deployed yet (needs the push). Render staging deploys branch `analytics`; Vercel
staging deploys from `D:\The Green Buffet`. Steps are in the handover message.

## 16. Brevo delivery evidence

From Brevo's log (8 Dec): messages from `noreply@thegreenbuffet.com` to the authorised
test inbox show **Delivered** at 01:52 and 02:22. Earlier messages from the Gmail sender
show **Error**. Reset, verification, email-change and test emails from 1.36.0 still need
to be proved on staging (send them, then IT, Email, Check delivery).

## 17. Remaining issues

- The five screenshots referred to in the brief were not attached to the request; the
  work follows the written description.
- Staff need real mailboxes. Every demo account uses a made-up address; a real person's
  account needs their real address, confirmed by them.
- Two-step is still paused on staging (`TWO_STEP_PAUSED=true`). Remove it once the new
  emails are proved on staging.
- The custom domain (`staging.` / `pos.`) is not connected (DNS steps pending).
- Production does not exist yet (cost not approved).

## 18. Needs business owner approval

- Production hosting (about $13.55 a month in the low-cost design).
- Live Lenco (deferred; not touched).
- Which demo accounts to keep on staging once real staff accounts exist.

## 19. Rollback

- Code: deploy the previous branch (`analytics` at `a63b0d4`) again with the push script,
  then `npx vercel deploy --prod`.
- Database: nothing to undo; the new columns are unused by older code.
- Email: if delivery breaks, set `EMAIL_MODE=off` on Render (codes then fail closed and
  `TWO_STEP_PAUSED` keeps staging usable).

## 20. Commercial readiness

**Not yet commercially ready**, even though the screens now look and behave like a
commercial product. Before real use: production hosting and a domain, real staff accounts
with confirmed real mailboxes, proof on staging that every kind of email is delivered,
two-step switched back on, owner UAT, and the earlier go-live items (backups rehearsed,
monitoring, legal and accounting sign-off).
