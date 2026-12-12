"""Backups and recovery, stored uploads, and the staff-record repair (1.46.0).
Against the isolated test server and database. The full restore into a
separate database is exercised by test_restore_round_trip below only when a
scratch database is available (GB_RESTORE_TARGET), because creating one needs
rights the test account does not have.
"""
from __future__ import annotations

import io
import os
import re
import uuid
from pathlib import Path

import pytest
import requests
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.access import User
from app.models.files import Document
from app.models.ops import BackupRecord
from app.models.people import Employee
from test_money_flows import BASE, OWNER, api, login, make_user

PASS = "a long enough backup passphrase"


@pytest.fixture(scope="module")
def owner():
    return login(**OWNER)


def take(token, password, passphrase=PASS, again=None, note="test backup"):
    return requests.post(f"{BASE}/it/backups", headers={"Authorization": f"Bearer {token}"}, data={
        "password": password, "passphrase": passphrase, "passphrase_again": again if again is not None else passphrase,
        "note": note}, timeout=300)


def test_only_owners_take_backups_and_staff_cannot_see_them(owner):
    it = make_user(owner, "it")
    assert api("GET", "/it/backups", it["token"]).status_code == 200
    assert api("GET", "/it/backups", it["token"]).json()["may_take"] is False
    assert take(it["token"], it["password"]).status_code == 403
    cashier = make_user(owner, "cashier")
    assert api("GET", "/it/backups", cashier["token"]).status_code == 403


def test_a_backup_needs_the_password_and_a_good_passphrase(owner):
    assert take(owner, "wrong password").status_code == 403
    assert take(owner, OWNER["password"], passphrase="short").status_code == 422
    assert take(owner, OWNER["password"], again="something else entirely").status_code == 422


def test_a_backup_is_made_recorded_and_checked(owner, tmp_path: Path):
    r = take(owner, OWNER["password"])
    assert r.status_code == 200, r.text[:300]
    ref = r.headers["X-Backup-Reference"]
    assert re.fullmatch(r"GB-BKP-\d{8}-\d{4}", ref)
    content = r.content
    assert content.startswith(b"GBBKP1\n") and len(content) > 1000
    import hashlib
    assert hashlib.sha256(content).hexdigest() == r.headers["X-Backup-Sha256"]
    # No plain table data in the file: it is encrypted.
    assert b"journal_entries" not in content and b"owner" not in content[:5000]
    with SessionLocal() as db:
        rec = db.scalar(select(BackupRecord).where(BackupRecord.reference == ref))
        assert rec.status == "created" and rec.tables > 50 and rec.rows > 0 and rec.sha256 == r.headers["X-Backup-Sha256"]
        rid = rec.id
    summary = api("GET", "/it/backups", owner).json()
    assert summary["last"]["reference"] == ref and summary["state"] == "verification_required"

    def check(data: bytes, passphrase: str):
        return requests.post(f"{BASE}/it/backups/{rid}/verify", headers={"Authorization": f"Bearer {owner}"},
                             files={"file": ("b.gbbak", io.BytesIO(data))}, data={"passphrase": passphrase}, timeout=300)
    assert check(content[:-10] + b"0123456789", PASS).status_code == 409     # not the same file
    assert check(content, "not the right passphrase").status_code == 422
    ok = check(content, PASS)
    assert ok.status_code == 200, ok.text
    assert ok.json()["backup"]["status"] == "verified"
    assert api("GET", "/it/backups", owner).json()["state"] == "operational"
    it = make_user(owner, "it")
    assert requests.post(f"{BASE}/it/backups/{rid}/verify", headers={"Authorization": f"Bearer {it['token']}"},
                         files={"file": ("b.gbbak", io.BytesIO(content))}, data={"passphrase": PASS}).status_code == 403
    # Kept for the optional restore test.
    (tmp_path.parent / "last.gbbak").write_bytes(content)


def test_recent_backup_is_found_for_high_risk_work():
    from app.api.v1.backups import recent_backup
    with SessionLocal() as db:
        assert recent_backup(db, 24) is not None


@pytest.mark.skipif(not os.environ.get("GB_RESTORE_TARGET"), reason="needs an empty scratch database")
def test_restore_round_trip(tmp_path: Path):
    from app.core.config import settings
    from app.migrate import HEAD
    from app.services import backup as B
    from app.core.database import engine
    path, manifest, _ = B.create(engine, PASS, "test", HEAD)
    report = B.restore(path, PASS, os.environ["GB_RESTORE_TARGET"], settings.DATABASE_URL, HEAD)
    assert report["ok"], report["checks"]


def test_restore_refuses_the_live_database(tmp_path: Path):
    from app.core.config import settings
    from app.core.database import engine
    from app.migrate import HEAD
    from app.services import backup as B
    path, _, _ = B.create(engine, PASS, "test", HEAD)
    with pytest.raises(B.BackupError, match="live database"):
        B.restore(path, PASS, settings.DATABASE_URL, settings.DATABASE_URL, HEAD)
    path.unlink()


# ---- uploads kept in the database ---------------------------------------------------

def test_an_uploaded_file_is_kept_in_the_database_and_served_from_it(owner):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (80, 60), (200, 40, 40)).save(buf, "PNG")
    r = requests.post(f"{BASE}/settings/files", headers={"Authorization": f"Bearer {owner}"},
                      files={"file": ("receipt.png", buf.getvalue(), "image/png")},
                      data={"kind": "receipt", "attached_to": "other"}, timeout=30)
    assert r.status_code in (200, 201), r.text
    fid = r.json()["id"]
    with SessionLocal() as db:
        doc = db.get(Document, fid)
        assert doc.content_bytes and doc.content_bytes == buf.getvalue() and doc.thumb_bytes
    got = requests.get(f"{BASE}/settings/files/{fid}", headers={"Authorization": f"Bearer {owner}"}, timeout=30)
    assert got.status_code == 200 and got.content == buf.getvalue()
    small = requests.get(f"{BASE}/settings/files/{fid}?thumb=true", headers={"Authorization": f"Bearer {owner}"})
    assert small.status_code == 200 and small.headers["content-type"] == "image/jpeg"


# ---- staff records in the repair centre ----------------------------------------------

def test_it_finds_and_repairs_accounts_without_a_staff_record(owner):
    tag = uuid.uuid4().hex[:6]
    with SessionLocal() as db:
        u = User(name=f"Orphan {tag}", username=f"orphan{tag}", role_id="kitchen", password_hash="x", created_by="test")
        db.add(u)
        db.commit()
        uid = u.id
    it = make_user(owner, "it")
    checks = {c["key"]: c for c in api("GET", "/it/integrity", it["token"]).json()}
    assert checks["accounts_without_staff_record"]["count"] >= 1
    assert checks["accounts_without_staff_record"]["repair"] == "repair_staff_records"
    preview = api("POST", "/it/repairs/repair_staff_records/preview", it["token"], json={"reason": "test repair"})
    assert preview.status_code == 200 and any(i["ref"] == f"Orphan {tag}" for i in preview.json()["items"])
    run = api("POST", "/it/repairs/repair_staff_records/run", it["token"], json={"reason": "orphan account test"})
    assert run.status_code == 200, run.text
    assert run.json()["status"] in ("succeeded", "partial")
    with SessionLocal() as db:
        e = db.scalar(select(Employee).where(Employee.user_id == uid))
        assert e is not None and e.number.startswith("GB") and e.basic_ngwee == 0
    again = api("POST", "/it/repairs/repair_staff_records/run", it["token"], json={"reason": "second run changes nothing"})
    assert again.json()["affected"] == 0
    cashier = make_user(owner, "cashier")
    assert api("POST", "/it/repairs/repair_staff_records/run", cashier["token"],
               json={"reason": "not allowed"}).status_code == 403


def test_the_pg_dump_repair_is_gone_and_restore_is_not_a_button(owner):
    it = make_user(owner, "it")
    body = api("GET", "/it/repairs", it["token"]).json()
    assert "run_backup" not in {r["key"] for r in body["repairs"]}
    assert any("Restore a backup" == n["label"] for n in body["not_available"])
