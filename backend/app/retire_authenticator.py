"""Reports which accounts still depend on the retired authenticator app.

    python -m app.retire_authenticator

Counts only, never names or addresses, so it is safe in a hosting log. Each
account still on the app moves to emailed codes by itself at its next sign-in
if its email address is confirmed (auth._retire_app); an account without a
confirmed address keeps the app until the person confirms one, so nobody is
locked out. Changes nothing.
"""
from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.models.access import User


def main() -> int:
    with SessionLocal() as db:
        on_app = db.scalar(select(func.count(User.id)).where(User.totp_enabled.is_(True), User.is_active.is_(True))) or 0
        ready = db.scalar(select(func.count(User.id)).where(
            User.totp_enabled.is_(True), User.is_active.is_(True), User.email_verified_at.is_not(None))) or 0
    print(f"Authenticator app: {on_app} active account(s) still use it; {ready} move to email codes at their next "
          f"sign-in; {on_app - ready} keep it until they confirm an email address.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
