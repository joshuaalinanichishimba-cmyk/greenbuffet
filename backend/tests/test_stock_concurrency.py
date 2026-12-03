"""Stock levels stay right when tills sell the same thing at the same moment.

The stock level is a running total kept beside the movements. Before 1.35.0
it was read, changed in Python and written back without a lock, so two sales
of the same dish at the same moment could both start from the same figure and
one deduction was lost. The movements were right; the level shown on screen
drifted. The load test found it: levels differed from the sum of movements.
"""
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.models.menu import Product
from app.models.stock import StockLevel, StockMove
from test_money_flows import api, make_user, order, owner, pay  # noqa: F401


def _drift(ingredient_ids):
    with SessionLocal() as db:
        out = {}
        for i in ingredient_ids:
            level = db.scalar(select(StockLevel.quantity_milli).where(StockLevel.ingredient_id == i)) or 0
            moved = db.scalar(select(func.coalesce(func.sum(StockMove.quantity_milli), 0))
                              .where(StockMove.ingredient_id == i))
            out[i] = level - moved
        return out


def test_simultaneous_sales_of_one_dish_keep_the_level_equal_to_the_movements(owner):  # noqa: F811
    with SessionLocal() as db:
        product = next(p for p in db.scalars(select(Product).where(Product.is_active.is_(True))).all()
                       if p.recipe and not p.option_links and p.price_ngwee > 0 and p.is_available)
        dish = {"id": product.id}
        ingredients = sorted({r.ingredient_id for r in product.recipe})
    before = _drift(ingredients)

    tills = []
    for _ in range(4):
        c = make_user(owner, "cashier")
        assert api("POST", "/sales/shifts", c["token"], key=True, json={"float_ngwee": 10000}).status_code == 201
        tills.append(c)
    orders = [(c["token"], order(c["token"], dish).json()) for c in tills for _ in range(5)]

    def sell(pair):
        token, o = pair
        return pay(token, o["id"], method="cash", amount_ngwee=o["total_ngwee"],
                   tendered_ngwee=o["total_ngwee"]).status_code

    with ThreadPoolExecutor(max_workers=12) as pool:
        codes = list(pool.map(sell, orders))
    assert codes.count(200) == len(orders), codes
    assert _drift(ingredients) == before
