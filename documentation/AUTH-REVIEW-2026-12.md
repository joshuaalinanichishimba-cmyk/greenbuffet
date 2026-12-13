# Authentication, roles and activation review — December 2026 (release 1.47.0)

## Root causes

| Problem | Root cause | Evidence | Status |
|---|---|---|---|
| GitHub "Checks" failing (run 49169902564) | Not code. GitHub refused to start the jobs: annotation on every job reads "The job was not started because your account is locked due to a billing issue." Each job ran 0 steps in 1–2 s, which is why logs return BlobNotFound. | `gh api …/check-runs/151258030714/annotations` | Confirmed. Needs the account owner to clear the GitHub billing lock. |
| Recent commits not on Render | `render.yaml` has `autoDeployTrigger: checksPass`; with the checks unable to run, Render never deploys automatically. Deploys were started by hand (API). | render.yaml line 44; Render deploy list | Confirmed. |
| Cashier permission change demanded email (Judith Mbewe, Elizabeth Banda, Kelvin Siamachila) | `_apply_role` refused any change that made a role "privileged", and the privileged list is broad (it includes `menu.edit`, `analytics.view`, `discounts.approve`, …). Adding one of those to the cashier role triggered an email demand for everyone in it. 00df79c then removed the check entirely, which let email-free accounts receive any power, staff and payroll approval included. | Code history; regression test `test_original_cashier_permission_error_is_gone` | Fixed: only high-trust permissions (people, roles, security, settings, approving money/pay, closing periods, IT repair, posting/editing the books) need everyone holding the role to have a confirmed email, and the refusal names the permission and the people. Everything else saves. |
| Access-code activation 401s on 12–13 Dec | **Confirmed defect:** since 1.44.0 every person has a staff-record number (shown on their clocking card), but sign-in only looked up usernames and the account's own sign-in number. A staff-record number could also equal another person's sign-in number, so the code was checked against the wrong account (and wrong tries counted against that other person's code). **Contributing:** a typing slip (a 0/O/1/I/L, which codes never contain) or a too-short entry cost one of the five tries; after five, the real code was switched off and every later try failed with the same message; a weak password typed with the right code was refused only after the code was checked. | Failures begin after the 1.44.0 deploy (12 Dec 14:29 UTC); successes before. Regression tests fail on the old code and pass on the new. The individual production failures cannot be attributed one by one: the reason logging (28b4ff5) was never deployed before 1.47.0. | Defects fixed. Whether every December failure had this cause is **unconfirmed**; from 1.47.0 each refusal is logged with its reason and shown in "Why can't they sign in?". |
| Inconsistent management sign-in | PRIVILEGED was owner and IT only; manager, accountant and analyst could sign in by username and password without an email code. a1bc994–6159f66 fixed the password route, but an access code and a passkey still gave a full session without the email step. | Code review; tests | Fixed in 1.47.0. |

## Policy now enforced (server side)

| Role | Email | Password | Emailed code | Staff PIN |
|---|---|---|---|---|
| Owner, Manager, Accountant, Business analyst, IT | Required, own address | Yes | Mandatory; cannot be switched off (policy, API, custom roles, extra roles) | Never |
| Cashier, Kitchen | Optional | Yes | Optional (owner policy) | On approved tills |

- Password sign-in for these roles must use the registered email. Username or staff number is refused.
- Until the email is confirmed, the session can only finish setup: confirming the email, changing the password, profile and sign-out. Everything else returns 428.
- An access code (activation or reset) saves the new password, then requires the emailed code. It never opens a session by itself.
- A passkey stands in for the password, never for the email code.
- Trusted devices are never offered to these roles.
- They cannot be given as an extra role.

## Activation flow (1.47.0)

1. Typed name → every account it could mean: email; else username (with or without @), sign-in staff number, staff-record number.
2. The code decides which account: a code belongs to exactly one person. Wrong tries count only when the name means one account.
3. Codes are 10 characters from `ABCDEFGHJKMNPQRSTUVWXYZ23456789`. Anything else (wrong length, 0/O/1/I/L) is refused without spending a try.
4. If the password or PIN is not acceptable, the code is not spent.
5. The code is spent atomically: the row is locked, and of simultaneous submissions only one succeeds.
6. Secrets: codes are HMAC-SHA256 with a key derived from `PIN_PEPPER` (or `JWT_SECRET`) by HKDF. Both are fixed Render environment variables, so restarts and instances agree. There is a single web instance, and no preview environment uses this database.
7. New clashes are refused when names are saved. The staff-number generator skips any number already used as a username or sign-in number.

## Not verifiable from here

- Real Brevo delivery: tests use the file sink. Production refuses to start with email test mode on, and it is running, so test mode is off.
- Physical phones and the installed app: only browser tests were run.
- GitHub Actions: blocked by the billing lock. All equivalent checks were run in the sandbox instead.
