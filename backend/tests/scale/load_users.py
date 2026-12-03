"""Makes the test people the load test signs in as, each cashier with an
open till, and writes them to /tmp/gbscale/people.json (scale stack only).
People are written straight into the scale database (the API's own sign-in
limits would otherwise slow making dozens of accounts); tills are opened
through the API like a cashier would."""
import json
import os
import sys
import uuid

import requests
from sqlalchemy import select

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from app.core.database import SessionLocal  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models.access import User  # noqa: E402

B = "http://127.0.0.1:18100/api/v1"
n = int(sys.argv[1]) if len(sys.argv) > 1 else 20
password = "Load-test-pw-" + uuid.uuid4().hex[:6]
hashed = hash_password(password)
out = {"owner": [{"email": "owner@greenbuffet.zm", "password": os.environ["GB_PASSWORD"]}]}
with SessionLocal() as db:
    for role, count in (("cashier", n), ("kitchen", max(2, n // 5)), ("manager", 3), ("accountant", 2)):
        out[role] = []
        for _ in range(count):
            email = f"load-{role}-{uuid.uuid4().hex[:6]}@test.zm"
            db.add(User(email=email, name=f"Load {role}", role_id=role, password_hash=hashed, is_active=True,
                        must_change_password=False, created_by="load-test"))
            out[role].append({"email": email, "password": password})
    db.commit()
for c in out["cashier"]:
    t = requests.post(B + "/auth/login", json=c).json()["token"]
    requests.post(B + "/sales/shifts", headers={"Authorization": f"Bearer {t}", "Idempotency-Key": uuid.uuid4().hex},
                  json={"float_ngwee": 50000})
tok = requests.post(B + "/auth/login", json=out["owner"][0]).json()["token"]
products = requests.get(B + "/menu/products", headers={"Authorization": f"Bearer {tok}"}).json()
out["products"] = [{"id": p["id"]} for p in products if not p["option_groups"] and p["is_active"] and p["is_available"]]
json.dump(out, open("/tmp/gbscale/people.json", "w"))
print({k: len(v) for k, v in out.items()})
