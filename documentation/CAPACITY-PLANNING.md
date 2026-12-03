# Capacity planning

Version 1.35.0. How much the system can carry on each plan size, from the measurements in PERFORMANCE-TEST-REPORT.md and DATABASE-PERFORMANCE-REPORT.md, and when to move up. Measured figures are marked **measured**; everything else is an **estimate** with its reasoning.

## What one restaurant asks of the server (estimate)

| Moment | People working | Requests a second |
|---|---|---|
| Quiet | 3 to 5 | under 0.5 |
| Lunch rush | 3 to 4 tills, 2 to 3 kitchen screens, a manager, an owner checking the dashboard | 1 to 3 |
| Shift change (everyone signs in within a few minutes) | 10 to 20 | a burst of sign-ins: at about 0.15 s of CPU each, two at a time, 20 sign-ins clear in about 2 seconds |
| Month end | accountant on the books, owner on analytics | a few heavy reads, each under 0.5 s (**measured** on 1,000,000 orders; 90-day analytics about 2 s) |

## What one API worker carries (measured, shared 2-CPU machine)

| Simulated people | Requests a second | Till actions p95 | Notes |
|---|---|---|---|
| 10 | 7.6 | new order 260 ms, take cash 480 ms | |
| 25 | 16.6 | 1.0 s, 1.3 s | |
| 50 | 19.3 | 4.1 s, 8.1 s | CPU saturated (92 %) |

One simulated cashier makes about 0.75 requests a second, roughly 10 to 20 real cashiers' worth (PERFORMANCE-TEST-REPORT.md). A lunch rush at 1 to 3 requests a second is well inside the 10-person row. **Estimated headroom for one worker: 3 to 5 times a busy single restaurant's peak**, keeping till actions under half a second at the 95th percentile, before the internet round trip.

The Render Starter plan has 0.5 CPU, half of what one worker had in the test, so its headroom is roughly halved: still about 2 times a busy peak (estimate). That is the reason to watch the triggers below from the first week.

## Memory (measured)

| Set-up | Typical | Peak under overload |
|---|---|---|
| 1 worker | 240 to 290 MB at 10 people | 420 to 500 MB at 50 to 100 people |
| 2 workers (with supervisor) | about 460 MB at 10 people | 800 MB to 1 GB |

On the 512 MB Starter plan, one worker fits with little margin at overload. Two workers need the 2 GB Standard plan.

## Database (measured)

- 1,000,000 orders is 6.6 GB with indexes. At 400 orders a day that is about seven years; growth is roughly 0.9 to 1 GB a year (estimate from the same ratio).
- At 1,000,000 orders every screen except the integrity check answers in under about 0.5 s on the development machine.
- Connections: one worker used at most 33 (pool 10 + overflow 20, plus the monitoring connection); two workers up to 66. Check the plan's connection limit before adding workers or instances.
- Under extreme sales rates of the same items, sales queue on the stock row lock of shared ingredients. At a real restaurant's pace (a few sales a minute) this is not measurable.

## Plan by stage

| Stage | Plan | Supports (estimate) | Move up when (any one) |
|---|---|---|---|
| Start | Starter web (1 worker) + 0.5c-1g database | one restaurant, up to about 25 staff, 400+ orders a day | till requests p95 over 500 ms at the server for a week at lunch; web memory over 400 MB regularly; database CPU over 70 % at peak; database over 3 GB |
| Busy restaurant | Standard web (2 workers) + 0.5c-1g or 1c-2g database | about 2 to 3 times the start | the same triggers again |
| Several branches | needs the branch work first (FUTURE-GROWTH-ROADMAP.md step 6) | | |

Where to read the numbers: Render dashboard metrics (CPU, memory), the slow-request lines in the logs, the database's metrics and storage. MAINTENANCE-GUIDE.md puts them in the weekly routine.

## Not measured

- Real Render hardware and the network round trip from Kitwe.
- 500 and 1,000 simultaneous simulated people (they would only measure the sandbox's 2 CPUs).
- Long multi-hour soak runs; a shorter endurance run is in PERFORMANCE-TEST-REPORT.md.
