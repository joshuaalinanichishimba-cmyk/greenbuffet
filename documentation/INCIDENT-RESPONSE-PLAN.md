# Incident response plan

Version 1.35.0. What to do when something goes wrong, who does it, and in what order. For the step-by-step technical recovery see EMERGENCY-RECOVERY.md and DISASTER-RECOVERY-PLAN.md.

## In plain words

1. Keep serving customers. Cash and paper tickets always work; the till also sells cash offline (OFFLINE-OPERATIONS-GUIDE.md).
2. Tell the person on duty for IT, and one owner.
3. Write down the time and what you saw. Take a photo of the screen.
4. Do not delete anything, restart the database or "try things" on the live system. Fixes go through IT.

## Roles

| Role | Who (fill in before go-live) | Does |
|---|---|---|
| Incident lead | IT administrator on duty | decides severity, coordinates, keeps the timeline |
| Business lead | an owner | talks to staff and customers, approves money decisions and outside notices |
| Technical support | developer (Altiora Technologies) | diagnoses and fixes code or hosting |
| Provider contacts | Render, Vercel, Brevo, Lenco support pages | outages on their side |

Keep this table, with phone numbers, printed at the counter and in the owners' safe.

## Severity

| Level | Meaning | Examples | Respond within |
|---|---|---|---|
| SEV-1 | Trading stopped or money/data at risk | API down in trading hours; payments recorded wrongly; suspected break-in; database lost | 15 minutes |
| SEV-2 | Trading continues with a workaround | email codes not arriving; kitchen board not updating; one till offline; reports wrong | 1 hour |
| SEV-3 | Inconvenience | a slow report; a display fault; one person cannot sign in | next working day |

## Steps for any incident

1. **Detect.** From staff, the IT workspace (Health, Integrity, Error log, Security centre), the health check monitor, or provider emails.
2. **Record.** IT > Incidents > new incident: time, severity, what is affected. The system keeps the record and its history.
3. **Contain.** The smallest step that stops harm: suspend an account, switch a feature off under IT > Emergency controls, roll back a deploy (RELEASE-AND-ROLLBACK-GUIDE.md), put the till on cash.
4. **Diagnose.** Error log (reference numbers match the request id in Render's logs), `/api/v1/health`, Render logs and metrics, IT > Integrity.
5. **Fix.** Code fixes go through the normal release path with tests. Data fixes only through IT > Repairs (each verified) or a reviewed script against a restored copy first, never by hand on the live database.
6. **Verify.** Re-run the integrity checks; compare the day's takings with the till counts.
7. **Close and review.** Within five working days: what happened, why, what changed so it does not repeat. Add to the issues register in PRODUCTION-READINESS-REPORT.md.

## Playbooks

### The API does not answer

- Tills switch to offline cash selling by themselves after ten seconds.
- IT: Render dashboard > service > Events and Logs. If the last deploy is the cause, roll back. If the database is the cause, see below.
- On the free plan the service may be asleep: the first request takes up to a minute. Production must be on a paid plan (INFRASTRUCTURE-COST-PLAN.md).

### The database does not answer or is damaged

- The API answers 503 "The system cannot reach its database" and the tills go offline.
- Render dashboard > database > Events. Restore with point-in-time recovery into a new database, check it (BACKUP-AND-RESTORATION-GUIDE.md), then point the API at it. Do not restore over the live one.

### Suspected account break-in

- IT > Security centre: look for `suspicious_sign_in`, `not_me`, `sign_in_locked`, `network_locked`.
- Suspend the account; sign out all its devices; the person resets their password. If an owner or IT account: also check the audit log for changes to settings, prices, staff and refunds since the first suspicious event.
- If the attacker could have reached the database or a secret: SECRET-MANAGEMENT-GUIDE.md "If a secret leaks".

### Wrong money figures

- Do not edit records. IT > Integrity shows unbalanced journals, sales without a journal, payments not matching orders, and the ledger totals check.
- Corrections are made as new entries (reversals), never by changing history.

### Email codes not arriving

- People with an authenticator app or recovery codes can still sign in. An owner can switch a person to the authenticator app.
- IT > Email: last sends and errors. Brevo dashboard > Transactional > Logs: delivered, deferred, blocked.
- Common causes: Brevo key wrong or revoked, sender not verified, daily limit reached, Gmail placing it in Spam.

### Mobile money problem (once Lenco is live)

- Never mark a payment paid by hand because a customer shows a message. The server marks payments paid only from Lenco's confirmation.
- Pending payments older than the timeout are listed under Payments for a manager.

## Data breach duties

Zambia's Data Protection Act No. 3 of 2021 sets duties for anyone holding personal data, including notifying the Data Protection Commissioner of a breach. The deadlines and form must be confirmed with a lawyer before go-live; this plan does not state them. Personal data held: staff names, phone numbers, emails, NRC-style identifiers if entered, payroll; customer phone numbers for stamp cards and online orders.

## Contacts to fill in before go-live

- IT on duty: name, phone
- Owners: names, phones
- Developer: Altiora Technologies, phone, email
- Render support: dashboard > Help; status at status.render.com
- Vercel: vercel.com/help; status at vercel-status.com
- Brevo: help.brevo.com
- Internet provider: account number, phone
