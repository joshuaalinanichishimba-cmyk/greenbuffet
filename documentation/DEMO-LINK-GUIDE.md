# The private demo link

## In short

A link you share, such as `https://pos.thegreenbuffet.com/demo#<key>`, shows the made-up demo accounts
(owner, manager, cashier and so on). Whoever has the link taps a role and is in, with no password. Anyone
without the link sees nothing: the normal sign-in page shows no accounts. Real people's accounts,
including yours, are never on the list.

## Switching it on (Render)

1. Make a key of at least 24 random characters. In PowerShell:
   `-join ((48..57)+(65..90)+(97..122) | Get-Random -Count 32 | ForEach-Object {[char]$_})`
2. Render → greenbuffet-staging-api → Environment → add `DEMO_LINK_KEY` with that key → Save.
3. The link is `https://pos.thegreenbuffet.com/demo#` followed by the key. Share it only with people who
   should see the demo.

To change who has access, change the key: the old link stops working at once. To switch the demo off,
delete `DEMO_LINK_KEY`. Production refuses to start with it.

## What a demo account can and cannot do

Can: everything its role can see, and the day-to-day work: till, orders, kitchen, stock, spending,
reports, analytics, with the made-up data.

Cannot (refused by the server, not only hidden): add or change accounts, set or change passwords,
change or confirm email addresses, owner approvals, security and business settings, IT controls and
test emails, payment set-up. So nobody with the link can reach a real account or send email from the
restaurant's domain.

## Which accounts are listed

Only accounts that are all three: made by the demo, seed or starter scripts; on a made-up email domain
(`EMAIL_TEST_DOMAINS`, e.g. greenbuffet.zm); never confirmed by email. Anyone added on the Team screen,
and any script account whose address was changed to a real one and confirmed, is never listed.

## Technical

`app/services/demo.py` (rules, refused paths, wrong-key limit of 10 per 10 minutes per address),
`POST /auth/demo/accounts` and `POST /auth/demo/sign-in` in `app/api/v1/auth.py`, the refusal in
`core/permissions.current_user`, two-step not asked of demo accounts in `services/accounts.two_step_required`,
`DemoView.vue`, the strip in `AppShell.vue`. Tests: `tests/test_demo_link.py` (5),
`tests/browser/demo_link.py` (8 checks), both against a second test server on port 18001.
