# 1.49.0 — Quick sign-in, trusted devices, screen lock and "Confirm it's you"

Applies to **management accounts only**: owner, manager, accountant, business analyst (`analyst`) and IT.
Cashier and kitchen sign-in, PIN tills, the 5-minute idle sign-out for those roles and offline sign-in are unchanged.

## In plain words

| What | How it works now |
|---|---|
| Quick sign-in | "Sign in with fingerprint, Face ID or device PIN" on the sign-in page. A management account that set it up signs in with no email code. The device checks the person; Green Buffet only receives a signed confirmation (WebAuthn passkey, user verification required). No fingerprint or face data is ever sent or stored. |
| Trust this device | After password + emailed code, the person may tick "Trust this device for N days" (not pre-ticked). N is set by the owners: Off, 1, 7, 14 or 30 days (default 30). On that device the password is still needed, but no code. Never offered on an approved shared till. |
| Screen lock | Idle management screens lock instead of signing out: owner, manager, accountant, analyst 15 min; IT 10 min (owners can change 2–30). A warning "Are you still working?" appears one minute before. Work stays open behind the lock. Unlock with quick sign-in or the password. After 12 h idle the session ends. All open tabs lock, unlock and sign out together. |
| Confirm it's you | Sensitive changes need a check from the last 5 minutes (owners can set 1–15): roles and permissions, role changes on a person, the management sign-in settings, owner approvals, backups, high-risk/critical IT repairs, removing a quick sign-in. A trusted-device sign-in never counts as that check. The dialog offers quick sign-in, or password + emailed code. |
| Security emails | Sent to the person's confirmed email when a quick sign-in is added or removed and when a device is trusted. |
| Help | `/help/sign-in`: plain explanation, steps for iPhone/iPad, Android, Windows and Mac, and common questions. Linked from the sign-in page, lock screen, profile and the prompt. |

## Where it lives

- Policy and limits: `backend/app/services/accounts.py` (`MANAGEMENT_*`, `trust_days`, `lock_minutes_for`, `fresh_minutes`).
- Sign-in, trust, confirm, unlock, settings endpoints: `backend/app/api/v1/auth.py`
  (`_signed_in`, `_trusted`, `set_trust_cookie`, `/auth/confirm/*`, `/auth/unlock/*`, `/auth/policy/management`, `/auth/trusted/{id}/rename`).
- Passkeys: `backend/app/api/v1/passkeys.py` (`own_options`, `verify_own`, rename, no email code for management).
- Idle lock and step-up enforcement: `backend/app/core/permissions.py` (`current_user`, `require_fresh`, `check_fresh`, `FRESH_SCOPES`).
- Protected endpoints: `admin.update_role`, `admin.patch_user` (role changes), `owner.approve_request`, `it.run_repair` (high/critical), `backups.take_backup`, `passkeys.remove_mine`, `auth.set_management_policy`.
- IT diagnostics: `GET /it/auth` (counts only), shown under IT → Performance.
- Database: migration `d5e7f9a1b3c5` adds `trusted_devices.name`, `trusted_devices.role_id`, `user_sessions.strong_at` (additive, `IF NOT EXISTS`).
- Frontend: `views/LoginView.vue`, `components/LockScreen.vue`, `components/auth/ConfirmIdentity.vue`, `LockWarning.vue`, `QuickSignInPrompt.vue`, `SignInMethods.vue`, `views/ProfileView.vue` (Security), `views/SignInHelpView.vue`, `services/confirm.ts`, `services/presence.ts`, `services/api.ts` (428 `confirm_identity` → dialog → one retry).

## Security rules kept

- The remembered-device secret is random, stored only as a SHA-256 hash, and on the live system (one address) is an HttpOnly, Secure, SameSite=Strict cookie scoped to `/api/v1/auth`; the page never sees it. Across two addresses (staging) it falls back to the page's storage.
- Trust is per account, per browser, and ends when: the owners' limit shortens (applies at once to existing devices), the password changes or is reset (token version), the email changes, the role changes, the account is suspended, or the person removes it.
- Passkey challenges are single-use and tied to the account; only the account's own passkeys unlock or confirm; counters are checked.
- IT can view the settings and counts but only owners change them; IT gets no new access to owner accounts. Dual-owner approvals are unchanged (approving still needs the second owner, and now also a fresh check).
- No TOTP/authenticator apps, no paid providers, no new hosting.

## Testing — what was and was not done

- Automated: `backend/tests/test_auth_convenience_149.py` (18 tests) against the disposable test database, with a software passkey (`SoftPasskey`) that emulates a device authenticator; plus the full backend suite (see the release report).
- Browser: headless Chromium (Playwright) on the test server: sign-in page wording, the trust option and device name, help page, management settings, and the "Confirm that it is you" dialog completed with password and emailed code, after which the change saved.
- **Not done:** no testing on physical phones, fingerprint readers, Face ID or Windows Hello, and no testing by real staff. Passkey behaviour on real devices is expected from the WebAuthn standard but has not been observed here.
- Not applicable: the "payments" confirmation scope exists, but Lenco settings are environment-only, so there is no payment-settings screen to protect yet.
