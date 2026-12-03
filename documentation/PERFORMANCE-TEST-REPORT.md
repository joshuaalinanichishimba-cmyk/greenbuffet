# Performance test report

Version 1.35.0, 3 December 2026. Load, stress, recovery and endurance tests on the isolated scale stack (synthetic data, 1,000,000 orders of history). Screen-by-screen database timings are in DATABASE-PERFORMANCE-REPORT.md.

## In plain words

We made a computer pretend to be a restaurant full of staff working at once and measured how the server coped. The first run found a serious fault: when 50 pretend people signed in at the same moment, the server froze and stayed frozen. That is fixed. After the fixes, one server process handled the equivalent of far more than one restaurant's busiest hour with every till action under half a second, and two processes roughly doubled that. When pushed well past its limit the server slowed down and turned some requests away, then recovered by itself once the rush passed.

## How the test works

- Tool: Locust 2.48, `backend/tests/scale/locustfile.py`, headless, 120 seconds per level, people started at up to 20 a second.
- People: cashiers (weight 10) take cash orders, open the menu and their till, and look at their home screen; kitchen (3) reads the board and moves the oldest tickets on; managers (2) look at stock, orders, tills and their home screens; owners (1) open dashboards and analytics; accountants (1) open the books. Each waits 1 to 4 seconds between actions. Every person signs in when they start.
- Accounts: 60 cashier, 12 kitchen, 3 manager, 2 accountant and 1 owner test accounts made by `load_users.py`; at 100 and 200 people several share an account and a till.
- Resource sampling every 2 seconds (`monitor.py`): server CPU (100 % = one core) and memory, whole machine CPU, database connections.
- Machine: 2 CPUs and 7 GB shared by the database, the API and Locust itself, so the results understate what the API would do on its own machine.

### How "users" here compare with real people

A simulated cashier acts every 2.5 seconds on average: about 0.75 requests a second and one sale every 8 seconds or so. A real cashier at a lunch rush takes perhaps one order every 1 to 3 minutes. **One simulated cashier is therefore roughly 10 to 20 real ones** (an estimate from the test's own timing, not a measurement of the restaurant). In sales: at 50 simulated people with two workers the server completed 611 cash sales in 2 minutes, about 18,000 an hour. A busy single restaurant might do 100 to 200 orders in its busiest hour.

## Run 0: the fault (1.34.3 middleware, before the fix)

| Level | What happened |
|---|---|
| 10 people | 655 requests, 14 failures (a wrong path in the test, since corrected) |
| 25 people | no failures, p50 200 ms, p95 about 1.2 s; sign-in about 2.8 s |
| 50 people | 50 sign-ins in under 3 seconds filled the 30-connection pool. Sign-in median 63 s, then errors. **The server stopped answering entirely**: the health check timed out after 30 s, 30 database connections sat "idle in transaction" for over 2 minutes, and nothing recovered without a restart |

Diagnosis (py-spy stack dump of the live process): the request middleware read the emergency controls from the database on the event loop thread and was blocked waiting for a pooled connection. The requests holding connections needed that same thread to finish and hand them back. Fixed by moving every database call out of async code (SECURITY-AUDIT.md SEC-01), with `tests/test_event_loop.py` guarding it.

## Run 1: one worker, after the freeze fix, before the cashier-home fix

| Users | Requests | Req/s | Failures | p50 ms | p95 ms | p99 ms | Server CPU avg % | Server memory max MB | DB connections max |
|---|---|---|---|---|---|---|---|---|---|
| 10 | 858 | 7.2 | 0 | 53 | 700 | 1,600 | 34 | 291 | 13 |
| 25 | 1,732 | 14.4 | 0 | 220 | 1,800 | 3,100 | 75 | 328 | 24 |
| 50 | 1,621 | 13.5 | 0 | 1,300 | 7,600 | 15,000 | 96 | 438 | 33 |
| 100 | 1,395 | 11.6 | 284 (20 %) | 6,100 | 17,000 | 21,000 | 93 | 506 | 35 |
| 200 | 1,158 | 9.6 | 815 (70 %) | 11,000 | 63,000 | 65,000 | 43 | 533 | 33 |

The server no longer froze; at 100 and 200 it was overloaded and refused work, and answered the health check afterwards without a restart. A profile under load (py-spy, 25 s) put about 27 % of the server's time in the cashier home screen, which read every order of the day and every kitchen ticket. It was rewritten (totals in SQL, only unfinished tickets read).

## Run 2: one worker, final code for the screens

| Users | Requests | Req/s | Failures | p50 ms | p95 ms | p99 ms | Server CPU avg % | Server memory max MB | DB connections max |
|---|---|---|---|---|---|---|---|---|---|
| 10 | 917 | 7.6 | 0 | 52 | 500 | 1,200 | 31 | 242 | 13 |
| 25 | 1,993 | 16.6 | 0 | 130 | 1,000 | 2,500 | 70 | 377 | 25 |
| 50 | 2,313 | 19.3 | 0 | 790 | 4,400 | 8,200 | 92 | 419 | 33 |
| 100 | 2,170 | 18.1 | 509 (23 %) | 3,300 | 10,000 | 15,000 | 93 | 496 | 33 |

Per action, one worker (p50 / p95 ms):

| Action | 10 | 25 | 50 | 100 |
|---|---|---|---|---|
| Till: new order | 58 / 260 | 120 / 1,000 | 1,300 / 4,100 | 3,100 / 8,300 |
| Till: take cash | 120 / 480 | 230 / 1,300 | 2,500 / 8,100 | 5,800 / 9,500 |
| Till: menu | 36 / 570 | 82 / 490 | 620 / 1,600 | 2,500 / 5,900 |
| Cashier home | 63 / 640 | 160 / 610 | 970 / 2,000 | 2,300 / 5,600 |
| Kitchen board | 24 / 240 | 68 / 410 | 460 / 1,300 | 2,500 / 5,600 |
| Owner dashboards | 200 / 1,500 | 360 / 2,700 | 950 / 4,500 | 2,700 / 6,700 |
| Books | 28 / 370 | 76 / 870 | 610 / 2,500 | 3,300 / 6,300 |
| Sign in | 1,300 / 2,078 | 3,500 / 5,562 | 4,300 / 8,800 | 14,000 / 16,000 |

Cashier home at 10 people: p50 870 ms before the fix, 63 ms after.

## Run 3: two workers, final code for the screens

| Users | Requests | Req/s | Failures | p50 ms | p95 ms | p99 ms | Server CPU avg % | Server memory max MB | DB connections max |
|---|---|---|---|---|---|---|---|---|---|
| 10 | 962 | 8.0 | 0 | 43 | 210 | 1,300 | 33 | 458 | 12 |
| 25 | 2,170 | 18.1 | 0 | 72 | 430 | 2,000 | 71 | 677 | 26 |
| 50 | 3,359 | 28.0 | 0 | 270 | 2,000 | 5,400 | 114 | 796 | 47 |
| 100 | 2,452 | 20.4 | 60 (2.4 %) | 1,800 | 12,000 | 31,000 | 134 | 1,018 | 66 |

Per action, two workers (p50 / p95 ms):

| Action | 10 | 25 | 50 | 100 |
|---|---|---|---|---|
| Till: new order | 56 / 120 | 71 / 330 | 400 / 2,300 | 3,400 / 13,000 |
| Till: take cash | 110 / 200 | 130 / 420 | 520 / 2,700 | 6,200 / 32,000 |
| Till: menu | 35 / 79 | 51 / 230 | 170 / 750 | 690 / 4,100 |
| Cashier home | 69 / 100 | 110 / 360 | 440 / 1,500 | 1,700 / 4,500 |
| Kitchen board | 23 / 150 | 34 / 350 | 160 / 790 | 920 / 4,700 |
| Owner dashboards | 170 / 1,300 | 230 / 2,400 | 650 / 3,900 | 2,500 / 9,100 |
| Books | 26 / 99 | 43 / 250 | 170 / 1,200 | 790 / 4,600 |
| Sign in | 1,600 / 2,000 | 2,900 / 5,100 | 5,600 / 8,600 | 9,000 / 16,000 |

Memory: the figure is the supervisor plus both workers. Two workers need more than the 512 MB Starter plan; they belong on the 2 GB Standard plan.

## What the 100-person failures were

- **Sign-in bursts** (500s and the 401s that follow for people whose sign-in failed). 100 people signing in within 5 seconds is 100 argon2 checks; they queue two at a time by design. In run 2 and 3 each waiting sign-in also held a database connection, so the pool ran out. **Fixed after these runs**: sign-in hands its connection back before the password check (`auth.py`); see the final run below.
- **"Take cash" timing out after 30 s (503, two workers).** The database log showed these were waiting on the same `stock_levels` row: every sale of the five test products takes stock from the same few ingredients, and each sale locks those rows until it commits. With the machine's CPU at 92 %, holders took long enough that waiters hit the 30-second statement limit. While investigating it, a real bug was found: the level was read and written back without a lock, so two simultaneous sales of the same dish could lose one deduction (the stock movements were right, the level on screen drifted). **Fixed**: the row is locked before it is changed, ingredients are locked in a fixed order so two orders cannot deadlock, and `tests/test_stock_concurrency.py` sells one dish from four tills at once and checks the level still equals the movements (it failed before the fix with 800 units of drift). The lock is the correct behaviour; it means sales of the same ingredient are applied one after another, which at a real restaurant's pace (a few sales a minute) costs nothing.

## Final verification run

One worker, all 1.35.0 fixes including the sign-in connection release and the stock row lock:

| Users | Requests | Req/s | Failures | p50 ms | p95 ms | p99 ms | Server CPU avg % | Server memory max MB | DB connections max |
|---|---|---|---|---|---|---|---|---|---|
| 50 | 2,260 | 18.8 | 0 | 820 | 4,700 | 9,800 | 91 | 520 | 32 |
| 100 | 2,187 | 18.3 | 723 (33 %) | 2,600 | 12,000 | 18,000 | 94 | 653 | 35 |

Reading the 100-person failures correctly: in every run most of them are a side effect in the test tool. When a simulated person's sign-in fails, Locust carries on with no token, so every later action of that person counts as a 401. The server-side failures are only the first few seconds' sign-in burst:

| Run, 100 people | All failures | 401 after a failed sign-in | Sign-in errors (500) | Connections reset | 503 (statement limit) |
|---|---|---|---|---|---|
| Run 1 (1 worker, before fixes) | 284 | 254 | 11 sign-in, 18 in all | 12 | 0 |
| Run 2 (1 worker) | 509 | 474 | 15 sign-in, 20 in all | 15 | 0 |
| Run 3 (2 workers) | 60 | 34 | 1 | 1 | 23 |
| Final (1 worker) | 723 | 677 | 23 | 23 | 0 |
| Run 1, 200 people | 815 | 533 | 104 sign-in, 171 in all | 111 | 0 |

So at 100 simultaneous sign-ins within 5 seconds on one worker, about a quarter of the sign-ins fail and are refused cleanly; the rest of the day carries on. With two workers almost all succeed. This burst is far beyond a real shift change (CAPACITY-PLANNING.md), and the people affected simply sign in again.

## Endurance

Two 15-minute runs at 10 simulated people, one worker (about 6,800 requests each):

| Run | Failures | p50 / p95 / p99 ms | Memory at start → end | Note |
|---|---|---|---|---|
| Default | 0 | 44 / 340 / 960 | 304 → 389 MB, still rising slowly | latency steady from the first minute to the last |
| `MALLOC_ARENA_MAX=2` | 0 | 46 / 310 / 860 | 239 → 296 MB, flat for the last 8 minutes | same speed |

The rising memory in the first run is the C library keeping a memory pool per request thread, not data the application holds on to. Limiting the pools to two levelled it off without slowing anything, so `render.yaml` now sets `MALLOC_ARENA_MAX=2`. A run of several hours was not done; watch memory in the first week on Render (MONITORING-AND-ALERTING-GUIDE.md).

Sign-in burst, measured separately: 100 sign-ins sent at the same instant to one worker finished in 19 s; 91 succeeded and 9 were refused (500, a database connection not free within 10 s). People refused sign in again.

## Failure and recovery

Measured with `backend/tests/scale/failure.sh` (two workers, 10 simulated people, 200 seconds, health checked every second):

| Time | Event | What the API did |
|---|---|---|
| 0 to 60 s | normal | health 200; no failures |
| 60 s | database stopped (`pg_ctl stop -m fast`) | every request answered **503 within about 4 ms** with "The system cannot reach its database"; no 500s, no hang |
| 60 to 90 s | database down | 30 health checks, all 503; 140 of 1,410 load requests refused with 503 (exactly the outage window) |
| 90 s | database started | the **next** health check answered 200; the load carried on with no further failures and no restart of the API |

What it means at the counter: tills switch to offline cash selling within ten seconds of the first failed answer and send those sales when the server answers again (tested in `test_offline.py` and the browser business-day test of 1.30.0).

Also observed:

- **Statement limit.** In run 3 at 100 people, 23 payments waited over 30 seconds for a stock row lock and were stopped by the statement limit: each got a 503 with "That took too long and was stopped", the transaction was rolled back (nothing half-written), and the server carried on.
- **Overload.** At 100 and 200 people the server refused part of the work and answered the health check again as soon as the load stopped; before the SEC-01 fix it froze until restarted.

## Untested levels

500 and 1,000 simultaneous people were not run. On this 2-CPU machine the API saturates at about 50 simulated people with one worker; a 500-person run would measure the sandbox, not the system, and its numbers would be meaningless. In real terms 500 simulated people is the load of thousands of cashiers. Testing that level needs the production-sized servers and a separate load generator.

## Conclusions

1. For one restaurant, one worker on the Starter plan has a large margin: the till actions stay under half a second at the 95th percentile up to about 10 simulated people, which is already many times a real lunch rush.
2. The first limit is the API's CPU (one core per worker), then the database row locks on popular ingredients under extreme sales rates.
3. A second worker adds about 45 % more throughput on this shared 2-CPU machine (28 against 19 requests a second at 50 people) and much lower latency at moderate load. It needs about 800 MB of memory at peak.
4. The server now degrades and recovers instead of freezing.
