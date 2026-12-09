# Staff sign-in without email — version 1.40.0

## In short

Cashiers and kitchen staff can now work without an email address. A manager creates them with a
username or staff number and hands over a one-time access code; they choose their own password and a
six-digit PIN. On a till an owner approved, they sign in with that PIN in two taps. Anyone whose role
allows it can also sign in with a passkey (their own phone's fingerprint, face or screen PIN). Owners,
managers, accountants, analysts and IT keep email and stronger sign-in: the server will not give them a
PIN, whatever a setting says. Screens lock themselves after a set time and unlock with the PIN; Switch
employee hands the till over without mixing up who sold what. Everything is enforced on the server and
recorded; nobody can see anyone's password or PIN. No paid service was added.

## 1. What existed before (audit)

| Area | Found | Used as |
|---|---|---|
| Sign-in | Email + password (argon2), emailed six-digit codes, trusted devices, session rows with token versions, HttpOnly cookie | Kept; extended to usernames, staff numbers, PIN and passkey sessions |
| Lock | Server-side lock: a locked session is refused (423) except unlock, logout, me, heartbeat; idle lock from Settings (`lock.after_minutes`) via the heartbeat | Kept; PIN unlock added; minutes limited to 1/2/5/10/15 |
| Switching | Lock screen "Switch person": signs out, keeps the till basket for its owner | Kept; renamed Switch employee |
| Devices | `offline_devices`: a P-256 key made in the browser as non-extractable, owner approval, revocation, challenge-and-signature proof | Reused as the approved-terminal identity for PIN sign-in |
| Offline | Signed offline passes, device-local PIN (PBKDF2) and device-local biometric unlock, cash-only scope | Unchanged |
| Recovery | Email reset link; owners give temporary passwords; owner email recovery with dual approval | Kept; access codes added for staff without email |
| Roles | Permission catalogue checked on every request (`requires`) | Basis of the new privileged-role rule |
| Security log | `security_events` with severity, account, address, review status; IT workspace view | New event kinds with plain names |
| Authenticator app | Retired in 1.36.0 | Not reintroduced |
| Gap | Email required on every account; no server-checked PIN; no passkeys; no per-role sign-in rules | Built in this version |

## 2. How it works now

**Privileged roles.** A role holding any permission that approves money, pay, journals or periods,
changes settings, accounts, roles, security or IT controls, or reads the books, payroll, HR or analytics
is privileged (`services/authpolicy.PRIVILEGED_PERMISSIONS`). By default: Owner, Manager, Accountant,
Business analyst, IT. Privileged accounts must have an email, never use a PIN, and keep email recovery. A
role that gains such a permission is refused while any of its members has no email, and its members'
PINs are cleared.

**Sign-in methods.**

| Role | Password | Staff PIN (approved till) | Passkey | Email |
|---|---|---|---|---|
| Owner | always (+ emailed code) | never | allowed | required |
| IT administrator | always | never | allowed | required |
| Accountant, Business analyst, Manager | always | never | allowed | required |
| Cashier, Kitchen staff | always | allowed | allowed | optional |

Owners can narrow PIN and passkey roles (`PUT /staff-auth/policy`) but cannot give a PIN to a privileged
role or switch passwords off. Failure limit 3..10, screen lock 1/2/5/10/15 minutes.

**PIN sign-in.** The till asks for a one-time challenge (`/auth/till/challenge`, 2 minutes, stored and
single-use), signs `gb-till|<device>|<challenge>` with its non-extractable key, and sends it with the
account and PIN to `/auth/pin/login`. The server checks, in order: address not locked out; device
approved, PIN sign-in on, not paused; challenge unused and signature valid; account active, role allowed,
PIN set, on the till's list if it has one; PIN not locked; then the PIN. A wrong PIN and an unknown name
get the same answer and take the same time. Five wrong PINs lock for 15 minutes, the next five for an
hour, the third lock switches the PIN off until a manager resets it; 20 wrong PINs on one till in 15
minutes pause that till; the existing per-address limit applies too. All counts are on the server.

**PIN storage.** Argon2id of HMAC-SHA256(pepper, user id + PIN). The pepper is `PIN_PEPPER`, or derived
from `JWT_SECRET` with HKDF, so a copy of the database alone cannot be used to try every PIN. Never
logged, never returned.

**Passkeys.** py_webauthn 3.0.1 (Duo). Registration needs the password again, requires a resident key and
user verification, excludes existing credentials. Sign-in sends no account name (discoverable
credentials), requires user verification, checks origin and relying-party id, refuses a used or expired
challenge and a signature counter that goes backwards. Only the public key, counter and a name are
stored. Relying party: `WEBAUTHN_RP_ID` or the host of `APP_URL`; origins: `WEBAUTHN_ORIGINS` or the
origin of `APP_URL`.

**Access codes.** Ten characters from an unambiguous alphabet, shown once, stored as a peppered hash,
valid 24 hours, single-use; a new code cancels the old; five wrong tries kill it; the per-name limit
applies. Using one sets the password (and PIN), ends every session and signs the person in. Managers
(hr.manage) issue codes and PIN resets for everyday roles only; owners (staff.manage) for every account
except an owner; an owner's recovery stays the email link or the owner procedure.

**Help requests.** `/auth/help` records "I cannot sign in", tells managers if a real account matches,
and answers the same for any name (no enumeration), at most 10 per address per hour.

## 3. Files

New: `backend/app/services/authpolicy.py`, `services/staffcreds.py`, `api/v1/staffauth.py`,
`api/v1/passkeys.py`, `models/staffauth.py`, `alembic/versions/b7f3a1c9e2d4_staff_sign_in_without_email.py`,
`tests/test_staff_auth.py`, `tests/browser/staff_sign_in.py`; `frontend/src/services/staffAuth.ts`,
`components/auth/PinPad.vue`, `components/auth/SignInMethods.vue`, `views/ActivateView.vue`,
`views/StaffSignInView.vue`; `documentation/STAFF-SIGN-IN-GUIDE.md`, this report.

Changed: `api/v1/auth.py` (sign-in by username or staff number, per-account failure key, session method,
`/auth/me` reports it), `api/v1/admin.py` (create and edit without email, manager limits, role rule),
`api/v1/it.py` (event names), `core/permissions.py` (PIN unlock allowed while locked), `core/config.py`
(`PIN_PEPPER`, `WEBAUTHN_RP_ID`, `WEBAUTHN_ORIGINS`), `core/schema_update.py` (email made optional, unique
lower-case indexes), `models/access.py`, `models/offline.py`, `schemas/access.py`, `services/accounts.py`,
`services/email.py` (no email: no message, never a crash), `requirements.txt`; frontend `LoginView`,
`LockScreen`, `ForgotPasswordView`, `UsersView`, `ProfileView`, `ITView`, `AppShell`, `router.ts`,
`api.ts` (401 from sign-in steps means wrong details), `offlineDevice.ts` (`proveTill`), `sw.js` (version).

## 4. Database

Additive only, applied by the application at start-up (`schema_update.synchronize_schema`) and recorded
as Alembic `b7f3a1c9e2d4`:
- `users`: `username`, `employee_no` (unique, plus unique lower-case indexes), `pin_hash`, `pin_set_at`,
  `pin_failed`, `pin_locked_until`, `pin_lock_count`; `email` DROP NOT NULL (loosens a rule, changes no value).
- `user_sessions`: `method`, `till_id`. `offline_devices`: `quick_login`, `staff_list`, `assigned`.
- New tables `passkey_credentials`, `auth_challenges`, `sign_in_help_requests`.

Run twice on the test database (3,740 accounts): first run added the columns, second run changed nothing;
account count unchanged. Migration tests pass on fresh and existing schemas. Downgrade refuses.

## 5. API

| Endpoint | Who | What |
|---|---|---|
| `POST /auth/login` | anyone | email, username or staff number + password |
| `POST /auth/till/status` | a device | what the sign-in page may offer (no people) |
| `POST /auth/till/challenge` | approved PIN till | one-time challenge |
| `POST /auth/till/staff` | approved till with list on, proved | names and roles of eligible staff |
| `POST /auth/pin/login` | approved till, proved | PIN sign-in |
| `POST /auth/pin/unlock` | own locked session on approved till | unlock with PIN |
| `POST /auth/pin`, `/auth/pin/remove` | self, password again | set, change, remove own PIN |
| `POST /auth/activate` | anyone with a code | choose password (and PIN) with an access code |
| `POST /auth/help` | anyone | ask a manager for help (same answer for all) |
| `POST /auth/passkeys/register/options`, `/auth/passkeys/register` | self, password again | add a passkey |
| `GET /auth/passkeys`, `POST /auth/passkeys/{id}/remove` | self | list, remove |
| `POST /auth/passkey/options`, `/auth/passkey/verify` | anyone | passkey sign-in |
| `GET /staff-auth/overview` | staff.manage, hr.manage, security.manage, offline.manage | methods per person, requests, tills, rules |
| `PUT /staff-auth/policy` | settings.edit | the rules, within fixed bounds |
| `POST /staff-auth/people/{id}/access-code`, `/pin/reset`, `/passkeys/remove` | staff.manage or hr.manage (everyday roles only) | recovery |
| `POST /staff-auth/requests/{id}/close` | staff.manage or hr.manage | close a help request |
| `PUT /staff-auth/tills/{id}` | offline.manage | PIN sign-in, staff list, named people |
| `POST /admin/users`, `PATCH /admin/users/{id}` | staff.manage; hr.manage for everyday roles | accounts with or without email |

## 6. Tests

Automated, all on the isolated test server and database:
- `tests/test_staff_auth.py`: 25 tests, one per scenario of the directive's table: cashier without email,
  right and wrong password, right PIN on an approved till, right PIN on an unapproved, not-switched-on
  or impersonated device, replayed till challenge, repeated wrong PINs (lock, refresh-proof, switch-off,
  password still works), unknown name equals wrong PIN, weak PINs refused, privileged roles never get a
  PIN and limits stay in bounds, suspended employee (PIN, password and open session) and revoked till,
  named-staff tills showing names only, switching employees, cashier refused owner endpoints, locked
  screen refused until the person's own PIN unlocks it, forgotten PIN help and reset, unauthorised
  recovery refused, passkey set-up needs the password and signs in, replayed passkey challenge, wrong
  origin and unverified user refused, copied (counter going backwards) and removed passkeys refused,
  managers removing a lost phone's passkeys, existing email accounts, overview never holding secrets.
  Passkeys are exercised with a software authenticator producing real attestation and ES256 signatures.
- Full backend suite: **404 passed, 0 failed** (11 min), which covers the POS, kitchen, payroll,
  accounting, offline, Lenco (test mode) and every earlier sign-in test.
- Browser (Chromium): new `staff_sign_in.py` 13 checks, including a real WebAuthn ceremony with Chrome's
  virtual authenticator; and the existing suites: sign_in_code 19, password_reset 26, everyday_ux 26,
  fast_reopen 9, offline_day 18, offline_extras 8, payments_and_stock 25, demo_link 8. Two suites timed
  out once on the first run against the very large test database and passed on the next run.
- `vue-tsc` and `vite build` clean. Migration tests pass.

Not yet done: tests on the restaurant's actual phones, tablets and counter computer, and supervised staff
acceptance (directive steps 10 and 11). Those need the devices and the staff.

## 7. Devices

Tested here: Chromium on Linux (desktop and phone-sized), PIN keypad by touch and keyboard, passkeys
via Chrome's WebAuthn virtual authenticator. Expected to work, to be confirmed on the devices:

| Device | PIN on approved till | Passkey |
|---|---|---|
| Windows Chrome / Edge (counter computer) | yes | Windows Hello, if set up |
| Android Chrome, installed app | yes | fingerprint or screen lock (Android 9+) |
| iPhone Safari, home-screen app | yes | Face ID / Touch ID (iOS 16+) |
| Tablets | yes | as their operating system allows |

The passkey button appears only where the browser supports passkeys; set-up only where the device has a
screen lock. Passkeys work only on the exact site they were made on: they do not work on Vercel preview
addresses, and when production gets its own address, staging and production keep separate passkeys.

## 8. Deployment

Branch `auth-staff-upgrade` on GitHub, from `analytics` at 7163db7. Staging deployment and the
results are reported in the conversation. Nothing to set in Render for it to work; optional settings:
`PIN_PEPPER` (a long random value, set once, never changed lightly), `WEBAUTHN_RP_ID` and
`WEBAUTHN_ORIGINS` (only if the app is served from more than one address).

**Important before production:** staging currently lives on `pos.thegreenbuffet.com`. Passkeys made
there belong to that name. When production takes that name, move staging to its own name (for example
`staging.thegreenbuffet.com`) first, so test passkeys never work on the real system.

## 9. Rollback

Code: revert the 1.40.0 commits on `analytics`, push, deploy Render and run `npx vercel deploy --prod`.
Database: nothing to undo. The added columns and tables are ignored by the older version; accounts made
without email cannot sign in on the older version (it requires an email) and should be given an email
first, or stay unused until 1.40.0 is back. PINs and passkeys simply stop being offered.

## 10. Limits and what is left

- A shared device's fingerprint or face proves who unlocked the device, not which employee is at the
  till. That is why shared tills use personal PINs, and passkeys are for devices one person uses. The
  page says so; the server cannot tell which device a passkey lives on.
- A six-digit PIN is weak on its own. It is accepted only together with an approved till that proves
  itself cryptographically, only for roles without sensitive powers, and with server-side limits.
- Offline: unchanged. A device that is cut off cannot learn of a revocation until it reconnects; offline
  passes expire (12 hours by default) and cover cash sales only.
- Rotating `JWT_SECRET` (with no `PIN_PEPPER`) switches every staff PIN off; managers reset them.
- To do with the restaurant: try it on the actual tills and phones, train staff with the guide, then
  decide on production.

## 11. Costs

None. No new service; the passkey library is open source and runs inside the existing server.
