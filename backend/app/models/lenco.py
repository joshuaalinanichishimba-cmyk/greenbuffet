"""Lenco mobile money collections.

Simple version: the cashier types the customer's phone number and network,
and Lenco sends the customer a prompt on their phone. The customer approves
it there, with their own PIN, on their own phone; the till never sees or
asks for a PIN. The sale is only marked paid once the server has asked Lenco
itself and Lenco says the money arrived, for the right amount.

Technical version: one row per request to Lenco. reference is ours and
unique, so a retry can never charge twice. The Payment row is only written
when Lenco's own status API reports "successful" for that reference and the
amount matches to the ngwee; until then the order still owes. A success that
cannot be applied (the order was paid another way meanwhile, say) is kept as
needs_attention and reported, never dropped.
"""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, new_id

# requested: being sent to Lenco. pending / pay-offline: waiting for the
# customer. applying: the payment is being written. successful: confirmed by Lenco and written as a payment.
# failed: Lenco says it did not go through. needs_attention: money arrived
# but could not be applied, or Lenco's answer did not match ours.
# abandoned: the cashier stopped waiting after the customer did not answer.
# It is not final: if the customer approves late, the money is still checked
# and put on the order, or reported for a refund if the order was paid
# another way meanwhile. It only stops blocking the till.
COLLECTION_STATES = ("requested", "pending", "pay-offline", "applying", "successful", "failed", "needs_attention",
                     "abandoned")
FINAL_STATES = ("successful", "failed", "needs_attention")
WAITING_STATES = ("requested", "pending", "pay-offline", "applying")


class LencoCollection(Base, TimestampMixin):
    __tablename__ = "lenco_collections"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), nullable=False, index=True)
    reference: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)
    lenco_id: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    lenco_reference: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    operator: Mapped[str] = mapped_column(String(12), nullable=False)
    # Only the last four digits are kept once the request is sent.
    phone_last4: Mapped[str] = mapped_column(String(4), default="", nullable=False)
    amount_ngwee: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="requested", nullable=False, index=True)
    reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    operator_transaction_id: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    payment_id: Mapped[str | None] = mapped_column(ForeignKey("payments.id"), nullable=True)
    requested_by_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    mode: Mapped[str] = mapped_column(String(8), nullable=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Lenco's last answer, without the customer's phone number.
    last_answer: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
