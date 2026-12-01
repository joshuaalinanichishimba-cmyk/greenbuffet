"""Explains why an email did not arrive, for scripts\\email-why.ps1.

    python -m app.email_why someone@example.com

Run on the server computer by an owner or IT. It looks at three things, in
the order that usually explains a missing email:

  1. Is this computer set up to send email at all?
  2. Does that address belong to an active account, and is it confirmed?
     Reset links only ever go to confirmed addresses.
  3. What happened to the last emails to that address: sent, failed (with
     the mail server's reason) or never tried.

It prints no password, no code and no link, and changes nothing. Because it
says whether an address has an account, it is a server-side tool only; the
sign-in screen never says so.
"""
import sys
from datetime import timedelta, timezone

from sqlalchemy import func, select

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.access import EmailChallenge, EmailMessage, User
from app.services import email as mail

LUSAKA = timezone(timedelta(hours=2))
# Addresses made by the starter scripts. They are not real mailboxes.
PLACEHOLDER_DOMAINS = ("greenbuffet.zm", "example.com", "test.zm")


def when(moment) -> str:
    return moment.astimezone(LUSAKA).strftime("%d %b %H:%M") if moment else "-"


def main() -> int:
    if len(sys.argv) != 2 or "@" not in sys.argv[1]:
        print("Usage: python -m app.email_why someone@example.com")
        return 2
    address = sys.argv[1].strip().lower()
    reasons: list[str] = []

    print("")
    print("  1. Sending from this computer")
    mode = settings.EMAIL_MODE.strip().lower() or "off"
    print(f"     EMAIL_MODE : {mode}")
    if mode == "smtp":
        print(f"     Server     : {settings.SMTP_HOST or '(missing)'}:{settings.SMTP_PORT}")
        print(f"     Sends as   : {mail.from_address() or '(missing)'}")
        print(f"     Password   : {'set' if settings.SMTP_PASSWORD else '(missing)'}")
    print(f"     Links open : {settings.APP_URL}")
    if mode == "off":
        reasons.append("Email is switched off on this computer (EMAIL_MODE=off), so nothing is ever sent. "
                       "Run .\\scripts\\email-setup.ps1 to switch it on.")
    elif mode == "file":
        reasons.append(f"Email is being written to files in {settings.EMAIL_FILE_DIR or '(no folder)'} "
                       "instead of being sent (EMAIL_MODE=file). Run .\\scripts\\email-setup.ps1.")
    elif not mail.configured():
        reasons.append("The email settings in backend\\.env are incomplete. Run .\\scripts\\email-setup.ps1 again.")

    with SessionLocal() as db:
        print("")
        print(f"  2. The account for {address}")
        user = db.scalar(select(User).where(func.lower(User.email) == address))
        if not user:
            print("     No account uses this address.")
            reasons.append("No account uses this address, so nothing is sent to it. Check the spelling, or "
                           "see which address the person signs in with under Setup, Team.")
        else:
            print(f"     Name       : {user.name}")
            print(f"     Active     : {'yes' if user.is_active else 'no (suspended or archived)'}")
            print(f"     Confirmed  : {'yes, ' + when(user.email_verified_at) if user.email_verified_at else 'NO'}")
            if not user.is_active:
                reasons.append("The account is not active, so no reset link is sent.")
            if not user.email_verified_at:
                reasons.append("The address has never been confirmed, so reset links are not sent to it. "
                               "The person signs in (an owner can give a temporary password from Team) and "
                               "presses Send me a code on My profile to confirm it.")
        if address.split("@")[-1] in PLACEHOLDER_DOMAINS:
            reasons.append(f"{address} is a made-up starter address, not a real mailbox, so nothing can "
                           "arrive there. The person signs in and changes it to their real email on My profile; a code "
                           "goes to the new address and confirms it.")

        print("")
        print("  3. The last emails to this address")
        rows = db.scalars(select(EmailMessage).where(func.lower(EmailMessage.to) == address)
                          .order_by(EmailMessage.at.desc()).limit(6)).all()
        if not rows:
            print("     None were ever tried.")
        for r in rows:
            line = f"     {when(r.at)}  {r.purpose:<10} {r.status}"
            if r.error:
                line += f"  ({r.error})"
            print(line)
        if rows and rows[0].status == "failed":
            reasons.append(f"The last email failed: {rows[0].error or 'no reason given'}. "
                           f"Run .\\scripts\\email-setup.ps1 to test the mailbox step by step.")
        if rows and rows[0].status == "sent" and not reasons:
            reasons.append("The mail server accepted the last email. Look in the spam or promotions folder, "
                           "and search the inbox for 'Green Buffet'. Gmail can take a minute or two.")

        if user:
            last = db.scalar(select(EmailChallenge).where(EmailChallenge.user_id == user.id,
                                                          EmailChallenge.purpose == "reset")
                             .order_by(EmailChallenge.created_at.desc()))
            if last:
                state = ("used" if last.used_at else "replaced by a newer one" if last.cancelled_at
                         else "expired" if last.expires_at <= mail.now() else "still usable")
                print(f"     Last reset link made {when(last.created_at)}, {state}.")

    print("")
    print("  Why")
    for reason in reasons or ["Nothing stands in the way. Ask for the link again and check spam."]:
        print(f"   - {reason}")
    print("")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # the database is the usual cause; say so plainly
        from sqlalchemy.exc import OperationalError
        if isinstance(exc, OperationalError):
            print("  The database cannot be reached, so the account and email log cannot be checked. "
                  "Run .\\scripts\\status.ps1 to see why.")
            sys.exit(1)
        raise
