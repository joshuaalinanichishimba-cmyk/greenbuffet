# Lenco integration plan

**State on 30 November 2026:** foundation built, **switched off** (`LENCO_MODE=off`). Tested only against a fake Lenco inside the test suite. No sandbox or live keys exist; nothing has been sent to Lenco. Lenco does not replace the existing way of taking mobile money by hand with its transaction number; both stay.

## In plain words

When Lenco is switched on, the cashier types the customer's phone number and picks Airtel, MTN or Zamtel. Lenco sends the customer a prompt on their own phone, and the customer approves it there with their own PIN. The till never asks for, sees or stores a PIN.

The sale is marked paid only when this server asks Lenco directly and Lenco says the money arrived, for exactly the right amount. A message posted to the system claiming to be from Lenco is checked for Lenco's signature and then only treated as a reason to go and ask Lenco. Nothing the till's screen says counts as proof of payment.

If money arrives but cannot be put on the order (the customer paid cash meanwhile, or the amount is different), it is held as "needs attention", the people who confirm payments are told, and it is written in the audit log. It is never dropped silently.

## Technically

| Part | Where |
|---|---|
| Settings and start-up checks | `backend/app/core/config.py`: `LENCO_MODE` (`off`, `sandbox`, `live`), `LENCO_API_TOKEN`, `LENCO_BASE_URL`, `LENCO_LIVE_APPROVED`; `Settings._lenco_safe` |
| Client and rules | `backend/app/services/lenco.py`: `initiate`, `fetch_status`, `signature_ok`, `apply`, `to_ngwee`, `clean_phone` |
| Record of each request | `backend/app/models/lenco.py`: `LencoCollection` (unique `reference`, phone kept as last four digits only) |
| Routes | `backend/app/api/v1/lenco.py`: `GET /lenco/status`, `POST /lenco/collections`, `GET /lenco/collections/{id}`, `GET /lenco/collections`, `POST /lenco/webhook` |
| IT status | `backend/app/api/v1/it.py`: Lenco check shows mode, items needing attention and requests waiting over 30 minutes |
| Tests | `backend/tests/test_lenco.py` (11 tests, fake Lenco through `httpx.MockTransport`) |

### Lenco endpoints used

Taken from Lenco's v2 API reference, checked on 30 November 2026:

- `POST {base}/collections/mobile-money` with `amount`, `reference`, `phone`, `operator` (`airtel`, `mtn`, `zamtel` for Zambia), `country` (`zm`), `bearer` (`merchant`). Bearer token authentication.
- `GET {base}/collections/status/{reference}`. Status values: `pending`, `successful`, `failed`, `pay-offline`.
- Live base: `https://api.lenco.co/access/v2`. Lenco's reference does not state a sandbox base address; it must come from Lenco with the sandbox keys and be set as `LENCO_BASE_URL`.
- Webhook signature: `X-Lenco-Signature` is the hex HMAC-SHA512 of the raw body, keyed with the hex SHA-256 of the API token. **To verify against a real sandbox notice before relying on it.**

### Safety rules in the code

1. **Off unless configured.** Every route answers "not switched on" (409, or 404 for the webhook) while `LENCO_MODE=off`.
2. **Start-up refuses unsafe settings, in every environment:** an unknown mode, a missing or short token, sandbox mode pointed at the live address, live mode outside production, live mode without `LENCO_LIVE_APPROVED=approved-by-both-owners`.
3. **No PIN.** The request body forbids unknown fields; a `pin` is refused with 422.
4. **The status API decides.** `apply` acts only on Lenco's status answer, fetched by the server, for our reference. It checks the reference, the currency (ZMW) and the amount converted with `Decimal` to whole ngwee.
5. **Once only.** The collection reference is made from the till's `Idempotency-Key`, so a retried request finds the first one and the customer is asked once. One waiting request per order. The collection row is locked while applying, an `applying` state stops a second writer, and the payment is written through the normal `take_payment` with its own idempotency key. A test runs four simultaneous checks and gets one payment.
6. **The normal payment path.** A confirmed Lenco payment goes through `sales.take_payment` (method `airtel`/`mtn`/`zamtel`, the operator's transaction number as reference, confirmed). Kitchen, stock, books and stamps follow exactly as for any other payment, and a transaction number already used on another order is refused.
7. **Kept, never lost.** The request is saved before Lenco is called. If Lenco cannot be reached it is not marked failed (Lenco may have received it); Check asks again.
8. **No secrets in the browser or logs.** The token stays on the server. Stored answers have the phone number cut to its last four digits.

## Before sandbox testing (needs the owners)

- [ ] Lenco sandbox account and keys, and the sandbox base address, from Lenco.
- [ ] Put `LENCO_MODE=sandbox`, `LENCO_API_TOKEN`, `LENCO_BASE_URL` in the server's `.env` only (never in GitHub, never in a screenshot).
- [ ] Register the webhook address with Lenco (needs a public HTTPS address: Stage 29).
- [ ] Build the till button and a review list for items needing attention, against real sandbox answers.
- [ ] Confirm the signature scheme with a real sandbox notice; confirm `pay-offline` behaviour with each network.
- [ ] Decide whether Lenco's fee is borne by the business (`bearer=merchant`, the current choice) or the customer.
- [ ] Settlement: match Lenco settlements to the bank through Bank reconciliation (a Lenco account tied to its own ledger account).

## Before live payments (needs both owners' written approval)

- [ ] All sandbox items above done and tested on the restaurant's own devices.
- [ ] Production deployed with HTTPS and the webhook reachable.
- [ ] Live keys entered by the owners on the server; `LENCO_LIVE_APPROVED=approved-by-both-owners` set only after their approval.
- [ ] A small live test payment and refund, reconciled to the bank statement.
