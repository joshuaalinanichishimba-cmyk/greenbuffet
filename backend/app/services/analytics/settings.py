"""Adjustable analytics thresholds, kept with the other settings.

These are ways of looking at the figures (where "popular" starts, how long a
kitchen ticket may take), not business policies, and changing them never
changes a recorded figure. Stored as settings named analytics.<key>.
"""
from sqlalchemy.orm import Session

from app.models.access import Setting

DEFAULTS = {
    "menu.popularity_percent": (70, "An item is popular when it sells at least this share of an even split (%)"),
    "menu.contribution_percent": (100, "An item earns well when its contribution each is at least this share of "
                                       "the average (%)"),
    "kitchen.target_minutes": (12, "Kitchen ticket time target (minutes)"),
    "people.late_minutes": (10, "Clocking in this many minutes after the rota start counts as late"),
    "suppliers.terms_days": (30, "A supplier invoice unpaid after this many days is shown as overdue"),
    "loss.adjustment_ngwee": (20000, "A single stock correction worth more than this (ngwee) is listed for review"),
    "loss.min_cases": (3, "Fewest refunds or discounts before a person's rate is flagged"),
}


def number(db: Session, key: str, fallback: int | None = None) -> int:
    row = db.get(Setting, f"analytics.{key}")
    if row and row.value.strip().lstrip("-").isdigit():
        return int(row.value)
    return DEFAULTS[key][0] if key in DEFAULTS else (fallback or 0)


def all_settings(db: Session) -> list[dict]:
    return [{"key": k, "label": label, "value": number(db, k), "default": d} for k, (d, label) in DEFAULTS.items()]
