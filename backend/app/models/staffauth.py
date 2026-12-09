"""Staff sign-in without email (1.40.0): passkeys, one-time challenges and
codes, and requests for help from people who cannot sign in.

Simple version:
- A passkey is the phone's or computer's own lock (fingerprint, face, device
  PIN) standing in for a password. The restaurant keeps only a public key
  that can check the device's answer; no fingerprint, face or device PIN
  ever reaches it.
- A challenge is a random number the server hands out once, for one purpose
  and a couple of minutes; using it a second time is refused. Activation and
  reset codes for staff without email are kept the same way, hashed.
- A help request is someone saying "I cannot sign in" on the sign-in page;
  managers see it and can reset that person's password or PIN.
"""
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, new_id


class PasskeyCredential(Base):
    __tablename__ = "passkey_credentials"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    # The authenticator's credential id and COSE public key, base64url.
    credential_id: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)
    public_key: Mapped[str] = mapped_column(Text, nullable=False)
    sign_count: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    transports: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    # What the person called it ("My phone"), and what the browser said.
    name: Mapped[str] = mapped_column(String(60), default="", nullable=False)
    device: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    aaguid: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    backed_up: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[str] = mapped_column(String(80), default="", nullable=False)


class AuthChallenge(Base):
    """A one-time value: a passkey challenge, a till's sign-in challenge, or a
    staff activation or reset code (kept only as a hash). Used once, then
    marked; expired ones are simply never accepted."""
    __tablename__ = "auth_challenges"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    purpose: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(String(32), default="", nullable=False, index=True)
    device_id: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    value_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    # The challenge itself where the check needs it (passkeys); never a code.
    value: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    tries: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)


class HelpRequest(Base):
    """'I cannot sign in', sent from the sign-in page. The person typed a
    name; the server matches it to an account if it can, but the answer on
    the page is the same either way, so nobody learns who works here."""
    __tablename__ = "sign_in_help_requests"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32), default="", nullable=False, index=True)
    typed: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    what: Mapped[str] = mapped_column(String(10), default="password", nullable=False)   # password, pin
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    ip: Mapped[str] = mapped_column(String(60), default="", nullable=False)
    till_id: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(10), default="open", nullable=False, index=True)  # open, done, closed
    handled_by: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
