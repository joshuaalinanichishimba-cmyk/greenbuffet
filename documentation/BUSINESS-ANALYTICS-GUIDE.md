# Business analytics guide

**Version 1.28.2, 1 December 2026.** Branch `analytics` (local, built on `stage-28b`). Not pushed, not deployed.

This guide explains the Business analytics module so that it can be explained to the owners, a business analyst, a lecturer or another developer. Each part starts with the simple version and then gives the technical one.

---

## 1. What it is

**Simply.** Business analytics turns the restaurant's own records (sales at the till, the books, stock, the kitchen display, clocking, payroll, suppliers) into answers. How are we doing? What changed? Where is money earned and where is it lost? What needs attention? What might happen next? Every figure can be opened to show the records it was made from. Nothing on these screens changes a business record.

**Technically.** A read-only module inside the existing FastAPI and Vue application. It has no database of its own: the transactional tables are the source of truth. It adds four small tables of its own: targets, alert rules, alerts and personal layouts. Every figure is defined once, in `backend/app/services/analytics/metrics.py`. The rule for what counts as a sale and the money totals live in `figures.py`, and book figures reuse the same `_balances` function as the Profit and loss statement. Section queries run in a read-only transaction with a 20-second limit, so analytics can never change data or hold up the till.

## 2. Two kinds of figures, kept apart

**Simply.** The till and the books answer different questions, so they are not mixed.

- **Till figures** (sales, orders, discounts, refunds) come from orders and payments:
  - a sale counts once it is paid and not cancelled;
  - a refund counts on the day the money was given back;
  - mobile money or card still waiting for confirmation is not counted as sales and is shown on its own;
  - offline sales count once.
- **Money figures** (revenue, costs, profit, cash) come from the books, exactly as the statements do. Revenue there is without VAT, so it is lower than net sales at the till.
- **Revenue, profit and cash are different.** Buying stock is cash out but not a cost until the food is used. An unpaid supplier invoice is a cost not yet paid. Money the owners take out, and loan repayments, are never costs.

**Technically.**

- Completed sale: `Order.status == 'paid'` and `paid_at` inside the period (`figures.paid_orders`).
- Net sales: `sum(total) − refunds(non-failed, created in period) − pending non-refund payments on those orders`.
- Revenue: accounts 4000, 4100 and 4200 for the period.
- Gross profit: revenue − 5000 − 5100.
- Net profit: all income − all expense accounts. This is identical to `/books/profit-and-loss`, and a test checks it.
- The statement's gross profit also counts 4900 (cash over and short) as income. Analytics keeps 4900 out of sales revenue, so the two gross profits differ by exactly that account. This is also tested.
- Operating expenses: accounts 6100 to 6950. Payroll (6000, 6010), food cost (5000) and waste (5100) are reported on their own, so nothing is counted twice.
- Cash flow nets each journal entry across the real-money accounts, so a move from the drawer to the safe or to the bank is neither in nor out.

## 3. Periods and comparisons

**Simply.**

- All dates are the restaurant's day in Kitwe (Africa/Lusaka).
- "This month" on the 10th means the 1st to the 10th, compared with the 1st to the 10th of last month.
- A custom range is compared with the same number of days just before it, or with the same dates last year.

**Technically.**

- Code: `services/analytics/periods.py`.
- `resolve()` turns a preset into local dates.
- `comparison()` gives the matching period; month, quarter and year presets compare like with like on the calendar.
- Timestamps are compared with `[start 00:00+02:00, end+1 00:00+02:00)`; date columns are compared with the local dates.
- Custom ranges can be at most 800 days long.

## 4. The sections

| Section | What it answers | Needs |
|---|---|---|
| Executive overview | The headline figures, against the comparison and the targets | `analytics.view` (profit and money figures also need `analytics.finance`; payroll needs `analytics.people`) |
| Sales | Daily trend, hour × weekday heatmap, weekday and weekend, payment methods, categories, cashiers, till shifts, order types, cancellations | `analytics.view` |
| Profitability | Profit and loss, margins, food cost, break-even revenue, profit per order, waterfall, contribution by category | `analytics.finance` |
| Menu engineering | For every item: sold, revenue, ingredient cost, contribution, popularity, discount and refund rates, Star / Plowhorse / Puzzle / Dog, ingredient price rises | `analytics.view` |
| Stock and food cost | Stock value (books and store room), what recipes say was used against what was actually used, waste, counts, fast, slow and dead stock, days left, days at zero, purchase price trends, use-by labels | `analytics.view` |
| Expenses | By kind of spending, fixed and variable, against revenue and the comparison, monthly trend, recurring costs, waiting approvals, budget | `analytics.finance` |
| Money position | Profit (accrual) against cash flow (cash basis), money held, assets and debts, working capital, current ratio, unpaid supplier invoices, till and bank reconciliation differences, waiting payments, accounting recovery tasks | `analytics.finance` |
| People and payroll | Payroll and labour cost, rota against clocked hours, overtime, attendance, missed shifts, late starts, corrections, sales per labour hour, demand against staffing by hour, gross pay by department | `analytics.people` |
| Kitchen | Average, median and longest ticket time, share within the target, late items, load and ticket time by hour, by item, cancellation rate | `analytics.view` |
| Customers | Customers who ordered, new and returning, share of orders from known customers, repeat rate, retention, spend, an estimated yearly value, favourites, stamp card | `analytics.customers` |
| Suppliers and purchasing | Bought by supplier, share and concentration, lead time, unpaid and overdue, the same ingredient from different suppliers, price changes, returns | `analytics.finance` |
| Discounts, refunds and loss | Discounts and refunds by person, product and reason, cancellations, till shortages and overages, stock found missing, large corrections, waiting payments, patterns worth a look | `analytics.view` |
| Forecasts | Next 14 days, this month's outlook, items and ingredients for the next week, orders by hour, expected costs and cash, how past forecasts did | `analytics.view` (costs and cash also need `analytics.finance`) |
| Targets and budgets | Progress, past months against the target they had, every change | `analytics.view`; setting needs `analytics.targets` |
| Business insights | Rule-based findings with figures, comparison, reasons as hypotheses, actions, priority and a link | `analytics.view` |
| Reports and exports, Alerts | Fourteen reports in PDF, Excel and CSV; saved report choices; alerts and their rules | `analytics.export` to download; `analytics.targets` to change rules |

## 5. Every figure and how it is worked out

This list is generated from `metrics.py`, so it matches the code. Each card on screen has a "?" button that shows the same text.

| Figure | How it is worked out | Better when | Comes from |
|---|---|---|---|
| Gross sales | Menu value of every paid order in the period, before discounts, VAT included. Cancelled orders and orders whose payment failed are not counted. | Higher is better | Till records: paid orders, their lines and payments (orders, order_lines, payments) |
| Discounts | Everything taken off paid orders: discounts given at the till, promotion codes and free stamp-card items. | Lower is better | Till records: paid orders, their lines and payments (orders, order_lines, payments) |
| Refunds | Money given back in the period, dated when it was given back (which may be a later day than the sale). | Lower is better | Till records: paid orders, their lines and payments (orders, order_lines, payments) |
| Net sales | Gross sales, less discounts, less refunds. VAT included. Mobile money and card still waiting for confirmation are left out and shown separately. | Higher is better | Till records: paid orders, their lines and payments (orders, order_lines, payments) |
| Awaiting confirmation | Mobile money and card on orders paid in the period that nobody has yet seen arrive. Not counted as sales until confirmed. | Lower is better | Till records: paid orders, their lines and payments (orders, order_lines, payments) |
| Completed orders | Paid orders in the period. One order is not one customer. | Higher is better | Till records: paid orders, their lines and payments (orders, order_lines, payments) |
| Average order value | What paid orders came to after discounts, divided by the number of paid orders. | Higher is better | Till records: paid orders, their lines and payments (orders, order_lines, payments) |
| Cancelled orders | Orders cancelled in the period. | Lower is better | Till records: paid orders, their lines and payments (orders, order_lines, payments) |
| Revenue (books) | Food and drink, catering and delivery income in the books for the period, after refunds and without VAT. This is the figure profit is measured against. | Higher is better | The books: posted journal entries (journal_entries, journal_lines) |
| Cost of food sold | Ingredients used in what was sold, at the cost recorded for each ingredient (account 5000). | Lower is better | The books: posted journal entries (journal_entries, journal_lines) |
| Wasted stock | Stock written off as wasted or spoiled (account 5100). | Lower is better | The books: posted journal entries (journal_entries, journal_lines) |
| Gross profit | Revenue less cost of food sold and wasted stock. | Higher is better | The books: posted journal entries (journal_entries, journal_lines) |
| Gross margin | Gross profit as a share of revenue. | Higher is better | The books: posted journal entries (journal_entries, journal_lines) |
| Payroll cost | Gross wages and the employer's NAPSA and NHIMA in the books for the period (accounts 6000 and 6010). Only payroll that has been approved is in the books. | Lower is better | The books: posted journal entries (journal_entries, journal_lines) |
| Operating expenses | Every running cost in the books except payroll: rent, utilities, gas, packaging, cleaning, repairs, marketing, charges, licences, depreciation and other costs (accounts 6100 to 6950). Paying a supplier, buying stock, and money the owners take out are not expenses and are not here. | Lower is better | The books: posted journal entries (journal_entries, journal_lines) |
| Operating profit | Gross profit less payroll and operating expenses. | Higher is better | The books: posted journal entries (journal_entries, journal_lines) |
| Net profit | All income in the books less all costs, for the period. The same figure as the Profit and loss statement. | Higher is better | The books: posted journal entries (journal_entries, journal_lines) |
| Net margin | Net profit as a share of revenue. | Higher is better | The books: posted journal entries (journal_entries, journal_lines) |
| Food cost | Cost of food sold as a share of revenue. | Lower is better | The books: posted journal entries (journal_entries, journal_lines) |
| Labour cost | Payroll cost as a share of revenue. | Lower is better | The books: posted journal entries (journal_entries, journal_lines) |
| Money in | Money that came into the drawer, safe, bank, mobile money and card accounts in the period. | Higher is better | The books: posted journal entries (journal_entries, journal_lines) |
| Money out | Money that left those accounts in the period. | Lower is better | The books: posted journal entries (journal_entries, journal_lines) |
| Net cash flow | Money in less money out. Different from profit: buying stock is money out but not a cost until it is used, and an unpaid supplier invoice is a cost not yet paid. | Higher is better | The books: posted journal entries (journal_entries, journal_lines) |
| Owed to suppliers | Balance of Money we owe suppliers (2000) at the end of the period. | Neither | The books: posted journal entries (journal_entries, journal_lines) |
| Owed by customers | Balance of Money owed to us (1100) at the end of the period. | Neither | The books: posted journal entries (journal_entries, journal_lines) |
| Stock value (books) | Balance of Stock on hand (1200) at the end of the period. | Neither | The books: posted journal entries (journal_entries, journal_lines) |
| Stock value (store room) | Each ingredient's quantity on hand now times its current cost. Differs from the books when costs have changed or stock was counted and corrected. | Neither | Stock movements and levels (stock_moves, stock_levels, ingredients) |
| Break-even revenue | Revenue needed to cover payroll and operating expenses at the period's gross margin: (payroll + operating expenses) / gross margin. | Lower is better | The books: posted journal entries (journal_entries, journal_lines) |
| Net profit per order | Net profit divided by completed orders. | Higher is better | The books: posted journal entries (journal_entries, journal_lines); Till records: paid orders, their lines and payments (orders, order_lines, payments) |
| Average ticket time | From the moment an item reached the kitchen display to the moment it was marked ready. Items with no ready time are left out and counted separately. | Lower is better | Kitchen display (kitchen_items) |
| Sales per labour hour | Net sales divided by hours clocked by staff in the period. | Higher is better | Till records: paid orders, their lines and payments (orders, order_lines, payments); clocking (attendance) |

### Targets

| Target | Unit | Kind | Direction |
|---|---|---|---|
| Net sales a month (`revenue_month`) | ngwee | month | at least |
| Net sales a day (`net_sales_day`) | ngwee | day | at least |
| Net profit a month (`profit_month`) | ngwee | month | at least |
| Gross margin (`gross_margin`) | tenths of a percent | rate | at least |
| Food cost (`food_cost`) | tenths of a percent | rate | at most |
| Labour cost (`labour_cost`) | tenths of a percent | rate | at most |
| Operating expenses a month (budget) (`expense_budget`) | ngwee | month | at most |
| Payroll a month (budget) (`payroll_budget`) | ngwee | month | at most |
| Wasted stock a month (`waste_month`) | ngwee | month | at most |
| Average order value (`average_order`) | ngwee | rate | at least |
| Average kitchen ticket time (`prep_minutes`) | minutes | rate | at most |

### Alert rules

| Rule | Standard threshold | Meaning | Severity | Told | How often |
|---|---|---|---|---|---|
| Sales behind the monthly target (`sales_below_target`) | 90 | % of the target for the month so far | warning | holders of `analytics.view` | daily |
| Gross margin falling (`margin_down`) | 3 | points below last month | warning | holders of `analytics.finance` | daily |
| Food cost over its target (`food_cost_over`) | uses a target | uses the food cost target | warning | holders of `analytics.finance` | daily |
| Payroll over its budget (`payroll_over`) | uses a target | uses the payroll budget | warning | holders of `analytics.people` | monthly |
| Refunds high (`refunds_high`) | 3 | % of gross sales this week | warning | holders of `analytics.view` | weekly |
| Discounts high (`discounts_high`) | 8 | % of gross sales this week | warning | holders of `analytics.view` | weekly |
| Waste over its target (`waste_high`) | uses a target | uses the waste target | warning | holders of `analytics.view` | daily |
| A till counted short (`cash_short`) | 5000 | ngwee short in one count | warning | holders of `cash.approve` | daily |
| Stock found missing in counts (`stock_missing`) | 50000 | ngwee this week | warning | holders of `inventory.adjust` | weekly |
| Supplier prices rising (`supplier_price_up`) | 10 | % rise in an ingredient's price this month | info | holders of `purchases.manage` | monthly |
| Postings missing from the books (`accounting_tasks`) | 0 | open tasks above this | critical | holders of `journal.approve` | daily |
| Supplier invoices overdue (`supplier_overdue`) | 0 | overdue invoices above this | warning | holders of `analytics.finance` | weekly |
| Bank reconciliation difference (`bank_difference`) | 0 | ngwee of unexplained difference | warning | holders of `bank.approve` | weekly |

### Thresholds

| Setting | Standard | Meaning |
|---|---|---|
| `analytics.menu.popularity_percent` | 70 | An item is popular when it sells at least this share of an even split (%) |
| `analytics.menu.contribution_percent` | 100 | An item earns well when its contribution each is at least this share of the average (%) |
| `analytics.kitchen.target_minutes` | 12 | Kitchen ticket time target (minutes) |
| `analytics.people.late_minutes` | 10 | Clocking in this many minutes after the rota start counts as late |
| `analytics.suppliers.terms_days` | 30 | A supplier invoice unpaid after this many days is shown as overdue |
| `analytics.loss.adjustment_ngwee` | 20000 | A single stock correction worth more than this (ngwee) is listed for review |
| `analytics.loss.min_cases` | 3 | Fewest refunds or discounts before a person's rate is flagged |

Some cards reuse a definition with their own label and explanation, which is shown on the card. Examples are Working capital, Stock turnover, Attendance and Ready within the target.

## 6. Menu engineering

**Simply.** Each item sold is placed in one of four groups. The screen suggests what is worth considering for each item. It never changes a price, recipe or menu item.

| Group | Means |
|---|---|
| Star | Sells well and earns well |
| Plowhorse | Sells well, earns little each |
| Puzzle | Earns well each, sells little |
| Dog | Sells little and earns little |

**Technically.**

- **Popular:** at least `menu.popularity_percent`% (standard 70) of an even share of items sold.
- **Earns well:** contribution each is at least `menu.contribution_percent`% (standard 100) of the average contribution each.
- **Contribution:** sales without VAT (after the order's discount is shared across its lines in proportion to their value) less the ingredient cost of the recipes at today's ingredient prices.
- An item with no recipe has an unknown cost: it is shown as "No recipe cost", never as zero cost.
- Packaging is not recorded per item.

## 7. Forecasting

**Simply.** To estimate next Tuesday, take the last eight Tuesdays and give the recent ones more weight. Show the range from the quietest to the busiest of them. Every forecast states its method, how much history it used, and how close past forecasts came. With less than three weeks of sales, forecasts say "not available" instead of guessing. A forecast is not a promise.

**Technically.**

- Weighted moving average per weekday (weights 8 down to 1).
- History starts at the first sale inside the window, so days before trading began are not counted as zero.
- Back-test: the same method for each of the last 14 days, using only history before that day; reported as mean absolute percentage error.
- Item demand: four weeks of sales by weekday.
- Ingredient needs: item demand × today's recipes, compared with stock on hand.
- Costs and cash: the average of the last three whole months in the books.
- Nothing more complex is used until there is enough history to justify it.

## 8. Targets and budgets

**Simply.** Owners set targets, for example net sales a month, food cost at most 32%, or an expense budget. A target starts today or later, never earlier, and every change is kept with who made it and why. So a past month is always judged against the target it really had.

**Technically.**

- Table: `analytics_targets`, append-only.
- `POST /analytics/targets` refuses an `effective_from` before today (Lusaka).
- Monthly targets are spread day by day across the period, so a period that crosses a change is judged fairly.
- Rate targets use the value in force on the period's last day.
- Percentages are stored in tenths of a percent.
- Every change is written to the audit log.

## 9. Insights and alerts

**Simply.** Insights are fixed checks, each explained:

- sales up but gross profit down;
- ingredient costs outpacing menu prices;
- weekends against weekdays;
- payroll up while revenue is flat;
- waste, food cost or spending over target;
- behind the sales target;
- popular items with a weak margin;
- unusually high refunds;
- a slower kitchen at peak;
- more stock used than the recipes account for;
- till differences waiting for review;
- postings missing from the books;
- rising discounts.

Each insight shows what happened, the figures, the comparison, why it matters, possible reasons (labelled as possibilities, not conclusions), a suggested action, a priority and a link. No outside AI service is used.

Alerts send a notice to the people who can act on them. Each is raised once per day, week or month. It stays until someone marks it seen, and is closed with a note.

**Technically.**

- Insights: `insights.py` builds on the same figure functions as the screens.
- Alerts: `alerts.py`. `analytics_alerts` has a unique constraint on (rule, period key).
- Checks run when someone presses Check now, and at most every 30 minutes when the overview or insights are opened.
- **There is no background scheduler in the system yet.** So scheduled emailed summaries are not available, and an alert is only raised when someone opens analytics.
- Notices use the existing notification system (kind `analytics`, which each person can switch off).

## 10. Who sees what

**Simply.**

- **Owners** see everything and set targets and rules.
- **Managers** see sales, menu, stock, kitchen, loss prevention and people, but not profit or the books.
- **Accountants** see all analytics except setting targets.
- **Business analyst**, a new role that nobody holds until the owners give it: reads all analytics and downloads reports, and changes nothing. They cannot change prices, refund, take payments, change pay, post journals, delete anything, change permissions, see credentials or do maintenance.
- No one's individual pay is ever shown.
- Staff names in people analytics need attendance or HR access.
- Customer names need customer access.
- A department with fewer than three people is not totalled.

**Technically.**

- Permissions: `analytics.view`, `analytics.finance`, `analytics.people`, `analytics.customers`, `analytics.export`, `analytics.targets`. They are added to existing system roles on update, through the seed's "brand-new permission" rule.
- Each section, drill-down kind and report checks permissions on the server.
- Exports are built from the same section output, so a file never holds more than the screen.
- The analyst role can be narrowed on the Roles screen.
- Two-owner approval and every existing guard are unchanged.

## 11. Reports and exports

**Simply.** There are 14 reports:

- Executive performance
- Daily sales
- Weekly business review
- Monthly business review
- Profitability
- Menu engineering
- Food cost
- Inventory performance
- Expense analysis
- Payroll cost
- Supplier performance
- Cash flow
- Loss prevention
- Budget performance

Any single section can also be downloaded. Formats are PDF, Excel and CSV, and each section can be printed. Every file states:

- the business;
- the period and the comparison;
- when it was made and by whom;
- the currency;
- any data notes.

"Not available" means the data was missing, not zero.

**Technically.**

- Code: `services/analytics/export.py`.
- Excel has an About sheet plus one sheet per table, with numeric money cells; PDF has headed tables (500 rows each, with the rest in Excel or CSV); CSV has blocks with a UTF-8 byte order mark.
- Downloads are written to the audit log.

## 12. Your own layout

**Simply.** Each person can:

- pin, reorder and hide sections;
- hide figures they do not use;
- save filters and report choices;
- choose the period that opens by default;
- start from the Owner, Business analyst, Manager or Accountant arrangement;
- go back to the standard layout.

This only changes what is shown first, never what may be seen.

**Technically.** `analytics_layouts` holds one JSON row per user. `GET`, `PUT` and `DELETE /analytics/layout` read, save and reset it.

## 13. Where things are

| Part | Files |
|---|---|
| Definitions and periods | `backend/app/services/analytics/metrics.py`, `periods.py`, `context.py`, `settings.py` |
| Figures from the records | `figures.py` (till, books, cash, recovery tasks) |
| Sections | `sections_a.py` (overview, sales, profitability, menu, stock, expenses), `sections_b.py` (money position, people, kitchen, customers, suppliers, loss) |
| Forecasts, targets, insights, alerts | `forecast.py`, `targets.py`, `insights.py`, `alerts.py` |
| Drill-down and exports | `drill.py`, `export.py` |
| Routes | `backend/app/api/v1/analytics.py` (`/api/v1/analytics/...`) |
| Tables | `backend/app/models/analytics.py`: `analytics_targets`, `analytics_alert_rules`, `analytics_alerts`, `analytics_layouts` |
| Indexes added | `orders(paid_at)`, `payments(created_at)`, `stock_moves(kind, created_at)`, `kitchen_items(created_at)`, `journal_entries(entry_date)` |
| Screen | `frontend/src/views/BusinessAnalyticsView.vue`, at `/analytics/:section` |
| Components | `frontend/src/components/analytics/`: `KpiCard.vue`, `VizChart.vue` (SVG charts, no new library), `DataTable.vue`, `DrillPanel.vue`, `format.ts` |
| Tests | `backend/tests/test_analytics.py` |

### Routes

**Reading and downloading:**
- `GET /analytics/meta`
- `GET /analytics/sections/{key}?period=&start=&end=&compare=`
- `GET /analytics/sections/{key}/download?fmt=`
- `GET /analytics/drill/{orders|refunds|pending|journal|expenses|stock|purchases}`
- `GET /analytics/reports`
- `GET /analytics/reports/{id}/download`

**Targets and thresholds:**
- `POST /analytics/targets`
- `PUT /analytics/settings`

**Alerts:**
- `GET /analytics/alerts`
- `GET /analytics/alerts/rules`
- `PUT /analytics/alerts/rules/{key}`
- `POST /analytics/alerts/check`
- `POST /analytics/alerts/{id}/acknowledge`
- `POST /analytics/alerts/{id}/resolve`

**Your layout:**
- `GET`, `PUT` and `DELETE /analytics/layout`

### Charts

- At most three named colours, chosen and checked with a colour-blind palette validator in light and dark mode:
  - light: green `#1F8A3B`, blue `#257DE0`, rose `#D1477F`;
  - dark: `#2FA84B`, `#4F9BF0`, `#E8659B`.
- Grey is used for "Other" and for the comparison, which is also dashed.
- The heatmap uses one green from light to dark.
- Every chart has a hover tooltip, a legend when there are two or more series, and a table view.
- Good and bad on cards carry an arrow and a word, not only a colour.

## 14. Data quality: what the screens warn about

- Mobile money and card waiting for confirmation.
- Sales taken offline. They are counted once, because the offline id is unique.
- Accounting postings that failed and are not yet in the books, naming the days affected.
- Spending waiting for approval, which is not yet in the books.
- Items with no recipe, so their cost is unknown.
- Kitchen items with no ready time. These are left out of the timings, not guessed.
- Clockings with no clock-out.
- Use-by labels past their time.
- Ingredients used 10% or more away from what the recipes say.
- Less than three weeks of history for forecasts.
- Supplier delivery promises are not recorded, so on-time delivery cannot be measured.

Zero and "not available" are always different on screen and in files.

## 15. Testing

On the isolated test stack only. Run `python -m pytest tests/test_analytics.py`, or the whole suite, from `backend/`.

**A hand-worked week.** Real API calls create the following, and the records are then moved to an empty past week:

- 6 drinks at K50 on three paid orders;
- a K15 discount;
- a K20 refund two days later;
- K50 of mobile money still waiting;
- a cancelled order.

The test then checks:

- net sales K215, three orders, an average order of K95, K15 of discounts, K20 of refunds and one cancellation;
- the Tuesday 12:00 heatmap cell, and the cash and MTN payment-method figures;
- the drill-down totals;
- the menu and loss-prevention counts;
- book revenue and cost against the journal lines, read with plain SQL.

**The current month** is checked against plain SQL over orders and payments, and against `/books/profit-and-loss`.

**Also covered:**

- every section for several periods and comparisons;
- permissions (cashier, manager, analyst; the analyst cannot change prices, roles, journals or tills);
- customer names hidden;
- targets refusing back-dating while keeping their history;
- alerts raised once;
- exports carrying their context;
- forecasts refusing thin history;
- unknown cost never shown as zero;
- read-only sessions refusing writes;
- period arithmetic.

**Performance.** A synthetic year of 20,000 orders (2011, in the test database only) must answer Sales, Menu and Overview within 8 seconds each.

**Not tested:**
- real restaurant data;
- the restaurant PC;
- datasets larger than 20,000 orders;
- printing on the restaurant's printer.

## 16. Troubleshooting

| You see | Check |
|---|---|
| Net sales lower than the till's takings | Money waiting for confirmation, and refunds, are taken off. Open the warning. |
| Revenue lower than net sales | Revenue is without VAT and comes from the books. |
| "Book figures for this period are incomplete" | Spending, Month end, Accounting to put right. |
| A section is missing | Your role lacks that analytics permission. Owners change it on the Roles screen. |
| An item has no contribution | It has no recipe. Add one on the Menu screen. |
| Forecasts say "not available" | Less than three weeks of sales history. |
| No alerts appear | Rules may be off, or nobody has opened analytics today. Press Check now. |
| A figure looks stale | Sections are cached for 60 seconds. Changing a target or threshold clears the cache. |
