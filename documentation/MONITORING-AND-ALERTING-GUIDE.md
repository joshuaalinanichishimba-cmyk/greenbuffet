# Monitoring and alerting guide

Version 1.35.0. What is watched, what "healthy" means in numbers, and who is told when it is not.

## In plain words

The system checks itself, and IT looks at a few screens each morning. Outside checks tell IT and an owner by email or SMS when the system stops answering. Nobody should learn about an outage from a customer.

## What the system already provides

| Signal | Where | Notes |
|---|---|---|
| Health | `GET /api/v1/health` | 200 with version and database state; 503 if the database does not answer. Used by Render to decide whether a deploy is healthy |
| Request id | `X-Request-ID` on every response | the same id is in the server log line and in any error reference shown to a person |
| Slow requests | server log: `slow request id=... ms=...` for anything over 1 second | new in 1.35.0 |
| Errors | IT > Error log; the reference matches the request id | stack traces are kept server-side only |
| Integrity | IT > Integrity: unbalanced journals, sales without journals, paid orders without kitchen tickets, payments not matching orders, duplicate references, ledger totals vs journal (new), and more | run each morning; about 7 seconds on a million orders |
| Security | IT > Security centre: failed and suspicious sign-ins, lockouts, per-address blocks, "not me" reports, policy changes | owners are emailed incidents |
| Email | IT > Email: sends, failures, provider | Brevo's own logs show delivery |
| Offline tills | IT > Offline devices; Business analytics > outages | which tills have waiting sales |
| Accounting tasks | Books > Accounting tasks | a failed posting blocks month end until fixed |
| Statement limit | any query over 30 s is stopped; the screen says the system is busy | `DB_STATEMENT_TIMEOUT_MS` |

## Service levels (proposed; owners to agree)

Measured on the 1,000,000-order test database with one worker (PERFORMANCE-TEST-REPORT.md). Targets leave room for the internet round trip from Kitwe.

| Measure | Target | Measured server time |
|---|---|---|
| Availability, trading hours (07:00 to 22:00) | 99.5 % per month (about 2.3 hours down) | not measurable here |
| Till actions (new order, take payment): p95 | under 500 ms at the server | see PERFORMANCE-TEST-REPORT.md |
| Till actions: p99 | under 1,000 ms | see report |
| Dashboards and books: p95 | under 2,000 ms | 15 ms median, 304 ms p95 across 114 screens |
| Integrity check | under 30 s | about 7 s |
| Error rate | under 0.5 % of requests | see report |
| Recovery point (data that could be lost) | 15 minutes (proposed) | point-in-time recovery gives seconds-level on paid Render plans; not tested on Render here |
| Recovery time | 2 hours (proposed) | restore of a 1,000,000-order database measured in BACKUP-AND-RESTORATION-GUIDE.md |

## Alerts to set up at go-live (not done; need accounts)

| Alert | Tool | Condition | To |
|---|---|---|---|
| API down | an uptime monitor on `/api/v1/health` every minute (UptimeRobot or Better Stack free plans; check terms) | 2 failures in a row during trading hours | IT on duty by SMS/push, one owner by email |
| Slow API | Render metrics or the uptime monitor's response time | p95 over 1 s for 10 minutes | IT by email |
| Database CPU or memory | Render database metrics | CPU over 80 % or memory over 90 % for 15 minutes | IT |
| Database storage | Render | over 80 % of the provisioned size | IT and owner (a full disk stops all writes) |
| Deploy failed | Render notifications | any | IT |
| Email failures | IT > Email; Brevo daily limit | 5 failures in an hour or 80 % of the daily limit | IT |
| Integrity | morning routine (MAINTENANCE-GUIDE.md) | any critical finding | IT and accountant |
| Backup | the weekly export script | missing or failed | IT and owner |

## Logs

- Render keeps logs 7 days on Hobby (longer on Pro). Copy them out for an incident before they expire.
- The server logs never contain passwords, codes, tokens or reset links. The kitchen board's WebSocket address carries a token when cookie sign-in is not used (Option A); Render's request log may record it, so restrict who can read Render logs.
- The audit log in the database is append-only (a trigger refuses updates and deletes) and is kept permanently.

## Not built

- No metrics endpoint (Prometheus) or tracing. Render's built-in metrics and the slow-request log line are enough for one restaurant; add OpenTelemetry when there are several services.
- No automatic paging from inside the app.
