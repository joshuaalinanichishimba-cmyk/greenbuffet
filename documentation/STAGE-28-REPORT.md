# Stage 28: running the restaurant

Version 1.28.0. Five new areas, plus till handover, four new reports and an
owner security card. Waste was already recorded through Inventory (stock
adjustment, kind "waste", posted to 5100 Wasted stock), so it was not built
again.

## Spending (Money → Spending)

Rent, gas, repairs, cleaning, marketing: money going out that is not stock or
pay. Whoever paid records it with the date, what it was spent on, where the
money came from, who was paid, the receipt number and a photo of the receipt.

- **Up to K1,000** goes straight into the books: the cost account up, the
  safe, bank or mobile money line down.
- **Over K1,000** waits. Someone else who may approve (manager, accountant,
  owner) approves or turns it down with a reason. **Nobody approves their
  own.** Approvers get a notice.
- The limit is in Settings: `expenses.approval_over_ngwee`.
- The same receipt number from the same payee **cannot be claimed twice**.
- A mistake is **voided**, with a reason: a mirror entry dated today takes it
  back out. Nothing is deleted. The owners are told.
- Wages, cost of food, waste and depreciation cannot be recorded here; they
  have their own screens. Money from the till drawer is petty cash, recorded
  at the till as before.
- Who: managers and accountants record and approve; owners do everything.

## Month end (Money → Spending → Month end)

The last twelve months, each with income and costs, and whether it is open
or closed.

- A month can be closed once it has **ended**, with **no draft journals**,
  **no spending waiting** and **no tills still open** from that month. The
  screen lists exactly what is in the way.
- Once closed, **nothing can be written into it**. A hand-written entry or
  spending dated in it is refused with the reason. Anything the system
  records for that month by itself (a late offline sale, a refund of an old
  order) is dated today instead, and its description says why.
- **Only an owner can reopen** a month, with a reason of at least ten
  characters. The reason is kept and the other owner is told.
- Who closes: accountants and owners.

## Food safety (Today → Food safety; also on the kitchen board)

Built for the kitchen tablet.

- **Checklists.** Opening and Closing lists are set up to start with, ready
  to edit. Each item is ticked; one that could not be done stays unticked
  with the reason. Managers change the lists; changing a list never rewrites
  what was ticked before.
- **Temperatures.** Each fridge, freezer or hot-holding unit has a safe range
  (fridge 0 to 5 °C, freezer −25 to −18 °C, hot holding 63 °C and above, unless
  set otherwise). A reading outside the range must say **what was done about
  it**, and the managers are told at once. Readings are due every 4 hours
  (Settings: `safety.reading_every_hours`).
- **Use-by labels.** Food prepared ahead gets a label with how long it keeps.
  The list turns amber two hours before and red when it has passed. Food
  past its time **cannot be marked as used**, only thrown away.
- **Equipment.** Name, kind, place, serial number, safe range and next
  service. Anyone can report a fault, and can take the equipment out of
  service. A manager closes the fault with what was done.

The counter and kitchen staff record; managers set up and close faults.

## Rota (Today → Rota)

- Managers plan the week by person, day, start, end and station. Clashes for
  the same person are refused. **Copy last week** repeats a week, skipping
  anything that would clash.
- Everyone else sees **My rota**, only their own shifts, and gets a notice
  when one is added or removed.
- Once a shift has started, it shows **On time**, **Late, by how many
  minutes** (more than 10 minutes after the start), **Did not clock in**, or
  **On leave**, straight from clocking and approved leave. It is what the
  clock says, not a judgement.
- A shift that has started cannot be removed: it stays as the record.
- The week shows the hours planned for each person.

## Till handover (Till → Hand over)

Changing cashier mid-day without emptying the drawer:

1. The cashier leaving counts the drawer and types the total.
2. The cashier arriving types **their own** email and password on the same
   screen.
3. The first till closes on that count, exactly like a normal close, so any
   shortage belongs to the person leaving. The second opens with that count
   as its float. Orders not yet paid move across with the drawer.

If the count is out by more than the limit, it asks why first, and **nothing
changes** until it has an answer. The cashier then signs out for the next one.

## Reports (Sales analytics → Downloads)

Each one downloads as PDF, Excel or CSV:

| Report | What it shows |
|---|---|
| Discounts given | Every discount: when, order, who gave it, reason, who approved it; totals per person |
| Spending | Every spending record with status and approver; totals by category |
| Temperature log | Every reading, in range or not, and what was done: what an inspector asks for |
| Checklists done | Each checklist, who did it, what was not done and why |

## Owner's dashboard

Two new cards:

- **Security this week.** Two-step sign-in for owners and IT, wrong
  passwords by account, new sign-ins, suspended accounts, security events
  and incidents. Warnings at the top, for example that test sign-in mode is
  still on.
- **Food safety today.** Checklists done, temperatures due or out of range,
  food past use-by, and open faults.

## Smaller changes

- `scripts\status.ps1` now shows the **version** answering (1.28.0) and
  warns if it is not the one installed. The health check reports it too.
- New notice types, each switchable under Profile: spending, food safety,
  month end, rota.

## Not in this stage

- Bank reconciliation (matching the bank statement line by line).
- Overtime and corrections to clock-in records.
- Dual approval for owner actions other than spending.

They are listed for a later stage.

## Tests

| Suite | Result |
|---|---|
| `tests/test_operations.py` (18): spending posts or waits by the limit; no approving your own; turning down needs a reason; the same receipt refused twice; voiding mirrors the entry; spending rules; month close refuses the current month, locks a closed month against journals and spending, only an owner reopens; checklist items ticked or explained; temperatures in range, out of range with action, faults and fixing, equipment without a range not read; use-by labels; rota clashes, times, who sees what, copying a week; till handover with wrong password, own account, short count changing nothing, then success with orders moved; the four reports; the security summary | 18 passed |
| All earlier suites | 115 passed |
| `probe_customer_security.py` | 29 passed |
| Browser walk-through: spending over the limit, approved by someone else; month end; fridge reading out of range on a phone; checklist; use-by label; rota; till handover; owner cards | 10 / 10 |
| Screen sweep: 63 screens × phone and desktop × light and dark | 252 / 252 clean |

Fixed along the way: a temperature typed into the number box broke the Food
safety screen, because the box hands back a number rather than text; the
spending filter bar shared a class name with the progress bars and collapsed.
