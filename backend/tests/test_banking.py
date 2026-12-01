"""Bank reconciliation, end to end.

    python -m pytest tests/test_banking.py

Starts by clearing the bank reconciliation tables of the synthetic test
database (only those tables, which no other suite uses), so it repeats
exactly. The guard in safety.py has already checked this is the isolated
test database.
"""
import io
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, text

from app.core.database import SessionLocal, engine
from app.models.books import JournalEntry
from test_money_flows import OWNER, api, login, make_user

LUSAKA = timezone(timedelta(hours=2))
TODAY = datetime.now(LUSAKA).date()
YESTERDAY = TODAY - timedelta(days=1)


@pytest.fixture(scope="module")
def setup():
    with engine.begin() as conn:
        assert conn.execute(text("SELECT current_database()")).scalar().startswith("greenbuffet_test_")
        for table in ("statement_matches", "bank_reconciliations", "statement_lines", "statement_imports",
                      "bank_accounts"):
            conn.execute(text(f"DELETE FROM {table}"))
    owner = login(**OWNER)
    a1, a2 = make_user(owner, "accountant"), make_user(owner, "accountant")
    acct = api("POST", "/bank/accounts", a1["token"], json={"name": "Zanaco current", "ledger_code": "1010",
                                                            "institution": "Zanaco", "number_last4": "4421"})
    assert acct.status_code == 201, acct.text
    # The books' side, dated yesterday: two spending records paid from the
    # bank and a cash deposit, approved by someone other than its writer.
    spent = []
    for amount, what in ((12000, "Gas refill"), (8000, "Plumber")):
        r = api("POST", "/expenses", a1["token"], json={
            "spent_on": YESTERDAY.isoformat(), "account_code": "6120", "paid_from": "1010", "payee": what,
            "description": what, "amount_ngwee": amount})
        assert r.status_code == 201 and r.json()["status"] == "posted", r.text
        spent.append(r.json())
    draft = api("POST", "/books/journal", a1["token"], json={
        "entry_date": YESTERDAY.isoformat(), "memo": "Cash banked", "reference": "DEP-1",
        "lines": [{"account_code": "1010", "debit_ngwee": 50000, "credit_ngwee": 0, "memo": "Deposit"},
                  {"account_code": "1005", "debit_ngwee": 0, "credit_ngwee": 50000, "memo": "From the safe"}]})
    assert draft.status_code in (200, 201), draft.text
    approved = api("POST", f"/books/journal/{draft.json()['id']}/approve", owner)
    assert approved.status_code == 200, approved.text
    return {"owner": owner, "a1": a1, "a2": a2, "account": acct.json(), "spent": spent}


def csv_file(rows, name="statement.csv"):
    body = "Date,Description,Reference,Debit,Credit,Balance\n" + "\n".join(rows) + "\n"
    return {"file": (name, io.BytesIO(body.encode()), "text/csv")}


def upload(token, account_id, rows, name="statement.csv"):
    return api("POST", f"/bank/accounts/{account_id}/import", token, files=csv_file(rows, name))


def d(day):
    return day.strftime("%d/%m/%Y")


def test_import_reads_debit_and_credit_columns_and_refuses_the_same_file(setup):
    a1, acct = setup["a1"], setup["account"]
    rows = [f"{d(YESTERDAY)},Cash deposit,DEP-1,,500.00,500.00",
            f"{d(YESTERDAY)},Payment gas and plumber,TRF-88,200.00,,300.00",
            f"{d(YESTERDAY)},Service fee,,35.00,,265.00"]
    r = upload(a1["token"], acct["id"], rows)
    assert r.status_code == 200, r.text
    assert r.json() == {"import_id": r.json()["import_id"], "added": 3, "already_there": 0}
    assert upload(a1["token"], acct["id"], rows).status_code == 409  # same file
    # an overlapping statement: one line already there, one new
    again = upload(a1["token"], acct["id"], [rows[2], f"{d(TODAY)},Interest,,,1.50,266.50"], "next.csv")
    assert again.json()["added"] == 1 and again.json()["already_there"] == 1
    lines = api("GET", f"/bank/accounts/{acct['id']}/lines", a1["token"]).json()
    assert sorted(x["amount_ngwee"] for x in lines) == [-20000, -3500, 150, 50000]


def test_bad_files_are_refused_with_the_reason(setup):
    a1, acct = setup["a1"], setup["account"]
    r = api("POST", f"/bank/accounts/{acct['id']}/import", a1["token"],
            files={"file": ("s.csv", io.BytesIO(b"Date,Amount\n31/31/2026,10.00\n"), "text/csv")})
    assert r.status_code == 422 and "row 2" in r.json()["detail"]
    r = api("POST", f"/bank/accounts/{acct['id']}/import", a1["token"],
            files={"file": ("s.pdf", io.BytesIO(b"%PDF"), "application/pdf")})
    assert r.status_code == 422


def _line(token, account_id, amount):
    return next(x for x in api("GET", f"/bank/accounts/{account_id}/lines", token).json() if x["amount_ngwee"] == amount)


def test_matching_suggests_the_deposit_and_needs_exact_totals(setup):
    a1, acct, spent = setup["a1"], setup["account"], setup["spent"]
    deposit = _line(a1["token"], acct["id"], 50000)
    suggested = api("GET", f"/bank/lines/{deposit['id']}/suggestions", a1["token"]).json()
    assert suggested and suggested[0]["remaining_ngwee"] == 50000
    ok = api("POST", f"/bank/lines/{deposit['id']}/match", a1["token"],
             json={"journal_line_ids": [suggested[0]["journal_line_id"]]})
    assert ok.status_code == 200 and ok.json()["status"] == "matched"

    combined = _line(a1["token"], acct["id"], -20000)
    ledger = api("GET", f"/bank/accounts/{acct['id']}/ledger", a1["token"]).json()
    gas = next(x for x in ledger if x["amount_ngwee"] == -12000)
    plumber = next(x for x in ledger if x["amount_ngwee"] == -8000)
    short = api("POST", f"/bank/lines/{combined['id']}/match", a1["token"], json={"journal_line_ids": [gas["journal_line_id"]]})
    assert short.status_code == 422 and "add up to" in short.json()["detail"]
    wrong_way = api("POST", f"/bank/lines/{combined['id']}/match", a1["token"],
                    json={"journal_line_ids": [suggested[0]["journal_line_id"]]})
    assert wrong_way.status_code == 422
    both = api("POST", f"/bank/lines/{combined['id']}/match", a1["token"],
               json={"journal_line_ids": [gas["journal_line_id"], plumber["journal_line_id"]]})
    assert both.status_code == 200 and both.json()["matched_ngwee"] == -20000


def test_a_bank_charge_is_recorded_once_from_its_line(setup):
    a1, acct = setup["a1"], setup["account"]
    fee = _line(a1["token"], acct["id"], -3500)
    r = api("POST", f"/bank/lines/{fee['id']}/record", a1["token"], json={"kind": "charge", "memo": "Monthly fee"})
    assert r.status_code == 200 and r.json()["status"] == "matched"
    assert api("POST", f"/bank/lines/{fee['id']}/record", a1["token"], json={"kind": "charge"}).status_code == 409
    with SessionLocal() as db:
        n = db.scalar(select(func.count(JournalEntry.id)).where(JournalEntry.source == "bank",
                                                                JournalEntry.reference == f"BANK-{fee['id'][:12]}"))
        assert n == 1
    income = _line(a1["token"], acct["id"], 150)
    assert api("POST", f"/bank/lines/{income['id']}/record", a1["token"], json={"kind": "charge"}).status_code == 422


def test_reconciliation_needs_someone_else_and_then_locks(setup):
    a1, a2, acct = setup["a1"], setup["a2"], setup["account"]
    # Statement balance at yesterday: 500.00 - 200.00 - 35.00 = 265.00
    r = api("POST", f"/bank/accounts/{acct['id']}/reconciliations", a1["token"],
            json={"statement_date": YESTERDAY.isoformat(), "statement_balance_ngwee": 26500})
    assert r.status_code == 201, r.text
    rec = r.json()
    assert rec["difference_ngwee"] == 0 and rec["unmatched_statement_ngwee"] == 0
    assert api("POST", f"/bank/reconciliations/{rec['id']}/approve", a1["token"], json={}).status_code == 403
    ok = api("POST", f"/bank/reconciliations/{rec['id']}/approve", a2["token"], json={})
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    deposit = _line(a1["token"], acct["id"], 50000)
    assert deposit["locked"] is True
    assert api("POST", f"/bank/lines/{deposit['id']}/unmatch", a1["token"]).status_code == 409
    # cannot reconcile again up to the same date
    assert api("POST", f"/bank/accounts/{acct['id']}/reconciliations", a1["token"],
               json={"statement_date": YESTERDAY.isoformat(), "statement_balance_ngwee": 26500}).status_code == 409


def test_a_difference_needs_an_owner_and_an_explanation(setup):
    a1, a2, owner, acct = setup["a1"], setup["a2"], setup["owner"], setup["account"]
    # Today's interest line is still unmatched: it is expected, not a difference.
    good = api("POST", f"/bank/accounts/{acct['id']}/reconciliations", a1["token"],
               json={"statement_date": TODAY.isoformat(), "statement_balance_ngwee": 26650}).json()
    assert good["difference_ngwee"] == 0 and good["unmatched_statement_ngwee"] == 150
    off = api("POST", f"/bank/accounts/{acct['id']}/reconciliations", a1["token"],
              json={"statement_date": TODAY.isoformat(), "statement_balance_ngwee": 26150}).json()
    assert off["difference_ngwee"] == -500
    assert api("POST", f"/bank/reconciliations/{off['id']}/approve", a2["token"], json={}).status_code == 409
    assert api("POST", f"/bank/reconciliations/{off['id']}/approve", owner, json={"note": "short"}).status_code == 409
    done = api("POST", f"/bank/reconciliations/{off['id']}/approve", owner,
               json={"note": "Bank has a K5 cheque fee still to be confirmed with them"})
    assert done.status_code == 200 and done.json()["status"] == "approved"
    history = api("GET", f"/bank/accounts/{acct['id']}/reconciliations", a1["token"]).json()
    assert next(h for h in history if h["id"] == good["id"])["status"] == "superseded"


def test_reconciling_never_changes_sales_or_payments(setup):
    """Matching only points at journal lines: the original entries are as
    they were, and the books still balance."""
    trial = api("GET", "/books/trial-balance", setup["owner"]).json()
    assert trial["balanced"] is True


def test_who_can_do_what(setup):
    owner = setup["owner"]
    cashier = make_user(owner, "cashier")
    manager = make_user(owner, "manager")
    acct = setup["account"]
    assert api("GET", "/bank/accounts", cashier["token"]).status_code == 403
    assert api("POST", f"/bank/accounts/{acct['id']}/lines", manager["token"], json={
        "line_date": TODAY.isoformat(), "description": "x", "amount_ngwee": 100}).status_code == 403
    report = api("GET", "/reports/bank?days=30", owner)
    assert report.status_code == 200 and len(report.json()["rows"]) >= 2


def test_a_line_of_nothing_is_refused(setup):
    a1, acct = setup["a1"], setup["account"]
    r = api("POST", f"/bank/accounts/{acct['id']}/lines", a1["token"], json={
        "line_date": TODAY.isoformat(), "description": "nothing", "amount_ngwee": 0})
    assert r.status_code == 422
