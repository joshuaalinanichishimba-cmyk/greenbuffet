# Authentication, owner access and server connectivity — version 1.41.0

Branch `fix/connection-and-owner-access` (from `analytics` at 1.40.0, 7b3da6c). 10 December 2026.
This report contains no passwords, PINs, codes, links with codes, keys or connection strings.

## 1. Summary in plain words

- **"No connection to the server" had one cause inside the system and one outside it.**
  - **Inside:** when the free hosted server woke up, it spent about **2 minutes** running eight separate start-up commands before it began answering. Every phone that tried during that time waited and then said the server could not be reached. The server now starts as one program. On the hosted free plan it answered about 47 s after starting and says plainly "The server is starting" until its start-up work is done (74 s).
  - **Outside:** at one of the times reported, no request from the restaurant's network reached the server at all. The same network also failed to reach Vercel (ECONNRESET). Software cannot fix that; the page now says so in words.
- **Owners are invited by email.**
  - The new owner receives a single-use link and chooses their own password; nobody else ever sees or sets it.
  - Opening the link confirms their address and turns on emailed sign-in codes.
  - The other owners are told when the invitation is used.
- **The sign-in page now tells people what is actually wrong.** The possible messages are: no internet on this device, server starting, server not answering yet, system temporarily unavailable, or cannot connect. A **Retry connection** button and automatic re-checks are included.
- **Owner accounts on the hosted system (section 15):**
  - The only real owner account (a Gmail address) has never been signed in to and still needs its password chosen.
  - `owner@greenbuffet.zm` is a **demo** account, not a real owner.
  - The second owner has no account yet.
- **Not yet done:** the new screens reach the public address only after the Vercel production deploy (section 16). **Production owner sign-in has not been tested.** It needs a supervised check by each owner.

## 2. Root cause of the connection messages (evidence)

| Finding | Evidence | Status |
|---|---|---|
| Wake-up took about 2 minutes before the first answer | Render events and logs: the instance started at 22:47:48 UTC and served its first request at 22:49:49 UTC. `staging-start.sh` ran 8 `python -m …` steps, each loading the whole app, before uvicorn. | Fixed: `app/boot.py` starts the server at once and runs the same steps on a background thread. Locally the server answered after 4.4 s and was ready after 4.9 s. |
| Requests during start-up just hung | Nothing was listening on the port | Fixed: while it is starting, every API call gets 503 `server_state: "starting"` with `Retry-After: 5`. Health returns `status: starting`. |
| At 22:36 UTC nothing reached Render | The free service did not even wake. The user's `npx vercel deploy` got ECONNRESET to vercel.com at the same time. | Outside the system (the local network or provider). Earlier, this network had blocked some sites, and Cloudflare WARP worked around that. |
| The phone still showed the old screens | The production frontend is 1.39. The 1.40 and 1.41 screens are on the preview only. | Needs the Vercel production deploy (section 16) |
| The old page said "cannot be reached" for every failure | `LoginView.explain()` lumped status 0 and every 5xx together | Fixed (section 9) |

## 3. Services checked

| Service | What was checked | Result |
|---|---|---|
| Render web service (free, 0.1 CPU, sleeps after 15 min) | Deploys, events, logs, health check path | Live. The cold start was the problem; fixed in 1.41.0. No plan change was made, and none is needed. |
| Render PostgreSQL (Basic, point-in-time recovery) | Status and restore window | Available. The database was not touched by this work, except by the normal non-destructive migration check at start-up (no schema change in 1.41.0). |
| Vercel (pos.thegreenbuffet.com) | Production and preview builds; `/api/*` relay to Render | Production is still 1.39. The preview builds pass. |
| Cloudflare | DNS for the domain | No change needed. Not the cause. |
| GitHub | Push, Actions | Push works. Actions do not start because of an account billing lock, so the same checks were run locally (section 12). |

## 4. Owner accounts

- **Not verifiable from here.** The hosted database is private and can't be queried from this workspace. No password was looked up, reset or retrieved.
- **The second owner's email address was not invented.** No owner account was created on the hosted system.
- **New in 1.41.0:** at every start the server writes a **sign-in report** to the Render log, with email addresses masked. For each owner it shows:
  - active or not;
  - email confirmed or not;
  - whether the owner has their own password or must choose one;
  - last sign-in;
  - who made the account;
  - how many passkeys the owner has;
  - recent wrong tries.
- After the deploy, this report is the evidence for whether `owner@greenbuffet.zm` and the second owner exist and are active (section 15 records what it showed).

## 5. Owner invitation and activation

- **Who can invite:**
  - Only an **owner** can create or re-invite an owner account (`admin.create_user`, `admin.resend_invite`).
  - IT and managers get 403.
  - There is no public registration.
- **No password is chosen for the owner:**
  - No temporary password is made, and none is shown to the inviting owner.
  - If a password is supplied when inviting an owner, the request is refused (422).
- **The emailed link:**
  - It goes to the owner's own address: `/activate#account=…&code=…`. The code is after `#`, so it never reaches a server log.
  - It is single use and expires after 24 hours.
  - It is stored only as a hash and is switched off after 5 wrong tries.
- **If email is not configured,** the invitation is refused with a clear message and no account is made (503). If sending fails, no account is made either (502).
- **On activation:**
  - The owner chooses their own password.
  - Their email is marked confirmed and emailed sign-in codes are switched on.
  - The audit log records "Owner account activated from the email invitation".
  - The other owners get a notice.
  - An owner is never given a PIN: a PIN sent at activation is refused.
- **Send invitation again** (Team page; only for an owner who has never signed in): makes a new link, and the earlier one stops working.

## 6. Owner sign-in methods

- Password plus an emailed code (from activation onward), or a passkey.
- Cashier PINs are refused for owners and every other privileged role, as in 1.40.0 (`authpolicy.privileged`).
- No authenticator-app (TOTP) code was reintroduced.

## 7. Staff sign-in methods

Unchanged from 1.40.0: email or username or staff number with a password, access codes, staff PINs on approved tills only, passkeys, the lock screen and Switch employee. All 25 staff sign-in tests and the 13 browser checks still pass.

## 8. Sign-in page

- The methods are unchanged (Staff PIN and Password tabs on approved tills, passkey, access code, Forgot password).
- New: a connection line above the form (`components/auth/ConnectionStatus.vue`). It shows only when something is wrong, and includes a Retry connection button.

## 9. Messages and when each is shown (only with evidence)

| What the device saw | Message |
|---|---|
| `navigator.onLine` false | This device has no internet connection. |
| Network error while online | Unable to connect to Green Buffet. Check this device’s internet, then try again. |
| 503 with `status`/`server_state` `starting` | The server is starting. This may take a moment. |
| 502/504 from the relay, or no answer within 20 s | The server is not answering yet. It may be starting; trying again automatically. |
| 503 for any other reason (start-up failed, database unavailable) | The system is temporarily unavailable. Please try again shortly. |
| 401 / 403 / 423 / 429 | The server's own message: wrong name or password, suspended, locked, too many tries, activation required, device not approved |

A server problem is never shown as a wrong password; the browser test checks this.

## 10. Retry, reconnection and duplicate requests

- **Automatic re-checks:** health is checked again after 3, 6, 12, 24 and then every 30 s. Only one check runs at a time.
- **Retry connection:** checks at once. A tap while a check is in flight asks again straight after it.
- **Coming back online** also triggers a check.
- **No duplicate sign-ins:** the sign-in button is disabled while a request is in flight. A double-click plus Enter sent **one** request in the browser test.
- **No frontend override:** sign-in succeeds only on the server's answer. The connection line never lets a sign-in through.

## 11. Offline use and app updates

- **Offline sales are not touched by updates.** They live in IndexedDB (`services/offline.ts`), and a service-worker update deletes only the old static file caches.
- **Updates wait for open sales:** `applyUpdate()` is refused while a sale is open.
- **Nothing clears app storage** or unregisters the app.
- **Version numbers:** the cache is `gb-1.41.0`, and the app version is 1.41.0 on both server and screens.

## 12. Tests run (isolated test database `greenbuffet_test_…` on loopback only)

| Suite | Result |
|---|---|
| Backend integration tests (whole suite, in two halves) | 410 passed, 1 skipped. The skip: the test database's IT role has no staff permission, so the IT-invites-owner case is covered by the role check instead. |
| New `test_connectivity_owner.py` | Start-up gate (starting, failed, ready); invitation end to end; PIN refused for an owner; single use; email confirmed and two-step on; audit entry with no code in it; password alone not enough afterwards; resend stops the old link; nobody can set an owner's password |
| Browser `connection_and_invite.py` | 14 checks: each message above, Retry, recovery, one request per double-click, invitation page filled in, code removed from the address bar, no PIN for owners. Run twice, both passed. |
| Browser `staff_sign_in.py`, `sign_in_code.py`, `password_reset.py`, `offline_day.py` | 13, 19, 26 and 18 checks passed |
| Customer security probe | 26 passed |
| Screens type check and build; security policy in the built page | Passed |
| Secrets scan (as in CI) | Nothing found |

**Changed tests:**
- Four existing tests made owners with a temporary password, which 1.41.0 forbids. They now activate those owners from the emailed invitation.
- One test (owners without two-step are blocked) first takes two-step off its invited owner, to stand for an older account.
- The event-loop guard lists the new start-up gate.

## 13. Files

- **Backend:**
  - new: `app/boot.py`, `app/core/readiness.py`;
  - changed: `main.py` (start-up gate), `api/v1/health.py`, `api/v1/admin.py` (invitation, resend), `api/v1/staffauth.py` (activation), `services/staffcreds.py` (emailed codes), `services/email.py` (`send_invite`), `services/ops.py` (version), `staging-start.sh`.
- **Screens:**
  - new: `services/connection.ts`, `components/auth/ConnectionStatus.vue`;
  - changed: `LoginView.vue`, `ActivateView.vue`, `UsersView.vue`, `services/api.ts`, `public/sw.js`.
- **Tests:** new `tests/test_connectivity_owner.py` and `tests/browser/connection_and_invite.py`. Changed: `test_profiles.py`, `test_email.py`, `test_money_flows.py`, `test_event_loop.py`.

## 14. Deployment and backup

- **Restore point:** Render point-in-time recovery on the hosted database. 1.41.0 makes **no schema change** (the migration head is still `b7f3a1c9e2d4`).
- **Hosted server:** the branch is pushed. `analytics` (the branch the hosted server deploys) is fast-forwarded to it, so the Render service deploys 1.41.0.
- **Public screens:** they stay at 1.39 until the production deploy (section 16). That needs your approval and is not done by me.
- **Constraints kept:**
  - no new paid services;
  - Lenco untouched and still off;
  - no default passwords, hidden accounts or bypasses.

## 15. Verified on the hosted system / not verified

Deploy `dep-dccug4ivcj2c739taa00` (commit 42c3fb3) went live at 23:47 UTC on 9 December. Render's log for that start:

- **Timing:**
  - The start-up work began at about 23:46:17.
  - The server was answering from 23:47:04, about 47 s in. Loading the program takes that long on the free plan's 0.1 CPU.
  - Start-up work finished at 23:47:31 ("Ready: start-up work took 73.6 s").
  - Before 1.41.0 the server gave no answer for about 2 minutes. Now it answers in under a minute and then says "starting" until it is ready.
  - On the free plan a wake-up still takes most of a minute. Only a paid instance that never sleeps removes that, and no plan was changed.
- **Owner accounts (as the server reported them, addresses masked):**
  - 3 owner accounts, all active.
  - **`a***@gmail.com`** ("Owner", made by the first-start bootstrap): email **not confirmed**, **must choose a new password**, **never signed in**. This is the only owner account not made by the demo script.
  - **`o***@greenbuffet.zm`**, Natasha Banda: made by the **demo** script; confirmed; signed in 8 Dec.
  - **`o***@greenbuffet.zm`**, Chanda Mwale: made by the **demo** script; confirmed; signed in 8 Dec.
  - Every active account has an email (0 without). By role: 1 accountant, 1 analyst, 2 cashiers, 1 IT, 2 kitchen, 1 manager, 3 owners.
- **What that means:**
  - **`owner@greenbuffet.zm` is not a real owner account on the hosted system.** The only `greenbuffet.zm` owner accounts were made by the demo script; they are the public demo accounts.
  - **The second real owner does not have an account yet.**
  - The real owner account (the Gmail one) has never been signed in to and still needs its password chosen. Its holder should use **Forgot password**, or the owners should agree how to set it up.

**Not verified:**
- production owner sign-in by a real owner;
- delivery of an invitation email from the hosted system (that depends on its email setup);
- the second owner's identity, which only the owners can confirm.

## 16. What the owners need to do

1. **Publish the new screens.** On a working connection (with WARP on, if the network blocks it), run `npx vercel deploy --prod` from the project folder. Or open Vercel, find the latest preview of `analytics`, and choose **Promote to Production**.
2. **Have each owner sign in** at pos.thegreenbuffet.com, with someone watching. Check that the emailed code arrives.
3. **If the second owner has no account yet,** the first owner opens Team, chooses Add someone with the **Owner** role and the second owner's real email address, and the second owner opens the link in that email.
