# Secret management guide

Version 1.35.0. Who holds each secret, where it lives, how it is changed, and what to do if one leaks.

## In plain words

A secret is anything that lets someone act as the business: the database address with its password, the key that signs sign-ins, the email sending key, the payment provider's key. Secrets live in one place only: the hosting provider's settings page (Render), or the restaurant computer's `.env` file. They are never put in GitHub, in a chat, in an email, in a screenshot or in the app's screens. Only the owners type them. Developers and Claude never see them.

## The secrets

| Secret | What it unlocks | Where it lives | Who sets it | How to change it |
|---|---|---|---|---|
| `DATABASE_URL` | every record of the business | Render: made by Render from the database (`fromDatabase` in `render.yaml`); restaurant PC: `backend/.env` | Render automatically; on the PC, `setup.ps1` | Render: Database > Info > rotate password, then redeploy the API. PC: `fix-database.ps1` |
| `JWT_SECRET` | signs every sign-in; anyone holding it could make a sign-in for any account | Render: `generateValue: true` (random, made once); PC: `.env`, made by `setup.ps1` | Render / setup script | Change the value and redeploy. Every person is signed out and signs in again. No data is lost |
| `BREVO_API_KEY` | sends email as the business | Render environment (`sync: false`) | Owner, in the Render dashboard | Brevo > SMTP & API > API keys: create a new key, put it in Render, then delete the old key in Brevo |
| `SMTP_PASSWORD` | the Gmail App Password, if SMTP is used (restaurant PC) | `.env` via `email-setup.ps1` | Owner | Google Account > Security > App passwords: revoke, make a new one, run `email-setup.ps1` |
| `LENCO_API_TOKEN` | takes and checks mobile money payments | Render environment (`sync: false`); not set today | Owner, only after sandbox approval | Lenco dashboard: rotate, put the new one in Render, then revoke the old |
| Offline pass signing key | signs offline passes for tills | not stored: derived from `JWT_SECRET` (HKDF, `services/offline_pass.py`) | follows `JWT_SECRET` | changes with `JWT_SECRET`. After a rotation, every till's offline pass stops verifying: each cashier prepares a new pass while online, before the next outage |
| Owner passwords, 2FA codes, recovery codes | the accounts themselves | argon2 hashes in the database; codes as HMAC | each person | Profile > Security |
| Render, Vercel, GitHub, Brevo, domain registrar logins | the hosting itself | the owners' password manager | owners | each provider's security page; turn on two-step sign-in on every one |

## Rules the code enforces

- `ENVIRONMENT=staging` or `production` refuses to start with the default or a short `JWT_SECRET`, with `*` or `http://` in `CORS_ORIGINS`, with test sign-in passwords switched on, with `EMAIL_TEST_MODE` or `EMAIL_TEST_RECIPIENT` set, or with a database whose name starts `greenbuffet_test_` (`Settings._safe_for_environment`, tests in `test_critical.py`).
- The email log never stores codes or links. Reset tokens are blanked in the access log, and reset links carry the token after `#`, so it never reaches a server log.
- Unhandled errors return a reference number, never a stack trace or a setting.
- `/api/v1/it/email` shows whether a key is set, never the key.
- The front end is built with only `VITE_API_BASE_URL`; no secret is ever in the browser bundle (checked: `grep` of `frontend/dist` for every secret name finds nothing).

## Rules for people

1. Paste a secret only into the provider's own settings page. Never into chat, email, WhatsApp, a ticket or a document.
2. Two-step sign-in on Render, Vercel, GitHub, Brevo and the domain registrar, for every owner.
3. When someone leaves: suspend them in the system, and remove them from Render, Vercel, GitHub and Brevo the same day. Suspending in the system does not touch those consoles.
4. Rotate `JWT_SECRET` and the Brevo key once a year, and at once after any suspected leak.
5. Keep a written list (without the values) of which secret is in which provider, in the owners' safe.

## If a secret leaks

| Leaked | First hour |
|---|---|
| `DATABASE_URL` | Rotate the database password in Render and redeploy. Check Render's database logs for unknown connections. Treat as a data incident (INCIDENT-RESPONSE-PLAN.md) |
| `JWT_SECRET` | Change it and redeploy: all sign-ins end and all offline passes stop working (cashiers prepare new ones while online). Rotate during quiet hours, with the internet up. Check IT > Security for sign-ins in the last days |
| `BREVO_API_KEY` | Delete the key in Brevo, make a new one. Check Brevo's logs for mail the business did not send |
| `LENCO_API_TOKEN` | Revoke it in Lenco at once. Compare Lenco's transaction list with Payments |
| A provider login | Change the password, sign out all sessions there, check its audit log |

## What is not yet done

- No secret manager beyond Render's environment and the PC's `.env`. For one restaurant that is proportionate. A shared vault (1Password Business or similar) is worth it when there is more than one IT person.
- Rotation is manual. There is no reminder in the app.
