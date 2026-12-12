"""One-time production data cleanup before commercial launch.

What it does
------------
Removes every operational record made while the system was being built and
demonstrated (sales, payments, tills, kitchen tickets, stock movements,
journals, expenses, payroll, attendance, customers, notifications, test email
records, offline devices ...) and every user account except the two named
below. It keeps everything that configures the business: the menu, prices,
options, recipes, ingredients and units, reorder levels, the chart of
accounts, roles and permissions, settings and branding, and the append-only
audit and security history.

Accounts kept (checked against the database before anything is touched):
- the owner whose name starts "Joshua" and who was made by the first-owner
  bootstrap (Joshua Chishimba);
- the cashier named "Maria Mwanza".
Exactly one of each must exist, active, or nothing happens.

How it runs
-----------
Never on its own. It runs at start-up only when the DATA_CLEANUP environment
variable asks for it, and while it runs the server answers every API call
with 503 "starting" (boot.py's readiness gate), so no sale can happen during it.

- DATA_CLEANUP=dryrun          writes the plan to the log and changes nothing.
  The plan ends with a fingerprint of what would be removed.
- DATA_CLEANUP=execute:<fp>    runs it, but only if the database still matches
  that fingerprint (a real sale or a new account since the dry run changes it,
  and the run is refused), and only if this fingerprint has not run before.

Everything happens in one PostgreSQL transaction. Before committing, the
result is checked (both accounts unchanged, menu and chart of accounts
unchanged, every operational table empty, no ledger balance left). Any failed
check rolls the whole transaction back. No table-wide wipe statements, no CASCADE, no foreign
keys switched off: each table is emptied with a plain DELETE in dependency
order, so PostgreSQL itself refuses anything that would leave an orphan.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import datetime, timezone

from sqlalchemy import MetaData, text
from sqlalchemy.engine import Connection

from app.core.database import engine

log = logging.getLogger("greenbuffet")

# Operational tables: every row goes.
WIPE = [
    "accounting_periods", "accounting_tasks", "analytics_alerts", "analytics_targets",
    "attendance", "attendance_corrections", "auth_challenges", "bank_reconciliations", "case_notes",
    "cash_movements", "checklist_runs", "customers", "digital_receipts", "email_challenges",
    "email_messages", "equipment_faults", "expenses", "feedback", "idempotency_keys", "incidents",
    "journal_entries", "journal_lines", "kitchen_items", "leave_requests", "lenco_collections",
    "login_attempts", "messages", "notifications", "offline_devices", "offline_events", "offline_grants",
    "order_line_options", "order_lines", "orders", "overtime_records", "owner_approvals",
    "owner_requests", "payments", "payroll_runs", "payslips", "points_entries", "price_changes",
    "purchase_lines", "purchases", "rate_counts", "receipt_shares", "rota_shifts", "shifts",
    "shopping_items", "sign_in_help_requests", "statement_imports", "statement_lines",
    "statement_matches", "stock_moves", "supplier_payments", "support_tickets",
    "temperature_readings", "use_by_labels", "user_sessions",
]
# Emptied after the journal (the journal's triggers keep these totals).
DERIVED = ["ledger_day_totals"]
# Configuration that people add: rows made by anyone other than the two kept
# people (the demo staff and the set-up scripts) go; the kept people's stay.
CONFIG_BY_PEOPLE = ["suppliers", "promotions", "equipment"]
# Kept exactly as they are; their row counts must not change.
KEEP_EXACT = ["accounts", "categories", "products", "option_groups", "option_items",
              "product_option_groups", "recipe_lines", "ingredients", "roles", "permissions",
              "role_permissions", "bank_accounts", "card_terminals", "checklist_templates",
              "analytics_alert_rules", "feature_controls"]
# Kept and never touched: the append-only history.
KEEP_HISTORY = ["audit_log", "security_events", "error_records", "repair_runs"]
# Document-number counters for operational documents (employee numbers, "GB",
# are kept so new staff numbers never repeat).
COUNTER_PREFIXES = ("GB-", "JE-", "EXP-", "PO-")
COUNTER_KEYS = ("INC", "TKT")
# Stored files kept: profile photographs of the kept people, and files
# attached to the menu or the business itself.
KEEP_ATTACHED_TO = ("product", "products", "category", "categories", "business", "branding", "settings", "menu")

MARKER = "maintenance.data_cleanup"
# Tables whose rows change with ordinary background use; left out of the
# fingerprint so a sign-in between the dry run and the run doesn't block it.
VOLATILE = {"user_sessions", "login_attempts", "rate_counts", "idempotency_keys", "notifications",
            "email_messages", "email_challenges", "auth_challenges", "security_events", "offline_events",
            "audit_log"}


class Refused(Exception):
    pass


def _mask(email: str | None) -> str:
    if not email or "@" not in email:
        return "(no email)"
    name, _, domain = email.partition("@")
    return f"{name[:1]}***@{domain}"


def _count(c: Connection, table: str, where: str = "", **params) -> int:
    return c.execute(text(f'SELECT count(*) FROM "{table}" {where}'), params).scalar_one()


def _tables(c: Connection) -> set[str]:
    return set(c.execute(text("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"))
               .scalars())


def _protected(c: Connection) -> dict[str, dict]:
    rows = c.execute(text(
        "SELECT id, name, email, role_id, is_active, created_by, password_hash, photo_id FROM users "
        "WHERE (role_id = 'owner' AND lower(name) LIKE 'joshua%' AND created_by = 'bootstrap') "
        "   OR (role_id = 'cashier' AND lower(btrim(name)) = 'maria mwanza')")).mappings().all()
    joshua = [r for r in rows if r["role_id"] == "owner"]
    maria = [r for r in rows if r["role_id"] == "cashier"]
    if len(joshua) != 1 or len(maria) != 1:
        raise Refused(f"Expected exactly one Joshua (owner) and one Maria Mwanza (cashier); "
                      f"found {len(joshua)} and {len(maria)}. Nothing was changed.")
    for r in (joshua[0], maria[0]):
        if not r["is_active"]:
            raise Refused(f"The account {r['name']} is not active. Nothing was changed.")
    return {"joshua": dict(joshua[0]), "maria": dict(maria[0])}


def plan(c: Connection) -> dict:
    """What would change, read only."""
    present = _tables(c)
    keep = _protected(c)
    kept_ids = [keep["joshua"]["id"], keep["maria"]["id"]]
    kept_names = [keep["joshua"]["name"], keep["maria"]["name"]]
    p: dict = {"kept": {k: {"id": v["id"], "name": v["name"], "email": _mask(v["email"]), "role": v["role_id"],
                            "created_by": v["created_by"]} for k, v in keep.items()},
               "wipe": {}, "config": {}, "keep_exact": {}, "history": {}, "missing_tables": []}
    for t in WIPE + DERIVED:
        if t in present:
            p["wipe"][t] = _count(c, t)
        else:
            p["missing_tables"].append(t)
    for t in CONFIG_BY_PEOPLE:
        if t in present:
            total = _count(c, t)
            mine = _count(c, t, "WHERE created_by = ANY(:n)", n=kept_names)
            p["config"][t] = {"remove": total - mine, "keep": mine}
            p["config"][t]["made_by"] = {r[0] or "(unknown)": r[1] for r in c.execute(text(
                f'SELECT created_by, count(*) FROM "{t}" GROUP BY created_by ORDER BY 2 DESC'))}
    for t in KEEP_EXACT:
        if t in present:
            p["keep_exact"][t] = _count(c, t)
    for t in KEEP_HISTORY:
        if t in present:
            p["history"][t] = _count(c, t)
    users = c.execute(text("SELECT role_id, count(*) FROM users WHERE NOT (id = ANY(:k)) GROUP BY role_id"),
                      {"k": kept_ids}).all()
    p["users_removed"] = {r[0]: r[1] for r in users}
    # The staff list as it stands (names and numbers only), so it can be seen
    # which records belong to the two kept people.
    p["employees_list"] = [dict(r) for r in c.execute(text(
        "SELECT e.number, e.name, e.job_title, u.role_id AS account_role, (e.user_id = ANY(:k)) AS linked_to_kept "
        "FROM employees e LEFT JOIN users u ON u.id = e.user_id ORDER BY e.number"), {"k": kept_ids}).mappings()]
    p["employees_removed"] = _count(c, "employees", "WHERE user_id IS NULL OR NOT (user_id = ANY(:k))", k=kept_ids)
    p["employees_kept"] = _count(c, "employees", "WHERE user_id = ANY(:k)", k=kept_ids)
    for t in ("passkey_credentials", "trusted_devices", "analytics_layouts"):
        if t in present:
            p[f"{t}_removed"] = _count(c, t, "WHERE NOT (user_id = ANY(:k))", k=kept_ids)
    photos = [v["photo_id"] for v in keep.values() if v["photo_id"]]
    p["documents"] = {f"{r[0] or '-'}/{r[1] or '-'}": r[2] for r in c.execute(text(
        "SELECT attached_to, kind, count(*) FROM documents GROUP BY 1, 2 ORDER BY 3 DESC"))}
    p["documents_kept"] = _count(c, "documents", "WHERE id = ANY(:ph) OR attached_to = ANY(:at)",
                                 ph=photos or [""], at=list(KEEP_ATTACHED_TO))
    p["counters_removed"] = sorted(c.execute(text(
        "SELECT key FROM counters WHERE key = ANY(:keys) OR " +
        " OR ".join(f"key LIKE '{x}%'" for x in COUNTER_PREFIXES)), {"keys": list(COUNTER_KEYS)}).scalars())
    p["stock_levels_nonzero"] = _count(c, "stock_levels", "WHERE quantity_milli <> 0")
    stable = {k: v for k, v in p["wipe"].items() if k not in VOLATILE}
    basis = json.dumps({"kept": kept_ids, "wipe": stable, "config": {k: v["remove"] for k, v in p["config"].items()},
                        "users": p["users_removed"], "employees": p["employees_removed"],
                        "keep": p["keep_exact"]}, sort_keys=True)
    p["fingerprint"] = hashlib.sha256(basis.encode()).hexdigest()[:16]
    return p


def _delete_order(c: Connection, names: list[str]) -> list[str]:
    """Children before parents, from the database's own foreign keys."""
    meta = MetaData()
    meta.reflect(bind=c, only=[n for n in names if n in _tables(c)])
    # Reflection also pulls in the tables these point at (users, products ...);
    # only the tables asked for are ever emptied.
    wanted = set(names)
    return [t.name for t in reversed(meta.sorted_tables) if t.name in wanted]


def execute(c: Connection, fingerprint: str) -> dict:
    p = plan(c)
    if p["fingerprint"] != fingerprint:
        raise Refused(f"The database has changed since the dry run (fingerprint now {p['fingerprint']}). "
                      "Run the dry run again. Nothing was changed.")
    done = c.execute(text("SELECT value FROM settings WHERE key = :k"), {"k": MARKER}).scalar()
    if done and fingerprint in done:
        raise Refused("This cleanup has already run. Nothing was changed.")
    keep = _protected(c)
    kept_ids = [keep["joshua"]["id"], keep["maria"]["id"]]
    kept_names = [keep["joshua"]["name"], keep["maria"]["name"]]
    before = {k: dict(v) for k, v in keep.items()}
    removed: dict[str, int] = {}

    # 1. Operational tables, children first. Journal lines before the day
    #    totals their triggers maintain.
    for t in _delete_order(c, WIPE):
        removed[t] = c.execute(text(f'DELETE FROM "{t}"')).rowcount
    for t in DERIVED:
        if t in _tables(c):
            removed[t] = c.execute(text(f'DELETE FROM "{t}"')).rowcount
    # 2. Configuration made by people other than the two kept.
    for t in CONFIG_BY_PEOPLE:
        if t in _tables(c):
            removed[t] = c.execute(text(
                f'DELETE FROM "{t}" WHERE created_by IS NULL OR NOT (created_by = ANY(:n))'), {"n": kept_names}).rowcount
    # 3. People: everything tied to the other accounts, then the accounts.
    for t in ("passkey_credentials", "trusted_devices", "analytics_layouts"):
        if t in _tables(c):
            removed[t] = c.execute(text(f'DELETE FROM "{t}" WHERE NOT (user_id = ANY(:k))'), {"k": kept_ids}).rowcount
    removed["employees"] = c.execute(text(
        "DELETE FROM employees WHERE user_id IS NULL OR NOT (user_id = ANY(:k))"), {"k": kept_ids}).rowcount
    photos = [v["photo_id"] for v in keep.values() if v["photo_id"]]
    removed["documents"] = c.execute(text(
        "DELETE FROM documents WHERE NOT (id = ANY(:ph)) AND (attached_to IS NULL OR NOT (attached_to = ANY(:at)))"),
        {"ph": photos or [""], "at": list(KEEP_ATTACHED_TO)}).rowcount
    removed["users"] = c.execute(text("DELETE FROM users WHERE NOT (id = ANY(:k))"), {"k": kept_ids}).rowcount
    # Both kept people sign in again everywhere.
    c.execute(text("UPDATE users SET token_version = coalesce(token_version, 0) + 1 WHERE id = ANY(:k)"),
              {"k": kept_ids})
    # 4. Stock on hand back to nothing; reorder levels kept.
    removed["stock_levels (set to 0)"] = c.execute(text(
        "UPDATE stock_levels SET quantity_milli = 0, updated_at = now() WHERE quantity_milli <> 0")).rowcount
    # 5. Spent document-number counters.
    removed["counters"] = c.execute(text(
        "DELETE FROM counters WHERE key = ANY(:keys) OR " + " OR ".join(f"key LIKE '{x}%'" for x in COUNTER_PREFIXES)),
        {"keys": list(COUNTER_KEYS)}).rowcount
    # 6. Customer-facing figures that are kept as running totals on settings
    #    rows are recomputed by the app from the (now empty) records.

    # ---- checks before committing -------------------------------------------------
    problems: list[str] = []
    after = _protected(c)
    for k in ("joshua", "maria"):
        for field in ("id", "name", "email", "role_id", "password_hash", "photo_id"):
            if after[k][field] != before[k][field]:
                problems.append(f"{k}: {field} changed")
    if _count(c, "users") != 2:
        problems.append("users is not exactly 2")
    for t in WIPE + DERIVED:
        if t in _tables(c) and _count(c, t):
            problems.append(f"{t} not empty")
    for t, n in p["keep_exact"].items():
        if _count(c, t) != n:
            problems.append(f"{t} changed ({n} -> {_count(c, t)})")
    if _count(c, "employees", "WHERE user_id IS NULL OR NOT (user_id = ANY(:k))", k=kept_ids):
        problems.append("employees left without a kept account")
    if _count(c, "stock_levels", "WHERE quantity_milli <> 0"):
        problems.append("stock not at zero")
    if problems:
        raise Refused("Checks failed, everything rolled back: " + "; ".join(problems))

    moment = datetime.now(timezone.utc).isoformat(timespec="seconds")
    c.execute(text("INSERT INTO settings (key, value, label) VALUES (:k, :v, :l) "
                   "ON CONFLICT (key) DO UPDATE SET value = :v"),
              {"k": MARKER, "v": f"{fingerprint} {moment}", "l": "Production data cleanup (done once)"})
    from sqlalchemy.orm import Session
    from app.services.audit import record
    with Session(bind=c) as db:
        record(db, "System", "security", "Production data cleanup",
               f"Fingerprint {fingerprint}; kept Joshua (owner) and Maria Mwanza (cashier)", fingerprint,
               after={k: v for k, v in removed.items() if v})
        db.flush()
    return removed


def main() -> None:
    order = os.environ.get("DATA_CLEANUP", "").strip()
    if not order:
        return
    try:
        if order == "dryrun":
            with engine.connect() as c:
                p = plan(c)
            log.warning("DATA CLEANUP DRY RUN (nothing changed): %s", json.dumps(p, sort_keys=True))
            log.warning("DATA CLEANUP fingerprint: %s", p["fingerprint"])
        elif order.startswith("execute:"):
            fp = order.split(":", 1)[1].strip()
            with engine.begin() as c:     # one transaction: commit only if every check passed
                removed = execute(c, fp)
            log.warning("DATA CLEANUP DONE (committed): %s", json.dumps(removed, sort_keys=True))
        else:
            log.warning("DATA_CLEANUP has an unknown value; nothing done.")
    except Refused as e:
        log.warning("DATA CLEANUP REFUSED: %s", e)
    except Exception as e:  # noqa: BLE001 - logged, rolled back by engine.begin()
        log.error("DATA CLEANUP FAILED and was rolled back: %s: %s", type(e).__name__, e)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
