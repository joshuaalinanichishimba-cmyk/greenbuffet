"""Direct API requests by every role against what that role must not do,
so permissions are proved at the server, not by hidden menu items.

    python -m pytest tests/test_role_matrix.py

Each line is a request a role is refused (403), straight from the role
definitions in app/core/permissions.py (DEFAULT_ROLES) and the governance
rules: IT keeps the system running but sees no money or pay; a business
analyst reads and changes nothing; a cashier has the till; the kitchen has
the kitchen; an accountant runs the books but not accounts or the system; a
manager runs the day but does not approve payroll or close the books. The
bodies are empty: a permission check must refuse before a body is even read.
"""
import pytest

from test_money_flows import OWNER, api, login, make_user

X = "00000000000000000000000000000000"  # an id that exists nowhere

MONEY_AND_PAY = [
    ("GET", "/books/trial-balance"), ("GET", "/books/journal"), ("GET", "/books/balance-sheet"),
    ("POST", "/books/journal"), ("GET", "/people/payroll/runs"), ("POST", "/people/payroll/runs"),
    ("GET", "/people/payroll/rates"), ("GET", "/bank/accounts"), ("GET", "/expenses"),
    ("POST", f"/sales/orders/{X}/refund"), ("POST", f"/expenses/{X}/approve"),
]
ADMIN = [("POST", "/admin/users"), ("PATCH", f"/admin/users/{X}"), ("POST", "/admin/roles"),
         ("PUT", "/admin/roles/cashier"), ("PUT", "/settings")]
SYSTEM = [("GET", "/it/overview"), ("GET", "/it/security"), ("POST", "/it/controls/sales"),
          ("POST", f"/it/repairs/close_expired_sessions/run"), ("POST", "/it/diagnostics")]
WRITES_ANYTHING = [("POST", "/sales/orders"), ("POST", "/expenses"), ("POST", "/books/journal"),
                   ("POST", "/people/payroll/runs"), ("POST", "/menu/products"), ("POST", "/books/periods/2026-01/close"),
                   ("POST", f"/sales/orders/{X}/refund"), ("PUT", "/settings"), ("POST", "/admin/users")]

REFUSED = {
    # A cashier may ask for a refund (refunds.request: a manager approves it)
    # and, by design, sees the payments screen to match mobile money
    # references at the till (pos.use); both are left out here on purpose.
    "cashier": [r for r in MONEY_AND_PAY if r[1] != f"/sales/orders/{X}/refund"] + ADMIN + SYSTEM
    + [("GET", "/analytics/meta"), ("GET", "/people/employees"), ("POST", "/menu/products")],
    "kitchen": MONEY_AND_PAY + ADMIN + SYSTEM + [("POST", "/sales/orders"), ("GET", "/dashboard/payments"),
                                                 ("GET", "/people/employees"), ("GET", "/analytics/meta")],
    "it": MONEY_AND_PAY + ADMIN[:4] + [("GET", "/people/employees"), ("GET", "/analytics/meta"),
                                       ("POST", "/sales/orders"), ("GET", "/dashboard/payments"),
                                       ("POST", "/menu/products")],
    "analyst": WRITES_ANYTHING + SYSTEM + [("PUT", "/people/payroll/rates")],
    "accountant": ADMIN + SYSTEM + [("POST", "/menu/products")],
    "manager": [("POST", f"/people/payroll/runs/{X}/approve"), ("POST", "/books/periods/2026-01/close"),
                ("PUT", "/admin/roles/cashier"), ("POST", "/admin/roles")],
}


@pytest.fixture(scope="module")
def tokens():
    owner = login(**OWNER)
    return {role: make_user(owner, role)["token"] for role in REFUSED}


@pytest.mark.parametrize("role", list(REFUSED))
def test_each_role_is_refused_what_it_must_not_do(tokens, role):
    allowed = []
    for method, path in REFUSED[role]:
        r = api(method, path, tokens[role], key=method != "GET", json={})
        if r.status_code != 403:
            allowed.append(f"{method} {path} -> {r.status_code}")
    assert not allowed, f"{role} was not refused: {allowed}"


def test_without_a_sign_in_nothing_is_open():
    for method, path in MONEY_AND_PAY + ADMIN + SYSTEM:
        assert api(method, path, json={}).status_code == 401, path
