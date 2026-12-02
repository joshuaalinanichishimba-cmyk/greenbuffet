# Offline operations guide

How The Green Buffet keeps selling when the internet is down, how it stays safe while it does, and what it cannot do. Each part starts in plain words, then gives the technical detail for developers.

Version 1.31.0, 2 December 2026. Section 17 lists what 1.31.0 added.

---

## 1. The short version

When the internet goes, a cashier on an **approved till** can still sell food for **cash**.

The steps:
1. They open the app from its icon.
2. They pick their name and type their **offline PIN**.
3. They take orders and cash, and print a receipt for the customer and a ticket for the kitchen.

Everything is saved on the till itself. When the internet comes back, the till sends every sale to the system once, and the books, stock and the till's takings update as if the sales had been made online.

**What does not work offline:**
- card, mobile money and Lenco payments;
- discounts, promotion codes, stamp cards and refunds;
- the kitchen screen, which sees offline orders only after the till reconnects, so the printed ticket does that job meanwhile;
- every back-office screen.

**Setting a till up**, once per till and once per cashier per shift:
1. On the till, signed in online, open **This device** (Technical, in the menu) and **Register** it with a name such as "Counter till".
2. An owner approves it under **Offline devices**. If an owner registers it, it is approved at once.
3. At the start of each shift, each cashier opens **This device** and presses **Prepare for offline**, choosing a PIN of 6 to 12 digits. This gives them 12 hours of offline access on that till. Owners can change the length.

---

## 2. What was already there, and what this stage added

Classified against the offline specification.

| Requirement | Before this stage | Now |
|---|---|---|
| **Installable app (PWA)**: manifest, icons, shortcuts, install guide | Implemented and verified (1.29.0) | Unchanged |
| **Service worker, offline start** | Implemented. It updated itself the moment a new version arrived | **Corrected.** A new version now waits and is applied with **Update now**, which stays disabled while a sale is open |
| **Offline cash sales in IndexedDB**, unique ids, idempotent sending, books, stock and till takings | Implemented and verified (stage 27, `test_offline.py`) | Kept. Each sale now also carries the device, the pass and the device's signature |
| **Offline sign-in** | **Implemented unsafely.** Reopening the app offline let whoever had been signed in carry on, with no check | **Replaced** by device registration, a server-signed pass and a PIN. The old path is gone |
| **Device registration and owner approval** | Not implemented | Implemented |
| **Offline permissions** | Implicit: only the till worked offline, because everything else needs the server | Explicit. The pass says `cash_sale, print`, and an offline sign-in is held to the till by the router. The server checks every sale again |
| **Expiry, revocation, clock rollback** | Not implemented | Implemented |
| **Kitchen ticket printing, reprints marked** | Partly: the receipt only | Implemented. Separate kitchen ticket, receipt and ticket reprints both say REPRINT, and any waiting sale can be reprinted |
| **Connection indicator** | Partly: a banner when down | Implemented. A chip in the top bar based on the server actually answering, never on Wi-Fi alone |
| **Owner and IT monitoring** | Not implemented | **Offline devices** page and **This device** page |
| **Offline audit events** | Not implemented | Kept on the device, sent on reconnecting, kept once each on the server |
| **Persistent storage, low-space warning** | Not implemented | Implemented |
| **Manager sending a stopped cashier's sales** | Not possible (only the taker could send) | Implemented, with the sale marked for the owners |
| **Local restaurant server, kitchen screen during outages** | Not implemented | **Not built:** a proposal only, see section 12 |

---

## 3. The pieces, simply

- **PWA (Progressive Web App).** The system is a website that the phone or computer can install like an app. It gets an icon, opens full screen, and can open without the internet.
- **Service worker.** A small script the browser runs beside the app. It keeps a copy of the screens (HTML, scripts, styles, fonts and icons) in the browser's **Cache Storage**, and serves that copy when the network fails. It never keeps data from the server: nothing under `/api/` is cached.
- **IndexedDB.** A small database inside the browser on that device. The till keeps the menu, the open till, offline sales, offline passes and its own event record there. It survives closing the browser and restarting the computer. Since 1.31.0 each waiting sale is **encrypted** with a key the browser will not hand out; the store is still **not guaranteed forever** (see section 10).
- **Offline pass.** A short note signed by the server: "this person may sell for cash on this device until this time". The device can check the signature but cannot change the note.
- **Device key.** A key pair the browser makes on the till. The browser will sign with the private half but never hands it out, not even to the app's own code. The server keeps the public half.

---

## 4. Registering a device and preparing a pass

**Simply:** the till introduces itself to the server once, an owner says yes, and then each cashier collects a pass for their shift.

**Technically:**

1. **Making the key and registering.** `offlineDevice.ts` `registerDevice()`:
   - calls `crypto.subtle.generateKey({name:'ECDSA', namedCurve:'P-256'}, extractable=false)`;
   - stores the `CryptoKeyPair` in IndexedDB (store `device`, key `keypair`);
   - posts the public JWK to `POST /api/v1/offline/devices`.
2. **On the server.** `api/v1/devices.py` `register()` accepts only a public EC P-256 key, refusing a `d` (private) value or a point that is not on the curve. It stores the key and a fingerprint in `offline_devices`.
   - The status is `waiting`, or `approved` when the person registering holds `offline.manage`.
   - The owners get a notice.
3. **Approval.** `POST /offline/devices/{id}/approve` or `/revoke` (`offline.manage`). A revoked device is never approved again; it must register afresh, which makes a new key.
4. **Preparing a pass.** `prepareOffline(userId, pin)`:
   - gets a challenge (`GET /devices/{id}/challenge`): an HMAC of the device, the person and the time, valid 2 minutes;
   - signs `gb-offline-pass|device|user|challenge` with the device key;
   - posts it to `POST /devices/{id}/pass`.
5. **The server issues the pass only if all of these hold:**
   - the device is approved;
   - the person holds `offline.use` and is signed in online right now (so two-step sign-in has been done as usual);
   - the signature proves the browser holds the registered key.

   It then writes an `offline_grants` row and returns the signed pass, which replaces any earlier pass for that person on that device.
6. **The pass.** `services/offline_pass.py`:
   - The payload is JSON with sorted keys: grant id, device, user, name, role, scope `["cash_sale","print"]`, issued, expires, policy version.
   - It is signed with ECDSA P-256 as `base64url(payload).base64url(r||s)`.
   - The server's private key is derived from `JWT_SECRET` with HKDF, so it is never stored, never sent and never in the screens. `GET /offline/key` gives the public key only.
7. **On the device.** The device checks the signature with that public key, then stores the pass together with a **PBKDF2-SHA-256 hash of the PIN**: 310,000 iterations and a random 16-byte salt. The PIN itself is never stored or sent.

**Tables:** `offline_devices`, `offline_grants`, `offline_events`, and new columns on `orders` (`offline_device_id`, `offline_grant_id`, `offline_review`). All are added by the usual add-only update; nothing is removed.

**Permissions:**
- `offline.use` is given to cashier and manager.
- `offline.manage` is held by owners.
- IT can view the devices (`it.view`) but cannot change them.

---

## 5. Signing in offline

**Simply:** with the internet down, the app opens the **Offline Mode** screen. You pick your name and type your PIN. If the device has no pass for you, it says why. There is no master PIN and no skip button.

**Technically:**

1. `stores/session.ts` `restore()` only sets `needsOfflineUnlock` when the server **could not be reached at all** (status 0).
   - A wrong password, an expired or ended session, a stopped account or a failed two-step check are all answers from the server. They clear the sign-in and **never** lead to offline access.
   - The router then shows `/offline-unlock` instead of `/login`.
2. `unlockOffline()` checks, in order:
   1. the device is registered and not revoked;
   2. a pass exists for the person and is not locked;
   3. no waiting period is in force;
   4. **the clock**: the device remembers the latest time it has seen, including the server's time when the pass was issued, and refuses if the clock is more than 5 minutes earlier;
   5. the pass signature, the device id and the scope;
   6. expiry;
   7. the PIN hash, compared in constant time.
3. **Wrong PINs:**
   - the first three are free;
   - after that the wait is 30 s, then 60 s, then 120 s;
   - the sixth wrong PIN locks offline sign-in for that person on that device until they sign in online.

   Every attempt is written to the device's event record. Three or more wrong PINs reported at once alert the owners.
4. **Signed in offline.** `session.enterOffline()` makes a session with only `pos.use` and `offline.use`. The router lets it reach the till and **This device**, nothing else. Reloading the page ends the offline sign-in, and the PIN is asked again.
5. **Idle lock.** After 5 quiet minutes (`App.vue`), the offline sign-in ends and the PIN is asked again.

---

## 6. Taking a sale offline

**Simply:** the same till screen, cash only, at the prices the till last loaded. The sale is saved on the device **before** the receipt appears. If saving fails, the till says the sale was not taken.

**Technically:**

1. `offline.ts` `takeOfflineSale()` gives the sale a `crypto.randomUUID()` and a receipt number `T-n`, which restarts each Lusaka day.
2. It asks the signer (`offlineDevice.ts`) to sign `gb-offline-sale|id|amount|time` with the device key under the taker's pass.
3. It writes the sale to IndexedDB before anything is shown.

**Prices:**
- The till charges what its kept menu says.
- On arrival the server prices the order again from its own menu. If the two differ, the customer's payment stands, the difference is recorded and labelled, and the owners are told. Nothing is silently recalculated.

**Printing:**
- **Print the receipt** prints the customer's receipt. It reads: "Offline receipt: taken while the till could not reach the system, and not yet recorded there". It does not claim to be a fiscal or ZRA invoice.
- **Print the kitchen ticket** prints the order reference, time, cashier, order type and the items with their options and notes.
- Reprints from the waiting list say REPRINT. Printing never makes another sale.

**Payments:** card, mobile money and Lenco are not offered offline. A Lenco payment can only be marked paid by Lenco's own answer to the server.

---

## 7. Sending the sales when the internet is back

**Simply:** when the server answers, the till sends each waiting sale. A sale leaves the device only after the server has said it has it. Pressing send twice, a dropped connection or a lost reply never makes a sale twice.

**Technically:**

1. **Is the server back?**
   - `markReachable` follows real requests, and the 15-second health check while down.
   - `navigator.onLine` only starts a check; it is never trusted on its own.
2. **Who sends.** Sending needs an **online** sign-in, because the server must know who is sending.
   - If the sign-in saved on the till belongs to the same person and is still good, the till carries on online by itself (`App.vue`).
   - Otherwise the banner asks for an online sign-in once the sale on screen is finished.
3. **The order of sending.**
   - `syncNow()` sends oldest first, one at a time, with the same id every time.
   - On a network error it stops and waits.
   - On 401, 423, 428, 429 or 5xx it stops and tries again later (every 30 s, and on reconnecting).
   - On a refusal that reads the sale (more than a week old, an item gone), it marks that sale as a **problem** for a manager. It is kept, never deleted.
4. **What the server checks.** `POST /sales/offline/sales` (`api/v1/offline.py`):
   - **Duplicates:** the unique `offline_id` makes one id one order. A repeat returns `already: true`, and two copies at once are caught by the database's unique index.
   - **The pass and signature** (`devices.check_sale_pass`): issued for that device and that person; in force at the time of the sale (10 minutes either side); not revoked before the sale; device not revoked before the sale; signature matching.
   - **If the check fails,** the sale is **kept and marked** (`offline_review`) and the owners are told. Refusing it would hide cash already in the drawer.
5. **A manager can send for others.** A manager (`cash.approve`) can send another cashier's waiting sales, for example someone who has gone home or whose account was stopped. Those sales are marked "Sent by ... for ...".
6. **Reporting in.** After each send the device reports in (`POST /devices/{id}/report`) with its waiting count, their value and its problems.
   - The answer says whether the device and the person's pass are still good.
   - A revoked device removes every pass at once; a revoked pass is removed.
   - Waiting sales are **never** removed by this.

**Tested** in `tests/browser/offline_day.py`, in a real browser:
- pressing send repeatedly;
- the connection dropping;
- a lost reply after the server had saved the sale;
- several tills;
- the same sale sent many times (API tests).

---

## 8. Money, stock and the books

Each offline sale becomes one paid order on the cashier's own open till, with one cash payment, dated when the customer paid. From there the normal path does the rest, once:
- the kitchen tickets (written as already served if the sale is older than the kitchen window);
- the stock deduction by recipe;
- the journal entry, on the day it was paid.

If posting to the books fails, the sale is kept and an **accounting task** is created. This is the existing recovery, unchanged. Month end stays blocked until the task is cleared.

**The till's takings and close.** The till cannot be closed while this person still has offline sales waiting (the button says so). A sale arriving after its till was closed is added to that till, and the owners are told.

**Stock.** Each till's stock figure is only as fresh as its last load. Two tills offline cannot see each other's sales. The server deducts stock when the sales arrive, and a shortage shows up as usual in stock counts.

**Analytics.** Offline sales are ordinary orders once received, so they are counted once.
- The Business analytics page already warns how many sales in a period were taken offline.
- **Offline devices** shows offline sales received in the last 30 days, the average and longest time they took to arrive, and those marked for a look.
- Sales still on a device are **not** in any figure, and the page says so.

---

## 9. Owners and IT

**Offline devices** (owners can change things; IT can only look):
- how long a pass lasts (1 to 72 hours, default 12);
- every device, with approve and revoke (a reason is required);
- who holds a pass and until when;
- last contact, last send, and what the device last reported, with the time of that report;
- sales marked for a look;
- the devices' event record, with the device's time and the server's time of arrival.

**This device** (on the till itself):
- registration, and your own pass;
- the connection, what is waiting and **Send now**;
- diagnostics: app version, service worker and cache version, update waiting, installed or not, secure address, local database version, storage used and whether the browser will keep it, and events not yet sent;
- **Save diagnostics for IT**, which writes a file with no passwords, PINs, tokens, keys or customer names.

There is no button anywhere to delete waiting sales. A problem sale can only be set aside by a manager after entering it by hand, and only when the server has refused it.

---

## 10. Security limits, said plainly

**Offline sign-in is checked by the browser on the till, not by the server.** It is weaker than an online sign-in:
- Someone who controls the device and its browser profile can get round the attempt limits.
- They could also copy the PIN hash and guess short PINs away from the device.
- The PBKDF2 cost slows that down; it does not stop it.

**The mitigations:**
- A pass only allows cash sales.
- It lasts hours, and it is renewed online.
- The device key cannot be copied out of the browser.
- Every sale is checked again by the server.
- A failed check is marked for the owners.

**Time.** A device whose clock is wound back far enough could use an expired pass. The device's latest-time memory stops a casual change, not a determined one. The server checks each sale's time against the pass when the sale arrives.

**Revocation** reaches a device only when it reconnects. Until then a stolen till can sell for cash until its passes expire. Those sales are marked if they arrive after the revocation time.

**Local storage** (IndexedDB). It holds no passwords, PINs or tokens. Since 1.31.0 each waiting sale, including any customer first name typed on it, is encrypted with AES-GCM under a key the browser made on that till and will not export. Someone who copies the browser's files to another computer gets unreadable sales. Someone who can run code in the app on the till itself (the same browser profile, signed in to the computer) can still read them, because the app must. The menu is not encrypted; it is not secret. Its limits:
- It can be lost if the browser's data is cleared, the device is lost or broken, or the browser evicts storage when the disk is full.
- The till asks for **persistent storage** and warns when space is low.
- Send waiting sales as soon as possible after an outage.

**For stronger guarantees,** use a managed till: a computer kept for the till, with a locked-down browser profile and full-disk encryption. Or use a local restaurant server (section 12). Browser code alone cannot do better.

---

## 11. App updates

- A new version downloads by itself, then **waits**. The top bar says "A new version of the system is ready".
- **Update now** is disabled while the till has a basket or a payment open.
- An update never touches IndexedDB, so waiting sales and passes stay.
- The local database version (now 2) only ever **adds** stores.
- Closing every window of the app also applies a waiting update.

---

## 12. The kitchen during an outage, and the local network

**Now: printed kitchen tickets (Phase A).** The kitchen works from paper until the till reconnects. When the sales arrive, recent ones appear on the kitchen screen. Older ones are written as already served, so the board is not flooded.

**Not built: a local restaurant server (Phase B).** This would keep the kitchen screen live during an outage.

The design:
- A small computer on the restaurant's network runs a copy of the API with its own database.
- The tills and the kitchen screen talk to it.
- It forwards everything to Render when the internet is back.

What it needs:
- the computer, a UPS for it, and https on the local network (a local certificate trusted by every device);
- a second database to keep in step with the cloud one, with the conflicts that brings;
- someone responsible for keeping it updated and backed up.

That is new hardware, cost and a new failure point, so it needs the owners' decision first. Printed tickets cover the need until then.

**Wi-Fi without internet.** The router can keep the Wi-Fi up when the internet line is down. The tills still cannot reach Render, so they work offline as above. The chip says **Offline** because the *server* is not answering, whatever the Wi-Fi icon shows.

---

## 13. Power cuts

Offline software does not help when the power goes.

**Recommended, for the owners to decide; nothing has been bought:**
- a UPS for the till computer and for the router, so a short cut does not stop sales or lose a sale being saved;
- the thermal printer on the UPS too, or a spare paper receipt book for longer cuts;
- a mobile data hotspot as a second internet line.

**What still works:**

| Situation | What still works |
|---|---|
| **Internet down, power on** | Offline cash sales, receipts, kitchen tickets |
| **Power down, UPS running** | The same, while the UPS lasts |
| **Power down, no UPS** | Nothing electronic. Use paper receipts, and enter them by hand (as a manager) when power returns |

---

## 14. Troubleshooting

| What you see | Why, and what to do |
|---|---|
| "This device has not been registered for offline access" | Register it on **This device** while online |
| "Waiting for an owner" | An owner approves it under **Offline devices** |
| "Offline access is not enabled for this employee" | An owner gives the role **Sell cash at the till when the internet is down** on Roles |
| "Your offline access has expired" | Sign in online and press **Renew** on This device. Do this at the start of each shift |
| "Local authentication has been locked" (too many wrong PINs) | Sign in online once; that clears it |
| "The device's clock is earlier..." | Correct the date and time on the device |
| "This browser cannot do offline sign-in" | It needs https and a current browser. The plain restaurant Wi-Fi address (`http://192.168...`) cannot do offline sign-in |
| Sales stay "waiting" after the internet is back | Sign in online on that till. Check **This device**, then **Send now**. A sale marked as a problem needs a manager |
| An offline sale appears under "Marked for a look" | Read the reason: an expired or revoked pass, a signature mismatch, or sent by a manager for someone else. The sale and its cash are recorded; decide whether anything needs following up |

---

## 15. Files

| File | What it does |
|---|---|
| `backend/app/models/offline.py` | Devices, passes and device events |
| `backend/app/services/offline_pass.py` | The server key, signing and checking passes, device signatures, challenges |
| `backend/app/api/v1/devices.py` | Register, approve, revoke, policy, challenge, pass, report, events, and the check on each offline sale |
| `backend/app/api/v1/offline.py` | Receiving offline sales: idempotent, checked, and kept even when marked |
| `frontend/src/services/offline.ts` | The local database (version 2), waiting sales, sending, reachability |
| `frontend/src/services/offlineDevice.ts` | Device key, passes, PIN, unlock, sale signing, events, reporting, storage |
| `frontend/src/services/appUpdate.ts` | Service worker registration and controlled updates |
| `frontend/src/views/OfflineUnlockView.vue` | The Offline Mode sign-in |
| `frontend/src/views/ThisDeviceView.vue` | Registration, pass, connection, diagnostics |
| `frontend/src/views/OfflineDevicesView.vue` | The owners' and IT's page |
| `frontend/public/sw.js` | Caches the screens; updates wait to be applied |
| `backend/tests/test_offline_devices.py` | 17 API tests: approval, signed passes, impostor keys, permissions, signatures, revocation, duplicates, manager sending, events, policy, outages, diagnostics, re-authorisation, stock guide, opening the till offline |
| `backend/tests/browser/offline_extras.py` | The 1.31.0 additions in a real browser: 8 checks |
| `frontend/src/services/thermal.ts` | Printing straight to a USB serial receipt printer (ESC/POS) |
| `backend/app/services/analytics/sections_c.py` | The Offline selling and outages section of Business analytics |
| `backend/tests/browser/offline_day.py` | The business day in a real browser: 18 checks |

## 16. How it was tested

All on the isolated test server and database. No real email, payment or business data was used.

- **API tests:** `tests/test_offline_devices.py` (12) and the existing `tests/test_offline.py` (12): all pass.
- **The business day,** `tests/browser/offline_day.py` (18 checks, all pass):
  1. Online sign-in, then the till opened.
  2. The device registered, then approved, and a weak PIN refused.
  3. A pass prepared.
  4. The internet cut. The app opened from the service worker's copy, a wrong PIN was refused, and the right PIN unlocked.
  5. Other screens were refused, and electronic payments shown as off.
  6. Two sales taken, with receipts and kitchen tickets printed.
  7. The browser closed and reopened (a restart): the sales were still there, the PIN was asked again, and another sale was taken.
  8. The internet back: the till resumed online and sent everything.
  9. Again with the first reply lost after the server had saved the sale.
  10. The server had exactly five sales, the till's takings rose by exactly five sales, none were marked, and the device reported nothing left.
- **Not tested:**
  - real iPhones, Android phones and thermal printers (the browser engine used is Chromium);
  - hours-long expiry in real time (the expiry rules are tested by the API tests);
  - a real power cut.

This is a local test result, not a statement that the system is ready for production.

---

## 17. Added in 1.31.0

Everything here was partly done in 1.30.0 or listed as left to do.

**Fingerprint or face unlock.**
- On **This device**, a cashier with a pass can add their fingerprint or face (whatever the phone or computer offers: Windows Hello, Touch ID, Android fingerprint).
- At Offline Mode they then press **Use fingerprint or face instead** in place of typing the PIN.
- The PIN still works and is still required to prepare the pass. The fingerprint never leaves the device: the browser only confirms "the same person who set this up is here", and the till checks that answer's signature itself.
- It needs an https address, like the rest of offline sign-in.
- Technical: WebAuthn with a platform authenticator and user verification required. The credential's public key is kept with the pass; on unlock the till checks the challenge, origin, relying-party hash, the user-present and user-verified flags, and the ES256 or RS256 signature. Attempt limits and clock checks are the same as for the PIN.

**Encrypted waiting sales.** See section 10. Sales kept by 1.30.0 are encrypted the first time 1.31.0 starts. A sale the till can no longer read (its key was lost with the browser data) is shown as a problem sale, never silently dropped.

**Sending in the background.** On Chrome and Edge, including Android, the till asks the browser to send waiting sales when the connection returns, even if the app was closed (Background Sync, tag `gb-send-sales`). Limits: Safari and Firefox do not offer this, so there the sales go the next time the app is opened; the browser decides when to run it; and sending still needs a cashier to have signed in online on that till since the outage began, because the server must know who is sending.

**Opening the till offline.** Owners can allow it under **Offline devices**, policy, **Cashiers may open a till while offline** (off by default). With it on, a pass prepared afterwards includes it. A cashier with no open till can then type the opening float and start selling. When the sales arrive, the server opens that till shift with the offline opening time and float. If the cashier already had a till open on the server, the sales go to that one and are marked "already open" for the owners.

**Receipt printer without the print window.** On a computer with Chrome or Edge, a USB thermal printer that shows up as a COM port can be connected once on **This device** (speed and paper width, test print). Receipts and kitchen tickets then print straight to it and the paper is cut. If it is not connected or stops answering, the normal print window is used, so printing never simply fails. Printers that appear only as Windows printers, and network printers, still use the print window. Not tested on a physical printer.

**Stock guide on the till.** The pass carries how many portions of each dish the stock on record allows, at the time it was prepared. Offline, the till shows "About N left" or "None left on record". It is a guide: it does not stop a sale, it does not know about sales on other tills during the outage, and dishes with an ingredient that has no stock record show nothing.

**Outages in Business analytics.** The till records when the server stopped answering and when it came back (gaps under a minute are ignored), and reports it on reconnecting. Business analytics has a new section, **Offline selling and outages**: number of outages, minutes offline, offline sales and their share, how long they took to arrive, and those marked for a look, by day, by till and by device, with a drill-down to the orders taken offline.

**IT view.** IT now sees what each till last reported (service worker, cache, update waiting, storage, unsent events, last sending error, browser and screen), reached from the IT workspace. IT can **Ask for re-authorisation**, which ends every pass on that device so each cashier must prepare again online; it does not revoke the device. Only owners approve, revoke or change the rules.

**Refresh the menu kept on this device** on **This device**, for after a price change.

**Still not done:**
- the local restaurant server (section 12, a proposal);
- Lenco during an outage: Lenco is switched off, and electronic payments stay off offline;
- testing on real phones, a physical receipt printer and a real power cut.

