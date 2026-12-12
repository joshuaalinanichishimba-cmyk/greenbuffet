"""Encrypted, checkable backups of the whole database (1.46.0).

Why not pg_dump: the hosted server's Python image does not ship a pg_dump
that matches PostgreSQL 18, and the backups folder on that server is wiped at
every deploy. So the backup is made here, in Python, and handed straight to
an owner's device as one encrypted file. Nothing is left on the server.

What is in the file (format "gb-backup-1"):

    GBBKP1\\n | salt (16) | nonce prefix (8) | chunks...

each chunk = 4-byte length + AES-256-GCM ciphertext of up to 1 MB of a
.tar.gz, with the chunk number and a last-chunk flag bound in as associated
data, so chunks cannot be reordered, dropped or cut short unnoticed. The key
comes from the owner's passphrase through scrypt; the passphrase is never
stored or logged. Without it the file cannot be read, by anyone.

Inside the .tar.gz: data/<table>.csv for every table (COPY ... CSV HEADER),
read in one REPEATABLE READ, READ ONLY transaction so all tables are from the
same moment, and manifest.json with the app version, schema revision, and
each table's row count and SHA-256. Uploaded files kept in the database are
in the documents table, so they come along.

Restoring is done only into a separate, empty database (restore() refuses
the live one), and the result is checked against the manifest.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import secrets
import struct
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

MAGIC = b"GBBKP1\n"
CHUNK = 1024 * 1024
FORMAT = "gb-backup-1"


class BackupError(Exception):
    """A plain sentence for the person running the backup."""


def passphrase_problem(passphrase: str) -> str:
    if len(passphrase) < 12:
        return "Use a passphrase of at least 12 characters (a short sentence is easiest to remember)."
    if len(set(passphrase)) < 6:
        return "That passphrase is too repetitive. Use a short sentence."
    return ""


def _key(passphrase: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(passphrase.encode("utf-8"))


def _aad(index: int, last: bool) -> bytes:
    return FORMAT.encode() + struct.pack(">IB", index, 1 if last else 0)


def _nonce(prefix: bytes, index: int) -> bytes:
    return prefix + struct.pack(">I", index)


# ---- making ------------------------------------------------------------------------------

def _tables(conn) -> list[str]:
    return [r[0] for r in conn.execute(text(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' "
        "AND table_type = 'BASE TABLE' ORDER BY table_name")).all()]


def _dump_plain(engine: Engine, out_path: Path, app_version: str, schema_head: str) -> dict:
    """Writes the .tar.gz and returns the manifest."""
    manifest: dict = {"format": FORMAT, "created_at": datetime.now(timezone.utc).isoformat(),
                      "app_version": app_version, "schema_head": schema_head, "tables": {}}
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        raw = conn.connection.driver_connection
        tables = _tables(conn)
        with tarfile.open(out_path, "w:gz", compresslevel=6) as tar:
            for table in tables:
                with tempfile.TemporaryFile() as part:
                    digest = hashlib.sha256()
                    lines = 0
                    with raw.cursor() as cur:
                        with cur.copy(f'COPY (SELECT * FROM "{table}") TO STDOUT WITH (FORMAT csv, HEADER true)') as copy:
                            for block in copy:
                                data = bytes(block)
                                part.write(data)
                                digest.update(data)
                                lines += data.count(b"\n")
                    size = part.tell()
                    part.seek(0)
                    info = tarfile.TarInfo(f"data/{table}.csv")
                    info.size = size
                    tar.addfile(info, part)
                    rows = conn.execute(text(f'SELECT count(*) FROM "{table}"')).scalar_one()
                    # Column types, so a restore can rebuild columns and
                    # tables that the current code no longer declares.
                    cols = conn.execute(text(
                        "SELECT a.attname, format_type(a.atttypid, a.atttypmod) FROM pg_attribute a "
                        "WHERE a.attrelid = CAST(:t AS regclass) AND a.attnum > 0 AND NOT a.attisdropped "
                        "ORDER BY a.attnum"), {"t": f'public."{table}"'}).all()
                    manifest["tables"][table] = {"rows": int(rows), "sha256": digest.hexdigest(), "bytes": size,
                                                 "columns": [[c[0], c[1]] for c in cols]}
            body = json.dumps(manifest, indent=1).encode()
            info = tarfile.TarInfo("manifest.json")
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
        conn.rollback()
    return manifest


def _encrypt(plain_path: Path, out_path: Path, passphrase: str) -> str:
    """Encrypts chunk by chunk; returns the SHA-256 of the encrypted file."""
    salt, prefix = secrets.token_bytes(16), secrets.token_bytes(8)
    aes = AESGCM(_key(passphrase, salt))
    digest = hashlib.sha256()
    with open(plain_path, "rb") as src, open(out_path, "wb") as dst:
        head = MAGIC + salt + prefix
        dst.write(head)
        digest.update(head)
        index = 0
        current = src.read(CHUNK)
        while True:
            following = src.read(CHUNK)
            last = not following
            sealed = aes.encrypt(_nonce(prefix, index), current, _aad(index, last))
            piece = struct.pack(">I", len(sealed)) + sealed
            dst.write(piece)
            digest.update(piece)
            if last:
                break
            current, index = following, index + 1
    return digest.hexdigest()


def create(engine: Engine, passphrase: str, app_version: str, schema_head: str) -> tuple[Path, dict, str]:
    """(encrypted file, manifest, sha256). The caller sends the file and removes it."""
    problem = passphrase_problem(passphrase)
    if problem:
        raise BackupError(problem)
    work = Path(tempfile.mkdtemp(prefix="gb-backup-"))
    plain = work / "backup.tar.gz"
    sealed = work / "backup.gbbak"
    try:
        manifest = _dump_plain(engine, plain, app_version, schema_head)
        sha = _encrypt(plain, sealed, passphrase)
    finally:
        if plain.exists():
            plain.unlink()
    if not sealed.exists() or sealed.stat().st_size <= len(MAGIC) + 24:
        raise BackupError("The backup file came out empty.")
    return sealed, manifest, sha


# ---- reading back -------------------------------------------------------------------------

def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def decrypt(sealed_path: Path, passphrase: str, out_path: Path) -> None:
    with open(sealed_path, "rb") as src, open(out_path, "wb") as dst:
        if src.read(len(MAGIC)) != MAGIC:
            raise BackupError("This is not a Green Buffet backup file.")
        salt, prefix = src.read(16), src.read(8)
        aes = AESGCM(_key(passphrase, salt))
        index, finished = 0, False
        while True:
            size_bytes = src.read(4)
            if not size_bytes:
                break
            if finished:
                raise BackupError("The file has extra data after its end.")
            (size,) = struct.unpack(">I", size_bytes)
            sealed = src.read(size)
            if len(sealed) != size:
                raise BackupError("The file is cut short.")
            plain = None
            for last in (False, True):
                try:
                    plain = aes.decrypt(_nonce(prefix, index), sealed, _aad(index, last))
                    finished = last
                    break
                except Exception:
                    continue
            if plain is None:
                raise BackupError("Wrong passphrase, or the file has been changed or damaged.")
            dst.write(plain)
            index += 1
        if not finished:
            raise BackupError("The file is cut short: its last part is missing.")


def verify(sealed_path: Path, passphrase: str) -> dict:
    """Decrypts and checks every table against the manifest. Proves the file
    is whole and readable; only a restore proves the data loads."""
    work = Path(tempfile.mkdtemp(prefix="gb-verify-"))
    plain = work / "backup.tar.gz"
    try:
        decrypt(sealed_path, passphrase, plain)
        problems: list[str] = []
        with tarfile.open(plain, "r:gz") as tar:
            m = tar.extractfile("manifest.json")
            if m is None:
                raise BackupError("The backup has no manifest.")
            manifest = json.loads(m.read())
            for table, meta in manifest["tables"].items():
                member = tar.extractfile(f"data/{table}.csv")
                if member is None:
                    problems.append(f"{table}: missing")
                    continue
                digest = hashlib.sha256()
                for block in iter(lambda: member.read(CHUNK), b""):
                    digest.update(block)
                if digest.hexdigest() != meta["sha256"]:
                    problems.append(f"{table}: contents do not match the manifest")
        return {"ok": not problems, "problems": problems, "manifest": manifest,
                "tables": len(manifest["tables"]), "rows": sum(t["rows"] for t in manifest["tables"].values())}
    finally:
        for f in work.iterdir():
            f.unlink()
        work.rmdir()


# ---- restoring (separate database only) -------------------------------------------------

def _same_database(a: str, b: str) -> bool:
    from sqlalchemy.engine import make_url
    ua, ub = make_url(a), make_url(b)
    return (ua.host or "", ua.port or 5432, ua.database) == (ub.host or "", ub.port or 5432, ub.database)


def restore(sealed_path: Path, passphrase: str, target_url: str, live_url: str, expected_head: str,
            allow_other_schema: bool = False) -> dict:
    """Loads a backup into an EMPTY separate database and checks it."""
    import time
    started = time.monotonic()
    if _same_database(target_url, live_url):
        raise BackupError("Refused: that is the live database. Restore into a separate, empty database.")
    report = verify(sealed_path, passphrase)
    if not report["ok"]:
        raise BackupError("The backup failed its checks: " + "; ".join(report["problems"][:5]))
    manifest = report["manifest"]
    if manifest["schema_head"] != expected_head and not allow_other_schema:
        raise BackupError(f"The backup is from schema {manifest['schema_head']}, this code expects {expected_head}. "
                          "Restore with the matching release, or pass allow_other_schema after checking.")
    target = create_engine(target_url, future=True)
    with target.connect() as conn:
        busy = conn.execute(text("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")).scalar_one()
    if busy:
        raise BackupError("Refused: the target database is not empty.")
    from app.models import Base  # noqa: F401 - registers every model
    from app.models.base import Base as ModelBase
    ModelBase.metadata.create_all(target)
    # Columns and tables kept from retired features (history, never dropped)
    # are rebuilt from the backup's own column list, so nothing is left out.
    rebuilt: list[str] = []
    with target.begin() as conn:
        for table, meta in manifest["tables"].items():
            cols = meta.get("columns") or []
            if not cols:
                continue
            have = {r[0] for r in conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=:t"),
                {"t": table}).all()}
            if not have:
                body = ", ".join(f'"{n}" {t}' for n, t in cols)
                conn.execute(text(f'CREATE TABLE "{table}" ({body})'))
                rebuilt.append(f"{table} (table)")
                continue
            for name, kind in cols:
                if name not in have:
                    conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {kind}'))
                    rebuilt.append(f"{table}.{name}")
    work = Path(tempfile.mkdtemp(prefix="gb-restore-"))
    plain = work / "backup.tar.gz"
    loaded, skipped = {}, []
    try:
        decrypt(sealed_path, passphrase, plain)
        order = [t.name for t in ModelBase.metadata.sorted_tables]
        known = set(order)
        with target.connect() as conn, tarfile.open(plain, "r:gz") as tar:
            raw = conn.connection.driver_connection
            with conn.begin():
                if "alembic_version" in manifest["tables"]:
                    conn.execute(text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)"))
                    order.append("alembic_version")
                extra = [t for t in manifest["tables"] if t not in known and t != "alembic_version"]
                for table in [t for t in order if t in manifest["tables"]] + extra:
                    member = tar.extractfile(f"data/{table}.csv")
                    header = member.readline()
                    columns = ",".join(f'"{c}"' for c in header.decode().strip().split(","))
                    with raw.cursor() as cur:
                        with cur.copy(f'COPY "{table}" ({columns}) FROM STDIN WITH (FORMAT csv)') as copy:
                            for block in iter(lambda: member.read(CHUNK), b""):
                                copy.write(block)
                    loaded[table] = conn.execute(text(f'SELECT count(*) FROM "{table}"')).scalar_one()
                skipped = []
            checks = _checks(conn, manifest, loaded)
    finally:
        for f in work.iterdir():
            f.unlink()
        work.rmdir()
        target.dispose()
    return {"ok": all(c["ok"] for c in checks), "checks": checks, "loaded_tables": len(loaded),
            "skipped_tables": skipped, "rebuilt_from_backup": rebuilt, "seconds": round(time.monotonic() - started, 1),
            "backup_created_at": manifest["created_at"], "schema_head": manifest["schema_head"]}


def _checks(conn, manifest: dict, loaded: dict) -> list[dict]:
    out = []
    wrong = [t for t, n in loaded.items() if n != manifest["tables"][t]["rows"]]
    out.append({"check": "Row counts match the backup", "ok": not wrong,
                "detail": "all tables" if not wrong else ", ".join(wrong[:10])})

    def one(label, sql, good=lambda v: v == 0):
        try:
            value = conn.execute(text(sql)).scalar_one()
            out.append({"check": label, "ok": good(value), "detail": str(value)})
        except Exception as exc:  # a table not in this release
            out.append({"check": label, "ok": False, "detail": f"could not check: {type(exc).__name__}"})

    one("Journal entries balance", "SELECT count(*) FROM (SELECT entry_id FROM journal_lines GROUP BY entry_id "
        "HAVING sum(debit_ngwee) <> sum(credit_ngwee)) x")
    one("Owner accounts present", "SELECT count(*) FROM users WHERE role_id = 'owner' AND is_active", lambda v: v >= 1)
    one("Staff numbers unique", "SELECT count(*) - count(DISTINCT number) FROM employees")
    one("Every payment belongs to an order", "SELECT count(*) FROM payments p LEFT JOIN orders o ON o.id = p.order_id "
        "WHERE o.id IS NULL")
    one("Stock moves point at real items", "SELECT count(*) FROM stock_moves m LEFT JOIN ingredients i "
        "ON i.id = m.ingredient_id WHERE i.id IS NULL")
    return out
