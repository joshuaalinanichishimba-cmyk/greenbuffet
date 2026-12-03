# Production data initialization

Version 1.35.0. How a new, empty production system is filled with the restaurant's real starting data, in order, with a check after each step. Nothing here uses test or made-up data.

## Rules

- Production starts from an empty database made by `python -m app.migrate` (tables, roles, permissions, settings, chart of accounts). It makes no owner and no sales.
- The made-up trade used on the hosted test system (`demo_data.py`) refuses to run outside demo and staging. Never copy the staging database to production.
- Every starting figure is entered through the screens (or the listed command), so it is audited and posted to the books like any other entry.
- Two people check each step: one enters, one checks against the paper source.

## Order

| # | Step | How | Who | Check |
|---|---|---|---|---|
| 1 | First owner | `BOOTSTRAP_OWNER_EMAIL` and `BOOTSTRAP_OWNER_PASSWORD` on Render for the first start (or `python -m app.reset_owner <email>` in a shell). Remove both settings after the first sign-in | Owner | owner signs in, changes the password, sets up two-step sign-in |
| 2 | Second owner | Team > add, role owner | Owner 1 | second owner signs in and sets up two-step sign-in; dual approvals now possible |
| 3 | Business settings | Settings: business name, TPIN, address, receipt footer, VAT switch, till variance limit, refund and discount limits, spending approval limit | Owners | print a test receipt |
| 4 | Sign-in policy | Profile > Security > Sign-in policy: roles that must use two-step sign-in; trust days; owner alerts | Owners | |
| 5 | Staff | Team > add each person with their own email (each account a separate identity), role, staff number, pay details for payroll | Manager, owner approves | each person signs in once and changes the temporary password |
| 6 | Menu | `python -m app.seed_menu --replace` loads the printed menu (`load-menu.ps1` on the PC); then adjust prices and photos on the Menu screen | Manager | compare every price with the printed menu |
| 7 | Ingredients and recipes | Stock > items: unit, pack size, reorder level; Menu > item > recipe | Manager, kitchen lead | sell one of each item on a test order in a quiet hour, check stock moves, then refund it |
| 8 | Opening stock | Stock > count, for every item, from a physical count on go-live morning | Manager + second person | the stock value report equals the counted value |
| 9 | Suppliers | Stock > suppliers | Manager | |
| 10 | Opening balances | Books > journal: one entry dated the day before go-live: cash on hand, bank, stock value, amounts owed to suppliers, owners' capital (balancing figure). Approved by a second person | Accountant + owner | trial balance balances; balance sheet matches the accountant's opening figures |
| 11 | Card machines | Settings > card machines | Manager | |
| 12 | Tills | each till: install, sign in, register for offline (owner approves), print a test receipt, prepare an offline pass | IT + owner | IT > Offline devices lists each till |
| 13 | Payroll settings | statutory rates from ZRA, NAPSA and NHIMA's current published figures, entered by the accountant; the system ships no rates as fact | Accountant | one payroll run checked by hand before the first real one |
| 14 | Email | IT > Email > send a test to each owner | IT | delivered, not in Spam |
| 15 | Mobile money | only after Lenco sandbox sign-off (LENCO-INTEGRATION-PLAN.md) | Owners | |

## Cut-over day

1. Before opening: steps 8 and 10 with the morning count and the bank balance.
2. First sale: a cashier sells, the kitchen sees it, the manager checks the dashboard.
3. End of day: close tills, compare counts, run IT > Integrity, take a manual backup export.
4. Keep paper records of the old system's last day for the accountant.

## Moving history from the restaurant PC

If the owners want past sales from the PC's database in production, do it as a separate, rehearsed step:

1. Back up the PC database (`backup.ps1`).
2. Restore it into a test database and run `python -m app.migrate` against that copy; check totals (sales, payments, refunds, stock, trial balance) against the PC's own reports.
3. Load the copy into the empty production database with `pg_restore` before step 1 above, then continue from step 3.
4. Run IT > Integrity and compare the trial balance.

This has not been rehearsed: it needs the PC's real backup, which was not used in this work.
