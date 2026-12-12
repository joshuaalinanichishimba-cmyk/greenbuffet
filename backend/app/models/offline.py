"""Devices allowed to keep selling when the internet is down, and the
time-limited permissions the server signs for them.

Simple version: a till computer or tablet is registered once, an owner
approves it, and then each cashier who signs in on it online can be given an
"offline pass" for that device. The pass says who, on which device, what they
may do, and until when (12 hours by default). The server signs it, so the
device cannot lengthen it or add permissions. With the internet down, the
cashier unlocks the till with a short PIN that only that device knows.

Technical version:
- OfflineDevice holds the device's own public key (ECDSA P-256). The private
  half was made in the browser as non-extractable and never leaves it, so a
  copy of the device id alone proves nothing. Status goes waiting, approved,
  revoked; a revoked device is never approved again (register it afresh).
- OfflineGrant is one signed pass. Its id is printed into every offline sale
  the device takes, so the server can check, when the sale arrives, that the
  pass was real, belonged to that person and device, and was in force at the
  time of the sale. Grants are never deleted, only revoked.
- What a device last reported (sales waiting, their value, failures) is kept
  on the device row with the time it was reported, so the owners see how old
  that knowledge is. The server cannot know about sales on a device that has
  not been in touch.
"""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, new_id

DEVICE_STATES = ("waiting", "approved", "revoked")


class OfflineDevice(Base):
    __tablename__ = "offline_devices"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    # The device's public key as a JSON Web Key, and a short fingerprint of it
    # for people to compare on screen.
    public_key: Mapped[str] = mapped_column(Text, nullable=False)
    key_print: Mapped[str] = mapped_column(String(24), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(10), default="waiting", nullable=False, index=True)
    registered_by_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    registered_by: Mapped[str] = mapped_column(String(80), nullable=False)
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_by: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoke_reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    user_agent: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    # Last time the device reached the server, and what it said then.
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reported_waiting: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reported_waiting_ngwee: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reported_problems: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Removed from the list (1.42.0). Kept in the records: past sales were
    # signed by its key and are checked against it.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    app_version: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    # The device's own health, as it last reported it (service worker, cache,
    # local database version, storage, installed or not). Plain facts for IT;
    # never names, tokens, PINs or keys.
    diagnostics: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # Quick Staff Login (1.40.0). An approved device can be a restaurant
    # terminal where staff sign in with their own PIN. Off until an owner or
    # IT switches it on. `staff_list` also shows the eligible staff to pick
    # from (names only); `assigned` limits PIN sign-in to these accounts
    # (comma-separated ids; empty = every account whose role may use a PIN).
    quick_login: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    staff_list: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    assigned: Mapped[str] = mapped_column(Text, default="", nullable=False)


class OfflineGrant(Base):
    __tablename__ = "offline_grants"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    device_id: Mapped[str] = mapped_column(ForeignKey("offline_devices.id"), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # The offline permissions written into the pass, comma separated.
    scope: Mapped[str] = mapped_column(String(200), nullable=False)
    policy_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_why: Mapped[str] = mapped_column(String(200), default="", nullable=False)


class OfflineEvent(Base):
    """Something that happened on a device while it was cut off (an unlock,
    a failed PIN, a sale, a reprint), sent when it reconnects. The id is made
    on the device, so sending the same event twice keeps one row. `at` is the
    device's clock, `received_at` the server's; both are kept, because a
    device's clock can be wrong. These rows are never edited or deleted."""
    __tablename__ = "offline_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    device_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    user_name: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    detail: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    # For an outage: how long the server could not be reached, from `at`.
    seconds: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sent_by: Mapped[str] = mapped_column(String(80), default="", nullable=False)
