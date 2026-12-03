# User acceptance testing

Version 1.35.0. The tests the restaurant's own people run before go-live, on the hosted test system with the real menu and real equipment. Each test has an expected result; the tester writes Pass or Fail, the date and their name. A Fail goes to the developer with the screen, the time and the reference number if one was shown.

UAT has **not been run**. Automated tests (FINAL-TEST-REPORT.md) cover the server's rules; UAT covers what only the restaurant can judge: the real counter, the real printers and network, and whether the screens make sense to the people using them.

## Who

| Role | Tester (fill in) |
|---|---|
| Owner 1, Owner 2 | |
| Manager | |
| Cashier (two people, one new to the system) | |
| Kitchen | |
| Accountant | |
| IT | |

## Cashier

| # | Test | Expected | Result |
|---|---|---|---|
| C1 | Open a till with a K500 float | till open; float recorded | |
| C2 | Sell 3 different items for cash, K200 tendered | correct change; receipt prints on the counter printer; kitchen board shows the ticket within 2 seconds | |
| C3 | Card sale on each card machine, type the slip's approval code | recorded per machine; the same code again is refused | |
| C4 | Split: half cash, half card | order paid once; both payments listed | |
| C5 | Hold an order, start another, come back and change the first | both correct | |
| C6 | Discount above the limit | asks for a manager; manager approves on the same till | |
| C7 | Refund request | cannot be approved by the same cashier or by IT; manager approves; amount cannot exceed what was paid | |
| C8 | Press "take payment" twice quickly on a slow connection | paid once | |
| C9 | Unplug the internet; sell 3 cash orders; plug it back in | sales kept on the till, receipts print, sent automatically, appear in the day's takings once each | |
| C10 | Close the till with a blind count K20 short | variance shown to the manager, explanation required | |
| C11 | Stamp card by phone number | stamp added; reward offered at the right count | |

## Kitchen

| # | Test | Expected | Result |
|---|---|---|---|
| K1 | Tickets from C2 | in order; timer running | |
| K2 | Start, ready, served | moves along; undo works | |
| K3 | Kitchen tablet loses Wi-Fi for a minute | board catches up within 10 seconds of reconnecting | |
| K4 | Temperature log out of range | corrective action required | |

## Manager

| # | Test | Expected | Result |
|---|---|---|---|
| M1 | Stock count of 5 items | levels updated; variance recorded | |
| M2 | Purchase, receive, pay | stock up; supplier owed then paid; books posted | |
| M3 | Shopping list, share to WhatsApp | list readable on the phone | |
| M4 | End of day | all tills closed, takings match the counts | |
| M5 | Correct a cashier's clocking | needs someone other than the person; original kept | |

## Accountant

| # | Test | Expected | Result |
|---|---|---|---|
| A1 | Trial balance after the day's tests | balances; figures match the sales and purchases made | |
| A2 | Manual journal entry | needs approval by someone else; reversal works | |
| A3 | Bank statement CSV from the business's real bank format | imports; matches proposed; second person approves | |
| A4 | Payroll run for two people, with the accountant's rates | figures checked by hand agree | |
| A5 | Month end with an accounting task open | refused until the task is fixed | |

## Owners

| # | Test | Expected | Result |
|---|---|---|---|
| O1 | Dashboard and Business analytics after the day's tests | figures match the sales made; missing data shows "Not available" | |
| O2 | Owner approval needing both owners | one asks, the other approves; neither alone | |
| O3 | Sign in from a new phone | email arrives within 2 minutes with device, time and approximate location | |
| O4 | "This was not me" from that email | all devices signed out; reset email arrives | |
| O5 | Forgotten password | link arrives, works once, within 5 minutes | |
| O6 | Change the sign-in policy | asks for the password; other owner is told | |

## IT

| # | Test | Expected | Result |
|---|---|---|---|
| I1 | Integrity check | all green | |
| I2 | Read-only mode on, a cashier tries to sell, off again | refused with a clear message; works after | |
| I3 | Register a new till for offline; owner approves | listed under Offline devices | |
| I4 | Restore last night's backup into a test database | counts and trial balance match | |
| I5 | Roll back the API to the previous deploy and forward again | screens keep working; no data lost | |

## Devices and network (on site)

| # | Test | Expected | Result |
|---|---|---|---|
| D1 | Each till: install the app, print a receipt over USB | prints; falls back to the print window if USB is refused | |
| D2 | Each staff phone: install from the Install page | opens full screen | |
| D3 | Main internet off, backup 4G on | card sales continue; nothing lost | |
| D4 | Power off the router for 5 minutes during a sale | offline cash sale completes; sends later | |
| D5 | Response time from the counter: 10 times `/api/v1/health` | median under 400 ms | |

## Sign-off

UAT passes when every test passes, or each Fail has a fix verified or a written, owner-accepted workaround.

Owner 1: ____________ Date ______   Owner 2: ____________ Date ______
