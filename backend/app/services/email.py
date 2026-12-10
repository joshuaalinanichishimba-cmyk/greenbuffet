"""Sending email, and the one-time codes and links that go by email.

Sending is plain SMTP, so any provider works: Gmail with an App Password to
start, then a business mailbox or a transactional service (Resend, Brevo,
Postmark, Amazon SES all offer SMTP) once the restaurant has its own domain.
Changing provider is a change to `.env`, not to the code.

Codes are six digits from the operating system's secure random source. Only
an HMAC of each code (keyed with the server's secret) is stored, so a copy of
the database does not reveal live codes. Every message is logged without its
body: who, why, whether it went.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import smtplib
import ssl
import time
from urllib.parse import quote
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage as Mime
from email.utils import formataddr, make_msgid
from pathlib import Path

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.access import EmailChallenge, EmailMessage, User

CODE_MINUTES = 5          # sign-in and address codes
RESET_MINUTES = 5         # password reset links: long enough to open the email, short enough to be useless if it leaks
MAX_TRIES = 5             # wrong codes before a challenge is spent
RESEND_SECONDS = 60       # between two codes for the same purpose
MAX_PER_15_MIN = 4        # codes per person per purpose in 15 minutes: the first and three resends
RESETS_PER_HOUR = 3       # password reset links per account per hour
BREVO_URL = "https://api.brevo.com/v3/smtp/email"


def now() -> datetime:
    return datetime.now(timezone.utc)


def configured() -> bool:
    mode = settings.EMAIL_MODE.lower()
    if mode == "smtp":
        return bool(settings.SMTP_HOST and settings.SMTP_USER and settings.SMTP_PASSWORD and from_address())
    if mode == "brevo":
        return bool(len(settings.BREVO_API_KEY.strip()) >= 20 and from_address())
    if mode == "file":
        return settings.ENVIRONMENT in ("development", "test") and bool(settings.EMAIL_FILE_DIR)
    return False


def from_address() -> str:
    return settings.EMAIL_FROM or settings.SMTP_USER


def status() -> dict:
    """For the IT workspace. Never includes the password."""
    mode = settings.EMAIL_MODE.lower()
    return {
        "configured": configured(), "mode": mode,
        "host": settings.SMTP_HOST if mode == "smtp" else "api.brevo.com" if mode == "brevo" else "",
        "from": from_address() if mode in ("smtp", "brevo") else "",
        "test_recipient": settings.email_test_recipient,
    }


def mask(email: str | None) -> str:
    """j***@gmail.com: enough to recognise, not enough to harvest."""
    if not email:
        return "no email"
    name, _, domain = email.partition("@")
    return (name[:1] + "***@" + domain) if domain else "***"


class EmailNotSent(Exception):
    pass


FOOTER = "\n\n-- \nThe Green Buffet\nThis is an automatic message from the restaurant's system.\n"

# Delivery states, in the order a message moves through them. Only the
# provider's own events can move a message past "accepted".
FINAL = {"delivered", "bounced", "blocked", "spam", "failed", "invalid", "skipped", "written"}
CHECK_EVERY_SECONDS = 20     # between two delivery checks of one message
TEST_EMAILS_PER_10_MIN = 3


def _reset_html(text: str) -> str | None:
    """An email-client-safe reset message, not used for any other notification.

    The secret stays only in the button and fallback href; HTML escaping
    prevents user-controlled names from becoming markup.
    """
    import html
    import re
    match = re.search(r"https://[^\\s<>]+/reset-password#token=[^\\s<>]+", text)
    if not match:
        return None
    url = html.escape(match.group(0), quote=True)
    greeting = text.split("\\n", 1)[0].strip()
    if not greeting.startswith("Hello ") or len(greeting) > 100:
        greeting = "Hello,"
    greeting = html.escape(greeting)
    return (
        '<!doctype html><html lang="en"><head><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="color-scheme" content="light"></head>'
        '<body style="margin:0;padding:0;background:#f4f7f3;font-family:Arial,Helvetica,sans-serif;color:#173225">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#f4f7f3">'
        '<tr><td align="center" style="padding:32px 12px">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        'style="max-width:560px;background:#ffffff;border:1px solid #d8e7dc;border-radius:14px">'
        '<tr><td style="background:#14532d;color:white;padding:24px 28px;font-size:19px;font-weight:bold;'
        'letter-spacing:.4px">THE GREEN BUFFET</td></tr>'
        '<tr><td style="padding:30px 28px 12px">'
        '<h1 style="font-size:25px;line-height:1.25;margin:0 0 24px;color:#153826">Reset your password</h1>'
        f'<p style="font-size:16px;line-height:1.6;margin:0 0 14px">{greeting}</p>'
        '<p style="font-size:16px;line-height:1.6;margin:0 0 26px">'
        'We received a request to reset the password for your Green Buffet account.</p>'
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%"><tr>'
        f'<td align="center" bgcolor="#218642" style="border-radius:9px"><a href="{url}" '
        'style="display:block;padding:16px 20px;background:#218642;border-radius:9px;'
        'color:white;text-decoration:none;font-size:17px;font-weight:bold">'
        'Reset password</a></td></tr></table>'
        f'<p style="font-size:14px;line-height:1.6;margin:24px 0 12px;color:#485a4e">'
        'This link can only be used once and expires in {RESET_MINUTES} minutes.</p>'
        '<p style="font-size:13px;line-height:1.6;color:#485a4e;margin:0 0 8px">'
        'If the button does not work, open this secure link in your browser:</p>'
        f'<p style="font-size:12px;line-height:1.6;overflow-wrap:anywhere;word-break:break-word;margin:0 0 24px">'
        f'<a style="color:#176b37" href="{url}">{url}</a></p>'
        '<hr style="border:0;border-top:1px solid #e1ebe3;margin:0 0 20px">'
        '<p style="font-size:14px;line-height:1.6;margin:0 0 18px">'
        'If you did not request this, you can safely ignore this email. Your password has not changed.</p>'
        '</td></tr>'
        '<tr><td style="background:#eff6f0;padding:18px 28px;color:#476150;'
        'font-size:12px;line-height:1.6">'
        'This is an automated Green Buffet security message. Nobody at the restaurant '
        'will ask you for your password or verification code.</td></tr>'
        '</table></td></tr></table></body></html>'
    )


def _html(text: str) -> str:
    reset_email = _reset_html(text)
    if reset_email is not None:
        return reset_email
    """The same words as the plain text, in the restaurant's colours: a green
    band with the name, the message, and a quiet footer. Addresses become
    links; a line that is only a code is shown large. No images or tracking."""
    import html
    import re
    body = []
    for para in text.strip().split("\n\n"):
        lines = []
        for line in para.split("\n"):
            safe = html.escape(line)
            safe = re.sub(r"(https://[^\s<]+)", r'<a href="\1" style="color:#1f7a3a;word-break:break-all">\1</a>', safe)
            m = re.fullmatch(r"(Your code is: )(\d{6})", line.strip())
            if m:
                safe = (f'{html.escape(m.group(1))}<span style="font-size:28px;font-weight:800;letter-spacing:6px;'
                        f'color:#14532d">{m.group(2)}</span>')
            lines.append(safe)
        body.append(f'<p style="margin:0 0 14px">{"<br>".join(lines)}</p>')
    return (
        '<!doctype html><html><body style="margin:0;background:#f4f1ea;font-family:Arial,Helvetica,sans-serif;color:#1f2a22">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f4f1ea;padding:24px 12px">'
        '<tr><td align="center"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="max-width:560px;background:#ffffff;border-radius:14px;overflow:hidden;border:1px solid #e3dccd">'
        '<tr><td style="background:#14532d;color:#ffffff;padding:18px 24px;font-size:18px;font-weight:800;letter-spacing:1px">'
        'THE GREEN BUFFET</td></tr>'
        f'<tr><td style="padding:24px;font-size:15px;line-height:1.5">{"".join(body)}</td></tr>'
        '<tr><td style="padding:14px 24px;background:#f7f5ef;color:#6b6b60;font-size:12px">'
        "An automatic message from The Green Buffet's system. Nobody at the restaurant will ever ask you for a "
        "code or your password.</td></tr></table></td></tr></table></body></html>"
    )


def is_test_address(db: Session, address: str) -> bool:
    """A made-up address that no person reads: a demo account's, or one on a
    domain listed in EMAIL_TEST_DOMAINS. Only these are redirected in sandbox
    testing; a "confirmed" flag in the database is not proof of a mailbox."""
    address = address.strip().lower()
    domain = address.rpartition("@")[2]
    listed = {d.strip().lower() for d in settings.EMAIL_TEST_DOMAINS.split(",") if d.strip()}
    if domain in listed or any(domain.endswith("." + d) for d in listed):
        return True
    owner = db.scalar(select(User).where(func.lower(User.email) == address))
    return bool(owner and owner.created_by == "demo")


def _category(status_code: int, body: str) -> str:
    low = body.lower()
    if status_code in (401, 403):
        return "provider_auth"        # key wrong, disabled or not allowed to send
    if status_code == 429:
        return "rate_limited"
    if status_code == 402 or "credit" in low:
        return "account_limit"
    if "sender" in low:
        return "sender_not_valid"
    if status_code >= 500:
        return "provider_error"
    return "provider_rejected"


def send(db: Session, to: str, subject: str, text: str, purpose: str) -> None:
    """Sends one email and logs the attempt with its evidence. Raises
    EmailNotSent. The log keeps who, why and what the provider said: never the
    body, a code, a link or the key."""
    started = time.perf_counter()
    mode = settings.EMAIL_MODE.lower()
    # Code emails never carry the code in the subject (subjects are kept by
    # the provider's logs); the log keeps a description of every subject.
    logged = subject if purpose in ("alert", "test", "reset", "notice", "invite") else {
        "sign_in": "Sign-in code", "verify": "Address confirmation code", "change_old": "Email change code (old address)",
        "change_new": "Email change code (new address)"}.get(purpose, purpose)
    entry = EmailMessage(at=now(), to=to[:160], purpose=purpose[:20], subject=logged[:160], status="failed",
                         provider=mode, delivery="queued", correlation_id=secrets.token_hex(6), attempts=0)
    db.add(entry)
    if not configured():
        entry.status, entry.delivery, entry.failure = "skipped", "skipped", "not_configured"
        entry.error = "Email is not set up on this server"
        db.flush()
        raise EmailNotSent("Email is not set up yet, so the code cannot be sent. Ask IT.")
    redirect = settings.email_test_recipient
    if redirect and is_test_address(db, to):
        # Sandbox testing: mail for made-up addresses goes to one test inbox,
        # clearly marked with the account it was for. Real addresses are not
        # touched.
        owner_of = db.scalar(select(User).where(func.lower(User.email) == to.lower()))
        who = f"{owner_of.name} ({owner_of.role.label})" if owner_of else to
        subject = f"[SANDBOX TEST for {to}] {subject}"
        text = (f"SANDBOX TEST EMAIL\nThis message was meant for {who}, {to}.\n"
                f"Event: {purpose.replace('_', ' ')}. It came to this inbox because {to} is a made-up "
                f"test address that nobody reads.\n\n" + text)
        to = redirect
        entry.redirected = True
    message = Mime()
    message["From"] = formataddr((settings.EMAIL_FROM_NAME, from_address()))
    message["To"] = to
    message["Subject"] = subject
    message["Message-ID"] = make_msgid(domain=from_address().partition("@")[2] or "greenbuffet.local")
    message["X-Correlation-ID"] = entry.correlation_id
    message.set_content(text + FOOTER)
    message.add_alternative(_html(text), subtype="html")
    try:
        if mode == "brevo":
            import httpx
            payload = {"sender": {"name": settings.EMAIL_FROM_NAME, "email": from_address()},
                       "to": [{"email": to}], "subject": subject, "htmlContent": _html(text),
                       "textContent": text + FOOTER,
                       "headers": {"X-Correlation-ID": entry.correlation_id},
                       "tags": [f"gb-{purpose[:20]}"]}
            r = None
            for attempt in (1, 2):
                entry.attempts = attempt
                try:
                    r = httpx.post(BREVO_URL, timeout=20, headers=_brevo_headers(), json=payload)
                except httpx.TransportError as exc:
                    # A network failure: once more, then give up (a person can ask again).
                    if attempt == 2:
                        entry.failure = "network"
                        raise RuntimeError(f"Could not reach Brevo: {type(exc).__name__}") from exc
                    time.sleep(1)
                    continue
                if r.status_code >= 500 and attempt == 1:
                    time.sleep(1)
                    continue
                break
            if r is None or r.status_code >= 300:
                code, body = (r.status_code, r.text) if r is not None else (0, "")
                entry.failure = _category(code, body)
                # Brevo's own words help IT; the key is never in them.
                raise RuntimeError(f"Brevo answered {code}: {body[:200]}")
            try:
                entry.message_id = str(r.json().get("messageId", ""))[:160]
            except ValueError:
                entry.message_id = ""
            entry.delivery = "accepted"
        elif mode == "file":
            folder = Path(settings.EMAIL_FILE_DIR)
            folder.mkdir(parents=True, exist_ok=True)
            entry.attempts = 1
            (folder / f"{int(time.time() * 1000)}-{secrets.token_hex(3)}.eml").write_bytes(bytes(message))
            entry.delivery, entry.message_id = "written", str(message["Message-ID"])[:160]
        else:
            entry.attempts = 1
            context = ssl.create_default_context()
            if settings.SMTP_PORT == 465:
                with smtplib.SMTP_SSL(settings.SMTP_HOST, settings.SMTP_PORT, timeout=20, context=context) as smtp:
                    smtp.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
                    smtp.send_message(message)
            else:
                with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=20) as smtp:
                    smtp.starttls(context=context)
                    smtp.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
                    smtp.send_message(message)
            # SMTP gives no delivery events: accepted by the server is all that is known.
            entry.delivery, entry.message_id = "accepted", str(message["Message-ID"])[:160]
        entry.status = "sent"
    except Exception as exc:
        from app.services.ops import clean
        entry.error = clean(f"{type(exc).__name__}: {exc}", 300)
        entry.delivery = "failed"
        entry.failure = entry.failure or ("smtp" if mode == "smtp" else "unknown")
        db.flush()
        raise EmailNotSent("The email could not be sent just now. Try again in a minute, or ask IT.") from exc
    finally:
        entry.ms = int((time.perf_counter() - started) * 1000)
    db.flush()


def _brevo_headers() -> dict:
    return {"api-key": settings.BREVO_API_KEY.strip(), "accept": "application/json",
            "content-type": "application/json"}


# Brevo's event names, mapped to what IT needs to know. The worst event wins.
_EVENT_STATE = [
    ("hardBounces", "bounced"), ("hard_bounce", "bounced"), ("invalid", "invalid"), ("blocked", "blocked"),
    ("spam", "spam"), ("softBounces", "deferred"), ("soft_bounce", "deferred"), ("deferred", "deferred"),
    ("delivered", "delivered"), ("opened", "delivered"), ("clicks", "delivered"), ("requests", "accepted"),
    ("request", "accepted"),
]


def check_delivery(db: Session, entry: EmailMessage, force: bool = False) -> EmailMessage:
    """Asks Brevo what happened to one accepted message, by its message id.
    Moves it to delivered / bounced / blocked / spam / deferred only on
    Brevo's own events. Never claims delivery without one."""
    if settings.EMAIL_MODE.lower() != "brevo" or not entry.message_id or entry.delivery in FINAL - {"delivered"}:
        return entry
    if entry.delivery == "delivered" and not force:
        return entry
    if entry.checked_at and not force and (now() - entry.checked_at).total_seconds() < CHECK_EVERY_SECONDS:
        return entry
    import httpx
    entry.checked_at = now()
    try:
        r = httpx.get("https://api.brevo.com/v3/smtp/statistics/events", timeout=15, headers=_brevo_headers(),
                      params={"messageId": entry.message_id, "limit": 50, "sort": "desc"})
    except httpx.TransportError:
        db.flush()
        return entry
    if r.status_code >= 300:
        db.flush()
        return entry
    try:
        events = [str(e.get("event", "")) for e in (r.json().get("events") or [])]
    except ValueError:
        events = []
    for name, state in _EVENT_STATE:
        if name in events:
            entry.delivery = state
            if state in ("bounced", "blocked", "spam", "invalid"):
                entry.failure = state
            break
    db.flush()
    return entry


def provider_check() -> dict:
    """Whether the provider accepts the key and knows the sender. No message
    is sent. Never returns the key."""
    mode = settings.EMAIL_MODE.lower()
    out = {"mode": mode, "reachable": None, "key_valid": None, "sender_known": None, "detail": ""}
    if mode != "brevo":
        out["detail"] = "Delivery checks are available with Brevo only." if mode == "smtp" else "Email is off."
        return out
    if not configured():
        out["detail"] = "Brevo key or sender address is missing."
        return out
    import httpx
    try:
        acct = httpx.get("https://api.brevo.com/v3/account", timeout=15, headers=_brevo_headers())
        out["reachable"] = True
        out["key_valid"] = acct.status_code == 200
        if acct.status_code != 200:
            out["detail"] = f"Brevo refused the key ({acct.status_code})."
            return out
        senders = httpx.get("https://api.brevo.com/v3/senders", timeout=15, headers=_brevo_headers())
        if senders.status_code == 200:
            known = {str(s.get("email", "")).lower(): bool(s.get("active", True))
                     for s in (senders.json().get("senders") or [])}
            domain = from_address().lower().rpartition("@")[2]
            out["sender_known"] = known.get(from_address().lower(), False) or any(
                e.endswith("@" + domain) for e in known)
            out["detail"] = ("Key accepted; sender address is set up in Brevo." if out["sender_known"] else
                             "Key accepted, but the sender address is not set up in Brevo (Senders, Domains).")
        else:
            out["detail"] = "Key accepted; could not read the sender list."
    except httpx.TransportError as exc:
        out["reachable"] = False
        out["detail"] = f"Could not reach Brevo ({type(exc).__name__})."
    return out


# ---- codes and links ---------------------------------------------------------

def _hash(value: str) -> str:
    return hmac.new(settings.JWT_SECRET.encode(), value.encode(), hashlib.sha256).hexdigest()


def _open(db: Session, user: User, purpose: str) -> list[EmailChallenge]:
    return list(db.scalars(select(EmailChallenge).where(
        EmailChallenge.user_id == user.id, EmailChallenge.purpose == purpose,
        EmailChallenge.used_at.is_(None), EmailChallenge.cancelled_at.is_(None))).all())


def issue(db: Session, user: User, purpose: str, email: str, group_id: str = "",
          link: bool = False, resend: bool = False) -> tuple[EmailChallenge, str]:
    """A new code (or link token) for one purpose. Cancels earlier ones and
    refuses if asked for too often. Returns the challenge and the secret,
    which goes into the email and nowhere else."""
    moment = now()
    # Codes that were entered correctly do not count: signing in again a
    # minute after a good sign-in is not asking for a resend.
    recent = db.scalars(select(EmailChallenge).where(
        EmailChallenge.user_id == user.id, EmailChallenge.purpose == purpose,
        EmailChallenge.used_at.is_(None),
        EmailChallenge.created_at >= moment - timedelta(minutes=15))).all()
    if purpose == "reset":
        hour = db.scalar(select(func.count(EmailChallenge.id)).where(
            EmailChallenge.user_id == user.id, EmailChallenge.purpose == "reset",
            EmailChallenge.created_at >= moment - timedelta(hours=1))) or 0
        if hour >= RESETS_PER_HOUR:
            raise TooSoon("Too many reset links asked for. Wait an hour, or ask an owner for a temporary password.")
    if len(recent) >= MAX_PER_15_MIN:
        raise TooSoon("Too many codes asked for. Wait 15 minutes and try again.")
    if recent and (moment - max(r.created_at for r in recent)).total_seconds() < RESEND_SECONDS and (resend or not group_id):
        wait = RESEND_SECONDS - int((moment - max(r.created_at for r in recent)).total_seconds())
        raise TooSoon(f"A code was sent a moment ago. You can ask for another in {wait} seconds.")
    for old in _open(db, user, purpose):
        old.cancelled_at = moment
    secret = secrets.token_urlsafe(32) if link else f"{secrets.randbelow(1_000_000):06d}"
    challenge = EmailChallenge(
        user_id=user.id, purpose=purpose, email=email, code_hash=_hash(secret), created_at=moment,
        expires_at=moment + timedelta(minutes=RESET_MINUTES if link else CODE_MINUTES), group_id=group_id)
    db.add(challenge)
    db.flush()
    return challenge, secret


class TooSoon(Exception):
    pass


class CodeProblem(Exception):
    pass


def check(db: Session, challenge: EmailChallenge | None, code: str) -> None:
    """Uses up the challenge if the code is right; otherwise counts the try.
    Raises CodeProblem with a message the person can act on.

    The challenge row is locked first, so two requests with the same code at
    the same moment are checked one after the other: the second finds it used."""
    if challenge is not None:
        challenge = db.scalar(select(EmailChallenge).where(EmailChallenge.id == challenge.id)
                              .with_for_update().execution_options(populate_existing=True))
    code = (code or "").strip().replace(" ", "")
    if challenge is None or challenge.cancelled_at is not None:
        raise CodeProblem("That code has been replaced by a newer one. Use the latest email.")
    if challenge.used_at is not None:
        raise CodeProblem("That code has already been used.")
    if challenge.expires_at <= now():
        raise CodeProblem("That code has expired. Ask for a new one.")
    if challenge.attempts >= MAX_TRIES:
        raise CodeProblem("Too many wrong codes. Ask for a new one.")
    if not hmac.compare_digest(challenge.code_hash, _hash(code)):
        challenge.attempts += 1
        db.flush()
        left = MAX_TRIES - challenge.attempts
        raise CodeProblem("That code is not right." + (f" {left} tries left." if left else " Ask for a new one."))
    challenge.used_at = now()
    db.flush()


def find_link(db: Session, token: str, purpose: str = "reset") -> EmailChallenge | None:
    return db.scalar(select(EmailChallenge).where(
        EmailChallenge.code_hash == _hash(token or ""), EmailChallenge.purpose == purpose))


def cancel_all(db: Session, user: User) -> None:
    db.execute(update(EmailChallenge).where(
        EmailChallenge.user_id == user.id, EmailChallenge.used_at.is_(None),
        EmailChallenge.cancelled_at.is_(None)).values(cancelled_at=now()))


# ---- the messages ----------------------------------------------------------------

def send_code(db: Session, user: User, purpose: str, email: str, code: str) -> None:
    what = {
        "sign_in": ("Your sign-in code", "Someone (we hope you) is signing in to The Green Buffet with your password."),
        "verify": ("Confirm your email address", "This confirms that this address belongs to you."),
        "change_old": ("Confirm changing your email address",
                       "Someone asked to move your Green Buffet account to a different email address."),
        "change_new": ("Confirm your new email address", "This confirms the new address for your Green Buffet account."),
    }[purpose]
    # The code is in the body only: subjects are kept in the provider's logs.
    send(db, email, what[0], (
        f"Hello {user.name.split()[0]},\n\n{what[1]}\n\nYour code is: {code}\n\n"
        f"It works once, for {CODE_MINUTES} minutes. Never tell this code to anyone, "
        "including staff or IT: nobody at the restaurant will ever ask for it.\n\n"
        "If you did not ask for this, change your password and tell an owner."), purpose)


def send_reset(db: Session, user: User, token: str) -> None:
    # The token goes after a "#": browsers never send that part to a server,
    # so it cannot end up in a web server's log or a proxy's.
    link = f"{settings.APP_URL.rstrip('/')}/reset-password#token={token}"
    send(db, user.email, "Reset your Green Buffet password", (
        f"Hello {user.name.split()[0]},\n\nSomeone asked to reset the password for this account.\n\n"
        f"Choose a new password here (the link works once, for {RESET_MINUTES} minutes):\n{link}\n\n"
        "If you did not ask for this, ignore this email; your password has not changed."), "reset")


def send_invite(db: Session, user: User, code: str, made_by: str, hours: int) -> None:
    """An owner invitation (1.41.0). The code rides after a "#" so it never
    reaches a server log; the person chooses their own password with it."""
    account = user.email or ""
    link = f"{settings.APP_URL.rstrip('/')}/activate#account={quote(account)}&code={quote(code)}"
    send(db, account, "Your Green Buffet owner account", (
        f"Hello {user.name.split()[0]},\n\n{made_by} has set up an owner account for you at The Green Buffet.\n\n"
        f"Open this link to choose your own password (it works once, for {hours} hours):\n{link}\n\n"
        "Nobody else knows or will ever be told your password. After this, signing in also asks for a "
        "code sent to this address.\n\nIf you did not expect this, ignore this email and tell the restaurant."),
        "invite")


# ---- security notices off the request path -------------------------------------------
# A notice (password changed, new device, ...) is told to the person but the
# action never waits on it: with Brevo a send takes 0.5–2 s, which was most of
# a sign-in's time on the free server. Notices are queued on the request's
# database session and handed, only once that session commits, to one
# background worker that sends them in order with its own session. If the
# request rolls back, its notices are dropped (nothing happened to tell).
# In "file" mode (tests and local work) they are sent inline as before, so
# tests can read them straight away.
import queue as _queue  # noqa: E402
import threading as _threading  # noqa: E402

_outbox: "_queue.Queue[tuple[str, str, str, str]]" = _queue.Queue(maxsize=500)
_worker: _threading.Thread | None = None
_worker_lock = _threading.Lock()


def _background() -> bool:
    return settings.EMAIL_MODE.lower() in ("brevo", "smtp")


def _run_outbox() -> None:
    from app.core.database import SessionLocal
    while True:
        to, subject, text, purpose = _outbox.get()
        db = SessionLocal()
        try:
            send(db, to, subject, text, purpose)
            db.commit()
        except EmailNotSent:
            db.commit()          # keep the logged failure for IT
        except Exception:        # never let one message stop the worker
            db.rollback()
        finally:
            db.close()
            _outbox.task_done()


def _start_worker() -> None:
    global _worker
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = _threading.Thread(target=_run_outbox, name="email-outbox", daemon=True)
            _worker.start()


def _flush_pending(session: Session) -> None:
    pending = session.info.pop("gb_outbox", [])
    if not pending:
        return
    _start_worker()
    for item in pending:
        try:
            _outbox.put_nowait(item)
        except _queue.Full:
            pass


def _drop_pending(session: Session) -> None:
    session.info.pop("gb_outbox", None)


def _notify(db: Session, to: str | None, subject: str, text: str) -> None:
    """Sends a security notice: after the commit, in the background, when a
    real provider is set up; straight away otherwise. Never fails the caller.
    An account without an email address (1.40.0) gets its notices on screen
    only."""
    if not to:
        return
    if not _background():
        try:
            send(db, to, subject, text, "alert")
        except EmailNotSent:
            pass
        return
    from sqlalchemy import event
    if "gb_outbox" not in db.info:
        db.info["gb_outbox"] = []
        if not db.info.get("gb_outbox_hooked"):
            db.info["gb_outbox_hooked"] = True
            event.listen(db, "after_commit", _flush_pending)
            event.listen(db, "after_rollback", _drop_pending)
    db.info["gb_outbox"].append((to, subject, text, "alert"))


def send_alert(db: Session, user: User, title: str, body: str) -> None:
    """A security notice by email, if the person has a confirmed address. Never fails the caller."""
    if not user.email_verified_at or not configured():
        return
    _notify(db, user.email, f"Security notice: {title}",
            f"Hello {user.name.split()[0]},\n\n{title}.\n{body}\n\n"
            "If this was not you, change your password and tell an owner straight away.")


def _where(where: str) -> str:
    return where or "not known (this address gives no location)"


def send_new_device(db: Session, user: User, device: str, browser: str, when: str, ip: str, token: str,
                    owners_told: bool = False, where: str = "") -> None:
    """Tells a person their account was just signed in to from a device it had
    not used before, with a one-tap way to shut it out. Never fails the caller."""
    if not user.email_verified_at or not configured():
        return
    link = f"{settings.APP_URL.rstrip('/')}/not-me#token={token}"
    _notify(db, user.email, "New sign-in to your Green Buffet account", (
        f"Hello {user.name.split()[0]},\n\nYour account was just signed in to from a device it has not used before:\n\n"
        f"  Device: {device}, {browser}\n  When: {when} (Lusaka time)\n  Network address: {ip or 'unknown'}\n"
        f"  Approximate location: {_where(where)}\n"
        "  Result: signed in\n  Why you are told: this device has not signed in to your account before\n\n"
        "If this was you, there is nothing to do.\n\n"
        f"If it was NOT you, open this link. It signs out every device at once, including that one, "
        f"and asks for a new password (it works once, for 48 hours):\n{link}\n\n"
        + ("The owners have been told about this sign-in as well." if owners_told else
           "Never share your password or sign-in codes. Green Buffet staff will never ask for them.")))


def send_sign_in_notice(db: Session, user: User, device: str, browser: str, when: str, ip: str,
                        token: str, why: str, result: str = "signed in", where: str = "") -> None:
    """A sign-in notice to the account's own person: every sign-in when they
    asked for that, or a sign-in that looked suspicious. Never fails the caller."""
    if not user.email_verified_at or not configured():
        return
    link = f"{settings.APP_URL.rstrip('/')}/not-me#token={token}"
    _notify(db, user.email, "Sign-in to your Green Buffet account", (
        f"Hello {user.name.split()[0]},\n\nYour account was just signed in to.\n\n"
        f"  Device: {device}, {browser}\n  When: {when} (Lusaka time)\n  Network address: {ip or 'unknown'}\n"
        f"  Approximate location: {_where(where)}\n"
        f"  Result: {result}\n  Why you are told: {why}\n\n"
        "If this was you, there is nothing to do.\n\n"
        f"If it was NOT you, open this link. It signs out every device at once and asks for a new password "
        f"(it works once, for 48 hours):\n{link}"))


def send_owner_alert(db: Session, owner: User, title: str, body: str) -> None:
    """A security notice about someone else's account, to an owner. Never fails the caller."""
    if not owner.email_verified_at or not configured():
        return
    _notify(db, owner.email, f"Security notice: {title}",
            f"Hello {owner.name.split()[0]},\n\n{title}.\n{body}\n\n"
            "You can see every account's sign-ins under Team, and end a person's sessions from there.")
