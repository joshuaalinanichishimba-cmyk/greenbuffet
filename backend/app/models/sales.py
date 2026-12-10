"""Orders, payments and cash shifts.

Three rules shape these tables:

1. Prices are copied onto the order line when it is sold. A price change
   tomorrow must never alter what a receipt from today says.
2. Money is whole ngwee, as everywhere else, and is worked out on the server.
   What the browser sends is what was ordered, never what it costs.
3. Nothing is edited after payment. A mistake is cancelled or refunded, and
   both leave their own row.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, new_id

# How an order is served at the counter. "delivery" belonged to the
# customer-ordering stages removed in stage 20; old orders that carry it
# still print, but the till no longer takes new ones.
ORDER_TYPES = ("takeaway", "eat_in")
ORDER_STATUSES = ("open", "paid", "cancelled")
PAYMENT_METHODS = ("cash", "airtel", "mtn", "zamtel", "card", "account")
METHOD_LABELS = {
    "cash": "Cash",
    "airtel": "Airtel Money",
    "mtn": "MTN MoMo",
    "zamtel": "Zamtel Kwacha",
    "card": "Card",
    "account": "On account",
}


class Shift(Base, TimestampMixin):
    """One cashier's turn at the till, from opening float to counted cash."""

    __tablename__ = "shifts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    opened_by: Mapped[str] = mapped_column(String(80), nullable=False)
    opened_by_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    float_ngwee: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # What the drawer should hold, what it actually held, and the gap between.
    expected_ngwee: Mapped[int | None] = mapped_column(Integer, nullable=True)
    counted_ngwee: Mapped[int | None] = mapped_column(Integer, nullable=True)
    variance_ngwee: Mapped[int | None] = mapped_column(Integer, nullable=True)
    note: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    # The first figure the cashier typed, before they could learn what was
    # expected. Kept even if they count again, so a "recount" that happens to
    # match exactly is visible to whoever reviews it.
    first_count_ngwee: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # A manager's look at a till that counted out of line.
    reviewed_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str] = mapped_column(String(300), default="", nullable=False)

    orders: Mapped[list[Order]] = relationship(back_populates="shift")

    @property
    def is_open(self) -> bool:
        return self.closed_at is None


class Order(Base, TimestampMixin):
    """One sale. Totals are stored, not recalculated, once it is paid."""

    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    number: Mapped[str] = mapped_column(String(24), unique=True, nullable=False, index=True)
    shift_id: Mapped[str | None] = mapped_column(ForeignKey("shifts.id"), nullable=True, index=True)
    order_type: Mapped[str] = mapped_column(String(16), default="takeaway", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False, index=True)

    customer_name: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    customer_phone: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    note: Mapped[str] = mapped_column(String(300), default="", nullable=False)

    # A regular found by phone at the till, for their stamp card.
    customer_id: Mapped[str | None] = mapped_column(ForeignKey("customers.id"), nullable=True, index=True)

    # ---- loyalty -----------------------------------------------------------
    stamps_earned: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # A full card spent on this order. Taken off when the order is made and
    # given back if it is cancelled, so the free bowl cannot be claimed twice.
    stamps_redeemed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    free_item_ngwee: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # ---- promotions --------------------------------------------------------
    promo_code: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    promo_ngwee: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # ---- a discount typed at the till ---------------------------------------
    # Why it was given, and the manager who allowed it when it went over the
    # cashier's limit. Promotions and free stamp-card items are not in this.
    discount_reason: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    discount_approved_by: Mapped[str | None] = mapped_column(String(80), nullable=True)

    subtotal_ngwee: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    discount_ngwee: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_ngwee: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # VAT is inside the price, so this is the share of the total that is tax.
    vat_ngwee: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # ---- a sale taken while the till could not reach the server ------------
    # The till gives each one its own id before anything is sent, and the
    # server keeps it here. However many times the till tries again, one id
    # makes one sale. Unique in the database, not only in the code.
    offline_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # When the customer actually paid, by the till's clock. created_at and
    # paid_at hold the same moment, so the day's reports put the sale on the
    # right day; this keeps a record that it arrived late.
    offline_taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    offline_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Which registered device took it, under which signed offline pass, and
    # what the server found when it checked that pass ("" when it was fine).
    # A sale whose pass does not check out is still kept, because the cash
    # was taken; it is marked here for the owners to look at.
    offline_device_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    offline_grant_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    offline_review: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    cancel_reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)

    shift: Mapped[Shift | None] = relationship(back_populates="orders")
    lines: Mapped[list[OrderLine]] = relationship(
        back_populates="order", cascade="all, delete-orphan", lazy="selectin",
        order_by="OrderLine.position",
    )
    payments: Mapped[list[Payment]] = relationship(
        back_populates="order", cascade="all, delete-orphan", lazy="selectin",
        order_by="Payment.created_at",
    )

    @property
    def paid_ngwee(self) -> int:
        # A payment that failed to arrive never paid anything.
        return sum(p.amount_ngwee for p in self.payments if not p.is_refund and p.status != "failed")

    @property
    def refunded_ngwee(self) -> int:
        return sum(p.amount_ngwee for p in self.payments if p.is_refund)

    @property
    def outstanding_ngwee(self) -> int:
        return self.total_ngwee - self.paid_ngwee + self.refunded_ngwee


class OrderLine(Base):
    """One item on the order, with its price as it was at the time."""

    __tablename__ = "order_lines"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"), nullable=False)
    product_name: Mapped[str] = mapped_column(String(90), nullable=False)
    product_code: Mapped[str] = mapped_column(String(24), nullable=False)
    station: Mapped[str] = mapped_column(String(24), default="kitchen", nullable=False)

    unit_ngwee: Mapped[int] = mapped_column(Integer, nullable=False)
    options_ngwee: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    line_ngwee: Mapped[int] = mapped_column(Integer, nullable=False)
    vat_rate: Mapped[int] = mapped_column(Integer, default=16, nullable=False)
    note: Mapped[str] = mapped_column(String(160), default="", nullable=False)

    order: Mapped[Order] = relationship(back_populates="lines")
    options: Mapped[list[OrderLineOption]] = relationship(
        back_populates="line", cascade="all, delete-orphan", lazy="selectin",
    )


class OrderLineOption(Base):
    """A choice made on a line: the base, the protein, each topping."""

    __tablename__ = "order_line_options"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    line_id: Mapped[str] = mapped_column(ForeignKey("order_lines.id"), nullable=False, index=True)
    option_item_id: Mapped[str] = mapped_column(ForeignKey("option_items.id"), nullable=False)
    group_name: Mapped[str] = mapped_column(String(60), nullable=False)
    item_name: Mapped[str] = mapped_column(String(60), nullable=False)
    price_ngwee: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    line: Mapped[OrderLine] = relationship(back_populates="options")


class Payment(Base, TimestampMixin):
    """Money taken, or given back. Never edited once written."""

    __tablename__ = "payments"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), nullable=False, index=True)
    shift_id: Mapped[str | None] = mapped_column(ForeignKey("shifts.id"), nullable=True, index=True)
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    amount_ngwee: Mapped[int] = mapped_column(Integer, nullable=False)
    # Cash only: what the customer handed over and what went back.
    tendered_ngwee: Mapped[int | None] = mapped_column(Integer, nullable=True)
    change_ngwee: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Mobile money or card: the operator's transaction number.
    reference: Mapped[str] = mapped_column(String(60), default="", nullable=False)
    # Card payments: which card machine took it, for matching its settlement.
    terminal_id: Mapped[str | None] = mapped_column(ForeignKey("card_terminals.id"), nullable=True, index=True)
    is_refund: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    note: Mapped[str] = mapped_column(String(200), default="", nullable=False)

    # Mobile money and card are "pending" until someone has seen the money
    # arrive: the cashier ticking that they saw the operator's message, or a
    # manager matching the statement at the end of the day. "failed" means it
    # never arrived: it stops counting as paid, and the books are put right.
    # Cash is "confirmed" the moment it is in the drawer.
    status: Mapped[str] = mapped_column(String(12), default="confirmed", nullable=False, index=True)
    confirmed_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    order: Mapped[Order] = relationship(back_populates="payments")


class IdempotencyKey(Base, TimestampMixin):
    """Stops a retried request from charging twice.

    The browser sends a key with every write. If the same key arrives again,
    the stored answer is returned instead of taking the money a second time.
    """

    __tablename__ = "idempotency_keys"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    key: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    scope: Mapped[str] = mapped_column(String(40), nullable=False)
    result_id: Mapped[str] = mapped_column(String(32), nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)

    __table_args__ = (UniqueConstraint("key", "scope", name="uq_idempotency"),)



CASH_KINDS = {
    "drop": "Cash drop to the safe",
    "added": "Cash added from the safe",
    "petty": "Petty cash spent",
}


class CashMovement(Base, TimestampMixin):
    """Cash that left or joined a drawer without being a sale or a refund.

    A drop to the safe is not an expense and an amount added is not income:
    without this table both look like a shortage or an overage at the count.
    Petty cash spent is an expense, with its reason. Each one is recorded by
    whoever moved the money and confirmed by a manager; a rejected one is
    reversed in the books and stops counting in the till's expected cash.
    """

    __tablename__ = "cash_movements"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    shift_id: Mapped[str] = mapped_column(ForeignKey("shifts.id"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    amount_ngwee: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(10), default="pending", nullable=False, index=True)
    decided_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CardTerminal(Base, TimestampMixin):
    """A card machine on the counter, from the bank or a card company.

    The machines are not connected to this system: the cashier keys the
    amount into the machine, the customer taps, inserts or swipes their card
    and puts their own PIN into the machine, and the machine prints a slip
    with an approval code. The cashier types that code here. The card number
    and PIN never come near this system.
    """

    __tablename__ = "card_terminals"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    bank: Mapped[str] = mapped_column(String(60), default="", nullable=False)
    # The terminal (TID) or merchant number printed on the slip, for the bank.
    terminal_number: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class DigitalReceipt(Base, TimestampMixin):
    """Customer-safe snapshot, created only for a confirmed sale."""
    __tablename__ = "digital_receipts"
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), primary_key=True)
    snapshot: Mapped[str] = mapped_column(Text, nullable=False)


class ReceiptShare(Base, TimestampMixin):
    """Only a digest of the bearer link is kept; no customer phone number."""
    __tablename__ = "receipt_shares"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    order_id: Mapped[str] = mapped_column(ForeignKey("digital_receipts.order_id"), nullable=False, index=True)
    token_digest: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    actor_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    email_message_id: Mapped[str | None] = mapped_column(ForeignKey("email_messages.id"), nullable=True)
    delivery_state: Mapped[str] = mapped_column(String(24), default="prepared", nullable=False)
