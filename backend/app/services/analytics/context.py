"""What every analytics section is given: the database (read only), the
period and its comparison, and what the person asking may see."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.access import User
from app.services.analytics.periods import Period


@dataclass
class Ctx:
    db: Session
    period: Period
    prev: Period | None
    user: User
    codes: set[str] = field(default_factory=set)
    warnings: list[dict] = field(default_factory=list)

    def can(self, *codes: str) -> bool:
        return any(c in self.codes for c in codes)

    def warn(self, text: str, level: str = "warning", link: str = "") -> None:
        if not any(w["text"] == text for w in self.warnings):
            self.warnings.append({"level": level, "text": text, "link": link})

    def out(self, section: str, **parts) -> dict:
        return {
            "section": section,
            "period": self.period.as_dict(),
            "compare": self.prev.as_dict() if self.prev else None,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "warnings": self.warnings,
            **parts,
        }


def series_chart(kind: str, title: str, x: list, series: list[dict], unit: str = "ngwee", drill: str | None = None,
                 note: str = "") -> dict:
    return {"kind": kind, "title": title, "x": x, "series": series, "unit": unit, "drill": drill, "note": note}


def table(title: str, columns: list[tuple[str, str, str]], rows: list[dict], note: str = "",
          drill: str | None = None) -> dict:
    """columns: (key, label, unit) with unit ngwee | percent | count | text | minutes | qty | date."""
    return {"title": title, "columns": [{"key": k, "label": l, "unit": u} for k, l, u in columns],
            "rows": rows, "note": note, "drill": drill}
