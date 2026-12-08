# Sign-in and security guide

Version 1.35.0. The first half explains how signing in is protected in plain words, for owners, managers and staff. The second half is the technical reference for IT and developers.

---

## Part 1: in plain words

### Signing in

1. Type your email and password. You do not choose a role: the system knows your role from your account and opens your screens.
2. If your account uses two-step sign-in, a six-digit code is emailed to you. Type it in, or paste it. The screen shows how long the code still works (5 minutes).
3. If the email has not come, check Spam, then press "Send a new code". Only the newest code works. You can ask for a new code once a minute, three times in 15 minutes.

Nobody at The Green Buffet will ever ask you for your password or a code. Not an owner, not IT. If someone asks, say no and tell an owner.

### Forgot your password

1. On the sign-in page press **Forgot your password?** and type your registered email.
2. The next page always says the same thing ("If the email address is registered and eligible for recovery, you will receive a secure password reset link"), so nobody can use it to find out who works here.
3. The link works once, for 5 minutes. Requesting another one replaces it. You can ask again after a minute.
4. The link opens a page that asks only for your new password (twice); never the one you forgot. Every device is signed out and you get an email saying your password was reset.
5. A link only goes to a **confirmed** address of an active account. If you cannot open that mailbox any more, ask an owner (see below).

### A temporary password from an owner

The first time you sign in with it, you must choose your own before anything else opens. "Sign out" is the only way back from that page.

### Changing your email address

**Profile > Security > Email address > Change email address.** Type the new address twice and your password. A code goes to the new address and one to your current address (if it is confirmed). Each code has its own timer and Resend button. Your address changes only when both codes are right; Cancel stops the change. Both addresses are then told, and your other devices are signed out.

**Lost access to your old mailbox?** Ask an owner. They check who you are (in person, or on a call they started), then replace the address under Team > the person > Security. The new address must still be confirmed by you before any code or reset link goes to it. An owner's own address can only be replaced with the other owner's approval.

### Authenticator apps (retired in 1.36.0)

Two-step sign-in uses codes sent by email. Accounts that used an authenticator app move to email codes by themselves at their next sign-in, if their email is confirmed; until then the app still works, so nobody is locked out. Recovery codes keep working.

### Who must use two-step sign-in

Owners and IT always must. The owners can add more roles (for example managers and accountants) under **Profile > Security > Sign-in policy for everyone**. Saving the policy needs the owner's password again, and the other owners are told.

### "Trust this device"

On your own phone or computer you can tick **Trust this device (up to 7 days)** when you type the code. For those days that device asks only for your password, not the code.

- It is never offered to owners or IT.
- It is off unless you tick it. Do not tick it on a shared till computer.
- It stops working when it expires, when you change your password, when you press "not me" in a sign-in email, or when you remove it under **Profile > Security > Trusted devices**.
- If there were wrong passwords on your account in the last 15 minutes, the code is asked for anyway.

### Emails about sign-ins

You get an email when:

- your account signs in from a device it has not used before. The email says the device, browser, time (Lusaka time), network address and roughly where that is, and has a "This was not me" link;
- your account signs in right after three or more wrong passwords;
- your account is locked after five wrong passwords;
- you turned on "Email me every time my account is signed in to" under **Profile > Notifications** (off unless you turn it on).

**"This was not me"** signs out every device on your account at once, removes every trusted device, and emails you a link to set a new password. The link in the email works once, for 48 hours, and asks you to press a button first (so an email scanner opening the link does nothing).

### What the owners are told

The owners are not emailed about every ordinary sign-in. By default they hear about:

- a locked account, a suspicious sign-in (right password after several wrong ones) and every "not me" report, for any account;
- a new device on an owner, IT, manager or accountant account.

An owner can change this to "only incidents" or "a new device on any account" in the sign-in policy. Owners never receive anyone else's sign-in codes.

### Too many tries

- Five wrong passwords or codes on one account in 15 minutes lock that account for 15 minutes. A password reset unlocks it straight away.
- 25 failed sign-ins from one network address in 15 minutes (across all accounts) pause sign-in from that address for 15 minutes. The restaurant's own server computer is not held back.
- Password reset links: each works once, for 5 minutes; three per account per hour.
- The screen always says "Email or password is incorrect", whether or not the email exists, so it cannot be used to find out who works here.

### Offline

When the server cannot be reached at all, the till can be opened with an offline pass and PIN on a device IT has set up, for cash sales only. A wrong password, a stopped account or an expired sign-in never opens offline mode: only "no answer from the server" does.

---

## Part 2: technical reference

### Inspection: what already existed and what changed

| Area | Before 1.34.0 | 1.34.0 |
|---|---|---|
| Password hashing | argon2, 10+ characters, common-password list | kept |
| Email codes | 6 digits, HMAC with the server secret, 5 min, 5 tries, single use, new code cancels old, 60 s gap | check is now atomic (row locked `FOR UPDATE`); resend cap counts only unused codes; reset links capped at 3 per hour |
| Authenticator app and recovery codes | existed | kept |
| Account lockout | 5 failures in 15 min (DB table) | kept; now emails the owners |
| Per-address limit | memory only, per process | 25 failures per address in 15 min from the `login_attempts` table, plus per-minute route limits counted in the shared `rate_counts` table |
| Timing | unknown email answered faster | a stand-in argon2 hash is checked so the time is the same |
| New device | in-app notice | email with device, time, address and a one-time "not me" link; owner email by policy |
| Suspicious sign-in | none | right password after 3+ failures in 15 min: high security event, email to the person and owners |
| 2FA policy | owners and IT only | owners choose more roles (`security.two_step_roles`) |
| Trusted devices | none | `trusted_devices` table, opt-in, never owners/IT, up to 7 days |
| Email transport | SMTP or file | adds Brevo's HTTPS API (`EMAIL_MODE=brevo`), branded HTML part, sandbox test inbox |
| Search engines | not addressed | `noindex` meta, `X-Robots-Tag` on API and site, `robots.txt` |

### Configuration

| Variable | Purpose |
|---|---|
| `EMAIL_MODE` | `off`, `smtp`, `brevo`, or `file` (file only in development and test) |
| `BREVO_API_KEY` | Brevo transactional API key. Set in Render, never committed. |
| `EMAIL_FROM`, `EMAIL_FROM_NAME` | a sender address verified in Brevo |
| `EMAIL_TEST_MODE` | `true` sends every email to `EMAIL_TEST_RECIPIENT`, with the subject `[SANDBOX TEST for <real address>]` and a header naming the account, role and event |
| `EMAIL_TEST_RECIPIENT` | the one test inbox, e.g. `alichishimba4@gmail.com` |
| `SYSTEM_LIVE` | `true` on the hosted test system makes it a working system: nothing is switched off, changes stay, test accounts keep the passwords people give them, and no made-up trade is added |
| `DEMO_TWO_STEP` | `email` makes every made-up demo account use emailed codes (demo and staging only) |
| `TWO_STEP_PAUSED` | `true` switches the second step off for everyone on the hosted test system until codes can be delivered (a paid sending domain). Set-ups are kept. Refused in production |

Safety: with `ENVIRONMENT=production` the server refuses to start if `EMAIL_TEST_MODE` or `EMAIL_TEST_RECIPIENT` is set, and the code that reads the recipient returns nothing in production in any case. The test inbox is a delivery override only: it is not an account and cannot sign in. In a sandbox it does receive every account's codes and reset links (that is its purpose), which is exactly why production refuses it.

Why Brevo and not Gmail SMTP on staging: Render's free instances block outbound SMTP ports 25, 465 and 587. Brevo's API is plain HTTPS on port 443.

### Owner policy (Settings table)

| Key | Values | Default |
|---|---|---|
| `security.two_step_roles` | comma list; `owner` and `it` are always added | `owner,it` |
| `security.trust_days` | 0 to 7; 0 revokes every trusted device | 7 |
| `security.owner_alerts` | `incidents`, `privileged`, `all` | `privileged` |

Endpoints: `GET /auth/policy` (owner, IT), `PUT /auth/policy` (owner, with password).

### Trusted devices

- `POST /auth/login/code` with `trust: true` returns `trust_token` (32 random bytes) and `trust_until`. Only its SHA-256 is stored.
- The browser keeps it in `localStorage` under `gb-trust:<email>` and sends it as `device_trust` on the next `POST /auth/login`. The password is always checked first.
- It counts only if: not revoked, not expired, the account's `token_version` is unchanged (a password change, reset or "not me" bumps it), the same device type and browser family, trust still allowed for the role, and no failed sign-ins on the account in the last 15 minutes.
- `GET /auth/trusted`, `POST /auth/trusted/{id}/revoke`, `POST /auth/trusted/revoke-all`. Revoked rows are kept for history.

### "Not me"

`POST /auth/not-me` with the token from the email (purpose `not_me`, 48 h, bound to the account's token version so it works once). Ends every session, bumps `token_version`, sets `must_change_password`, records a high security event, tells the owners and emails a reset link.

### Security events (IT Security Centre)

New kinds: `suspicious_sign_in` (high), `network_locked` (high), `not_me` (high), `policy_changed` (medium). Existing: `failed_sign_in` (low), `sign_in_locked` (high), `rate_limited` (medium). Severities: info, low, medium, high, critical.

### Where the sign-in is kept

- **App and API on one address** (the counter computer, which serves the app itself; or any hosted set-up behind one domain): the server puts the sign-in in a cookie named `gb_session` that is `HttpOnly` (no script on the page can read it), `SameSite=Strict` (never sent from another site), `Path=/api/`, and `Secure` over https. The page keeps only the word `cookie` in storage, to remember it is signed in. Every request from the app carries the header `X-GB-Cookie: 1`; the cookie is ignored without it, and another site cannot add that header (the browser asks the server first, and CORS refuses unknown sites). Signing out clears the cookie; a password change replaces it.
- **App and API on two addresses** (the free staging set-up: Vercel for the app, Render for the API): browsers do not send cookies across two sites, so the app gets a bearer token as before. The strict Content Security Policy (no inline or third-party scripts) is the protection there. Giving staging one domain (for example `app.` and `api.` under one name you own) would let it use the cookie too.
- Scripts and tests that sign in without the header get a bearer token, as before.
- The kitchen board's live connection uses the same cookie, and is now closed for a signed-out device or after a password change, like any other request.

### The visitor's network address

- `CLIENT_IP_HEADER` names the one header a proxy in front of the server sets to the visitor's real address. On Render this is `cf-connecting-ip`, which Cloudflare overwrites on every request. `X-Forwarded-For` is not used: its first entry is whatever the visitor typed. Before 1.34.1 the hosted server took that first entry, so a visitor could make up their address and slip past the per-address limit, or claim to be the server computer.
- With no header set (the counter computer) the connection's own address is used, and only a real connection from the server computer counts as "the server computer itself".
- IT can check what the server sees under `GET /api/v1/it/connection`.

### Approximate location

Sign-in emails say roughly where the address is, without sending it to any outside service: "the restaurant's own network" for local addresses, otherwise the country (and the town where the proxy provides it) from the proxy's own headers (`cf-ipcountry`, `cf-ipcity`). With no trusted proxy, or when the proxy says nothing, the email says the location is not known. It is approximate: a mobile network can place a phone in another town.

### Load behaviour (1.35.0)

- Password checks (argon2, 64 MB and about 0.15 s each) run at most two at a time per server process (`PASSWORD_CHECKS_AT_ONCE`). A burst of sign-ins queues for a fraction of a second each instead of using more memory than a small server has.
- The rate-limit and emergency-control checks run on worker threads, never on the event loop. Before 1.35.0 a burst of sign-ins could freeze the server (SECURITY-AUDIT.md SEC-01).

### Email delivery (1.36.0)

| State | Meaning | Set by |
|---|---|---|
| queued | being sent | the server |
| accepted | Brevo took it and gave a message id | Brevo's 201 answer |
| delivered | Brevo reports it reached the receiving server | Brevo's events (IT, Email, Check delivery) |
| bounced / blocked / spam / invalid / deferred | what Brevo reports | Brevo's events |
| failed | not sent; with a failure category | the server |
| skipped | email is off on this server | the server |

- `email_messages` keeps who, why, delivery state, Brevo message id, correlation id (also sent as `X-Correlation-ID`), failure category, attempts and last check. Never the body, a code, a link or the key.
- A network failure or a Brevo 5xx is tried once more. Refusals are categorised: `provider_auth`, `sender_not_valid`, `rate_limited`, `account_limit`, `provider_rejected`, `provider_error`, `network`.
- Codes are never in the subject (subjects are kept in Brevo's logs).
- `EMAIL_TEST_MODE` + `EMAIL_TEST_RECIPIENT` (never in production) redirect only made-up addresses (`EMAIL_TEST_DOMAINS`, default `greenbuffet.zm,example.com,example.org,test`, and demo accounts). A real person's address is never redirected. A "confirmed" flag is not proof that a mailbox exists: the demo accounts are confirmed by the demo loader, not by a person.
- IT, Email: provider check (key and sender, sends nothing), delivery check, 7-day summary, per-message state and failure in words, and a test email (own confirmed address only, 3 in 10 minutes, no code or link).
- Root cause of the December 2026 missing emails: until 4 Dec the sender was a Gmail address, which Brevo rejected; reset requests were made for addresses that are not a confirmed account address. Sender is now `noreply@thegreenbuffet.com` (domain authenticated in Brevo).

### Known limitations

1. **Staging still uses a bearer token** (two sites, see above). The counter computer and any one-domain set-up use the HttpOnly cookie.
2. **Device recognition** is by device type and browser family from the user agent, so two people with the same phone model and browser look alike. It is a hint for alerts, not an identity.
3. **Real email delivery** needs a Brevo key and a verified sender on staging (set by the owner in Render). All automated tests use the file transport or a stand-in for Brevo.
4. **Dependencies (3 Dec 2026, re-checked for 1.35.0):** python-jose, ecdsa and rsa are gone: tokens use PyJWT 2.15.1 with HS256 fixed on decode and an expiry required. Vue is 3.5.45. `pip-audit` and `npm audit --omit=dev` report nothing. `npm audit` still lists moderate issues in build-only tools (the Vite development server's esbuild, minimatch, vue-template-compiler); none of them is shipped to the browser or run on the server.
