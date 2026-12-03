# Infrastructure requirements

Version 1.35.0. What the restaurant needs, in hosting and on site, to run The Green Buffet reliably. Prices for hosting are in INFRASTRUCTURE-COST-PLAN.md; on-site equipment is listed without prices (none were checked and nothing is to be bought without the owners).

## Hosting (minimum for real trading)

| Need | Minimum | Why |
|---|---|---|
| API | always-on, 0.5 CPU, 512 MB, Frankfurt | free plans sleep; one worker used about 220 MB in load tests |
| Database | PostgreSQL 16, 1 GB memory, 5 GB storage, daily backups, point-in-time recovery | a year of trade is about 1 GB; memory keeps recent months cached |
| Uploads | 1 GB disk (staff photos, receipt pictures, problem report pictures) | |
| Email | Brevo (HTTPS) or SMTP from a plan that allows it; a sender on the business's own domain with SPF and DKIM | sign-in codes and reset links |
| Domain | one name, `app.` (and `api.` for Option A) | installable app on phones needs HTTPS |
| Off-site backup | two copies outside Render, weekly | a provider account problem must not lose the books |

## On site

| Item | Requirement | Why |
|---|---|---|
| Internet, main | fixed line or fibre, 10 Mbit/s or more | card and mobile money need it; the app itself is light (a sale is a few kilobytes) |
| Internet, backup | a 4G router on a different network from the main line | cash continues offline, but card, mobile money and the kitchen board need a connection |
| Wi-Fi | one access point covering counter and kitchen; a separate guest network if customers get Wi-Fi | tills and kitchen screens must not share a network with customers |
| Power | a UPS for the router, the counter computer and the main till (at least 30 minutes) | load-shedding; the till keeps selling cash offline only while it has power |
| Tills | any computer or tablet with Chrome or Edge (current version); 4 GB memory; screen at least 1024 pixels wide | Chrome or Edge for USB printing and background sending; Safari works without USB printing |
| Receipt printer | 80 mm thermal with USB (ESC/POS); one per till | printing straight from the browser (WebUSB); the print window is the fallback |
| Kitchen screen | a tablet or a monitor with a small computer, Chrome | shows tickets; a poll every 5 to 10 seconds if the live connection drops |
| Phones for staff | any smartphone with a current browser | clocking, notices, profile; installed from the Install page |
| Counter computer (fallback) | Windows 10 or 11, 8 GB memory, SSD | runs the full system locally if the hosted one is unavailable for days |

The system was not tested here on physical printers, tablets, cash drawers or the restaurant's network. Those checks are on the GO-LIVE-CHECKLIST.md and USER-ACCEPTANCE-TESTING.md.

## Browsers supported

Checked in this work: Chromium (desktop and phone sizes from 320 to 1920 pixels). Expected to work: current Chrome, Edge, Firefox, Safari on iPhone and iPad (iOS 16.4 or later for installing). Not checked: Firefox and Safari in a real device run.

## People

- One IT person on duty in trading hours (can be a trained manager) for the daily routine (MAINTENANCE-GUIDE.md).
- Two owners with access to Render, the domain and Brevo, each with two-step sign-in.
- A developer on call for SEV-1 incidents, by agreement.
