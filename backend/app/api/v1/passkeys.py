"""Passkeys: signing in with the phone's or computer's own lock (1.40.0).

Simple version:
- Signed in with a password, a person can add a passkey under Profile →
  Security. Their phone or computer asks for a fingerprint, face or device
  PIN (the operating system decides which), and makes a key pair. The
  restaurant keeps only the public half; nothing about the fingerprint, face
  or device PIN ever leaves the device.
- Signing in with it, the device proves it still holds the private half, and
  that the person unlocked it just now. A passkey only works on the address
  it was made for (pos.thegreenbuffet.com), so a look-alike site cannot use it.

Technical version: py_webauthn (Duo). Relying party id and allowed origins
from WEBAUTHN_RP_ID / WEBAUTHN_ORIGINS, else from APP_URL. Registration
needs the password again, resident keys and user verification; sign-in
requires user verification. Challenges are single-use rows in
auth_challenges (5 minutes). A signature counter that goes backwards (a
cloned authenticator) is refused and reported.
"""
from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from urllib.parse import urlparse

import webauthn
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor, ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app.api.v1 import auth as _auth
from app.api.v1.staffauth import _password_again, _target
from app.core.config import settings
from app.core.database import get_db
from app.core.net import client_ip
from app.core.permissions import current_user, require_fresh, requires
from app.services.accounts import describe_device
from app.models.access import LoginAttempt, User
from app.models.staffauth import PasskeyCredential
from app.schemas.access import LoginOut
from app.services import authpolicy, staffcreds
from app.services.accounts import notify
from app.services.audit import record
from app.services.ops import security_event

router = APIRouter(tags=["passkeys"])

SECONDS = 300
RP_NAME = "The Green Buffet"


def rp_id() -> str:
    if settings.WEBAUTHN_RP_ID.strip():
        return settings.WEBAUTHN_RP_ID.strip().lower()
    return (urlparse(settings.APP_URL).hostname or "localhost").lower()


def origins() -> list[str]:
    listed = [o.strip().rstrip("/") for o in settings.WEBAUTHN_ORIGINS.split(",") if o.strip()]
    if listed:
        return listed
    parsed = urlparse(settings.APP_URL)
    return [f"{parsed.scheme}://{parsed.netloc}"]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _client_challenge(credential: dict) -> str:
    """The challenge the browser says it signed, read from clientDataJSON
    (checked again, cryptographically, by the library)."""
    try:
        raw = credential["response"]["clientDataJSON"]
        data = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
        return str(data.get("challenge", ""))
    except Exception:
        return ""


def _out(c: PasskeyCredential) -> dict:
    return {"id": c.id, "name": c.name, "device": c.device, "synced": c.backed_up,
            "created_at": c.created_at.isoformat(), "last_used_at": c.last_used_at.isoformat() if c.last_used_at else None}


# ---- adding a passkey --------------------------------------------------------------------

class RegisterStartIn(BaseModel):
    password: str = Field(min_length=1, max_length=200)


@router.post("/auth/passkeys/register/options")
def register_options(body: RegisterStartIn, request: Request, user: User = Depends(current_user),
                     db: Session = Depends(get_db)) -> dict:
    if not authpolicy.passkey_allowed(db, user.role):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Passkeys are switched off for {user.role.label} accounts.")
    _password_again(db, user, body.password, request)
    existing = db.scalars(select(PasskeyCredential).where(PasskeyCredential.user_id == user.id,
                                                          PasskeyCredential.revoked_at.is_(None))).all()
    challenge = staffcreds.issue_challenge(db, "pk_reg", user_id=user.id, seconds=SECONDS)
    options = webauthn.generate_registration_options(
        rp_id=rp_id(), rp_name=RP_NAME,
        user_id=user.id.encode(), user_name=user.username or user.email or user.employee_no or user.name,
        user_display_name=user.name, challenge=base64url_to_bytes(challenge), timeout=SECONDS * 1000,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED, user_verification=UserVerificationRequirement.REQUIRED),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(c.credential_id)) for c in existing],
    )
    db.commit()
    return {"options": json.loads(webauthn.options_to_json(options))}


class RegisterIn(BaseModel):
    credential: dict
    name: str = Field(default="", max_length=60)


@router.post("/auth/passkeys/register")
def register(body: RegisterIn, request: Request, user: User = Depends(current_user),
             db: Session = Depends(get_db)) -> dict:
    if not authpolicy.passkey_allowed(db, user.role):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Passkeys are switched off for {user.role.label} accounts.")
    claimed = _client_challenge(body.credential)
    row = staffcreds.take_challenge(db, "pk_reg", claimed, user_id=user.id)
    if not row or row.user_id != user.id:
        db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That took too long or was already used. Try again.")
    try:
        verified = webauthn.verify_registration_response(
            credential=body.credential, expected_challenge=base64url_to_bytes(row.value), expected_rp_id=rp_id(),
            expected_origin=origins(), require_user_verification=True)
    except Exception as exc:
        security_event(db, "passkey_failed", "medium", f"Passkey set-up refused: {str(exc)[:120]}",
                       account=staffcreds.sign_in_key(user), ip=client_ip(request), path=request.url.path,
                       every_seconds=30)
        db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This device's answer could not be checked. Try again.")
    credential_id = bytes_to_base64url(verified.credential_id)
    if db.scalar(select(PasskeyCredential.id).where(PasskeyCredential.credential_id == credential_id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "This passkey is already set up.")
    device, browser = describe_device(request.headers.get("user-agent", ""))
    transports = body.credential.get("response", {}).get("transports") or []
    passkey = PasskeyCredential(
        user_id=user.id, credential_id=credential_id,
        public_key=bytes_to_base64url(verified.credential_public_key), sign_count=verified.sign_count,
        transports=",".join(str(t) for t in transports)[:120], name=(body.name.strip() or f"{device}, {browser}")[:60],
        device=f"{device}, {browser}"[:80], aaguid=str(verified.aaguid)[:40],
        backed_up=bool(verified.credential_backed_up), created_at=_now())
    db.add(passkey)
    record(db, user.name, "security", "Passkey added", passkey.name, user.id)
    security_event(db, "passkey_added", "low", f"{user.name} added a passkey ({passkey.device})",
                   account=staffcreds.sign_in_key(user), ip=client_ip(request), path=request.url.path, every_seconds=0)
    notify(db, [user], "security", "A passkey was added to your account",
           f"{passkey.name}. If this was not you, remove it under Security and tell an owner.",
           "/profile/security", "warn", optional=False)
    from app.services import email as mail
    mail.send_security_change(db, user, "Quick sign-in was set up on your Green Buffet account", [
        f"Quick sign-in (fingerprint, face or device PIN) was set up as \"{passkey.name}\" on {passkey.device}.",
        "If this was you, there is nothing to do.",
        "If not, open My profile, Security, remove it, and change your password."])
    db.commit()
    return _out(passkey)


@router.get("/auth/passkeys")
def my_passkeys(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(PasskeyCredential).where(PasskeyCredential.user_id == user.id,
                                                      PasskeyCredential.revoked_at.is_(None))
                      .order_by(PasskeyCredential.created_at)).all()
    return [_out(c) for c in rows]


@router.post("/auth/passkeys/{passkey_id}/remove")
def remove_mine(passkey_id: str, request: Request, user: User = Depends(require_fresh("credentials")),
                db: Session = Depends(get_db)) -> dict:
    row = db.get(PasskeyCredential, passkey_id)
    if not row or row.user_id != user.id or row.revoked_at:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That passkey is not on your account.")
    row.revoked_at, row.revoked_by = _now(), user.name
    record(db, user.name, "security", "Passkey removed", row.name, user.id)
    security_event(db, "passkey_removed", "low", f"{user.name} removed a passkey", ip=client_ip(request),
                   account=staffcreds.sign_in_key(user), every_seconds=0)
    from app.services import email as mail
    mail.send_security_change(db, user, "A quick sign-in was removed from your Green Buffet account", [
        f"The quick sign-in \"{row.name}\" was removed from your account.",
        "If this was you, there is nothing to do. If not, change your password and tell an owner."])
    db.commit()
    return {"ok": True}


class ManagerRemoveIn(BaseModel):
    reason: str = Field(min_length=3, max_length=200)


@router.post("/staff-auth/people/{user_id}/passkeys/remove")
def remove_for(user_id: str, body: ManagerRemoveIn, db: Session = Depends(get_db),
               manager: User = Depends(requires("staff.manage", "hr.manage"))) -> dict:
    """Removes every passkey of an account (a lost or stolen phone)."""
    target = _target(db, manager, user_id)
    rows = db.scalars(select(PasskeyCredential).where(PasskeyCredential.user_id == target.id,
                                                      PasskeyCredential.revoked_at.is_(None))).all()
    for row in rows:
        row.revoked_at, row.revoked_by = _now(), manager.name
    record(db, manager.name, "security", "Passkeys removed", f"{target.name}: {len(rows)}. {body.reason}", target.id)
    security_event(db, "passkey_removed", "medium", f"{manager.name} removed {target.name}'s passkeys",
                   account=f"user:{target.id}", every_seconds=0)
    notify(db, [target], "security", "Your passkeys were removed", f"By {manager.name}: {body.reason}",
           "/profile/security", "warn", optional=False)
    db.commit()
    return {"removed": len(rows)}


# ---- signing in with a passkey -----------------------------------------------------------------

@router.post("/auth/passkey/options")
def sign_in_options(db: Session = Depends(get_db)) -> dict:
    """A fresh challenge. No account is named: the device offers the
    passkeys it holds for this site, so the page reveals nobody's name."""
    challenge = staffcreds.issue_challenge(db, "pk_auth", seconds=SECONDS)
    options = webauthn.generate_authentication_options(
        rp_id=rp_id(), challenge=base64url_to_bytes(challenge), timeout=SECONDS * 1000,
        user_verification=UserVerificationRequirement.REQUIRED)
    db.commit()
    return {"options": json.loads(webauthn.options_to_json(options))}


class SignInIn(BaseModel):
    credential: dict


@router.post("/auth/passkey/verify", response_model=LoginOut)
def sign_in(body: SignInIn, request: Request, response: Response, db: Session = Depends(get_db)) -> LoginOut:
    request.state.response = response
    _auth._network_locked_out(db, request)
    refused = HTTPException(status.HTTP_401_UNAUTHORIZED,
                            "This passkey could not be used to sign in. Use your password instead.")
    credential_id = str(body.credential.get("id") or body.credential.get("rawId") or "")[:512]
    passkey = db.scalar(select(PasskeyCredential).where(PasskeyCredential.credential_id == credential_id))
    row = staffcreds.take_challenge(db, "pk_auth", _client_challenge(body.credential))
    user = db.get(User, passkey.user_id) if passkey else None
    key = staffcreds.sign_in_key(user) if user else "passkey:?"

    def fail(why: str, severity: str = "low") -> HTTPException:
        db.add(LoginAttempt(email=key, at=_now(), succeeded=False, ip=client_ip(request), device="passkey"))
        security_event(db, "passkey_failed", severity, why, account=key, ip=client_ip(request),
                       path=request.url.path, every_seconds=30)
        db.commit()
        return refused

    if not row:
        raise fail("Passkey sign-in with an unknown, used or expired challenge")
    if not passkey or passkey.revoked_at or not user or not user.is_active:
        raise fail("Passkey sign-in with a removed or unknown passkey, or a switched-off account")
    if not authpolicy.passkey_allowed(db, user.role):
        raise fail(f"Passkey sign-in refused: switched off for {user.role.label}")
    _auth._locked_out(db, key)
    try:
        verified = webauthn.verify_authentication_response(
            credential=body.credential, expected_challenge=base64url_to_bytes(row.value), expected_rp_id=rp_id(),
            expected_origin=origins(), credential_public_key=base64url_to_bytes(passkey.public_key),
            credential_current_sign_count=passkey.sign_count, require_user_verification=True)
    except Exception as exc:
        raise fail(f"Passkey check failed: {str(exc)[:120]}", "medium")
    if passkey.sign_count and verified.new_sign_count and verified.new_sign_count <= passkey.sign_count:
        raise fail(f"{user.name}'s passkey counter went backwards: possibly copied", "high")
    passkey.sign_count = verified.new_sign_count
    passkey.last_used_at = _now()
    security_event(db, "passkey_used", "low", f"{user.name} signed in with a passkey", account=key,
                   ip=client_ip(request), path=request.url.path, every_seconds=300)
    from app.services.accounts import PRIVILEGED
    if user.role_id in PRIVILEGED and not (user.email and user.email_verified_at):
        # Management accounts set up quick sign-in only after confirming
        # their own email; one without it signs in the usual way.
        raise fail(f"Passkey sign-in refused for {user.role.label}: email not confirmed")
    # A passkey is two checks in one: something the person has (the device
    # holding the key) and their fingerprint, face or device PIN, which the
    # device checks (user verification is required above). So it signs in
    # on its own, management included, with no emailed code (1.49.0). The
    # restaurant never sees the fingerprint or face, only a signature.
    return _auth._signed_in(db, user, request, method="passkey", how=f"passkey: {passkey.name}", strong=True)


# ---- quick sign-in for someone already signed in (1.49.0) --------------------------
#
# Used to unlock a locked screen and to "confirm it's you" before a sensitive
# action. The challenge is tied to the signed-in account and to its purpose,
# lasts five minutes and works once; only that account's own passkeys are
# offered and accepted; the fingerprint, face or PIN check is required.

PURPOSES = {"unlock": "pk_unlock", "confirm": "pk_confirm"}


def _own_passkeys(db: Session, user: User) -> list[PasskeyCredential]:
    return db.scalars(select(PasskeyCredential).where(PasskeyCredential.user_id == user.id,
                                                      PasskeyCredential.revoked_at.is_(None))).all()


def own_options(db: Session, user: User, purpose: str) -> dict | None:
    """Options for the device, or None when this account has no quick sign-in."""
    mine = _own_passkeys(db, user)
    if not mine or not authpolicy.passkey_allowed(db, user.role):
        return None
    challenge = staffcreds.issue_challenge(db, PURPOSES[purpose], user_id=user.id, seconds=SECONDS)
    options = webauthn.generate_authentication_options(
        rp_id=rp_id(), challenge=base64url_to_bytes(challenge), timeout=SECONDS * 1000,
        user_verification=UserVerificationRequirement.REQUIRED,
        allow_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(c.credential_id)) for c in mine])
    return json.loads(webauthn.options_to_json(options))


def verify_own(db: Session, user: User, credential: dict, purpose: str, request: Request) -> PasskeyCredential:
    """Checks a quick sign-in answer from the signed-in person's own device.
    Raises 401 with a plain message; details go to IT's security events."""
    refused = HTTPException(status.HTTP_401_UNAUTHORIZED,
                            "Quick sign-in could not be completed. Try again, or use your password.")
    credential_id = str(credential.get("id") or credential.get("rawId") or "")[:512]
    row = staffcreds.take_challenge(db, PURPOSES[purpose], _client_challenge(credential), user_id=user.id)
    passkey = db.scalar(select(PasskeyCredential).where(PasskeyCredential.credential_id == credential_id))

    def fail(why: str, severity: str = "low") -> HTTPException:
        security_event(db, "passkey_failed", severity, f"{purpose}: {why}", account=staffcreds.sign_in_key(user),
                       ip=client_ip(request), path=request.url.path, every_seconds=30)
        db.commit()
        return refused

    if not row:
        raise fail("unknown, used or expired challenge")
    if not passkey or passkey.user_id != user.id or passkey.revoked_at:
        raise fail("a passkey that is not this account's, or was removed", "medium")
    try:
        verified = webauthn.verify_authentication_response(
            credential=credential, expected_challenge=base64url_to_bytes(row.value), expected_rp_id=rp_id(),
            expected_origin=origins(), credential_public_key=base64url_to_bytes(passkey.public_key),
            credential_current_sign_count=passkey.sign_count, require_user_verification=True)
    except Exception as exc:
        raise fail(f"check failed: {str(exc)[:120]}", "medium")
    if passkey.sign_count and verified.new_sign_count and verified.new_sign_count <= passkey.sign_count:
        raise fail("counter went backwards: possibly copied", "high")
    passkey.sign_count = verified.new_sign_count
    passkey.last_used_at = _now()
    return passkey


class RenameIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


@router.post("/auth/passkeys/{passkey_id}/rename")
def rename_mine(passkey_id: str, body: RenameIn, user: User = Depends(current_user),
                db: Session = Depends(get_db)) -> dict:
    row = db.get(PasskeyCredential, passkey_id)
    if not row or row.user_id != user.id or row.revoked_at:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That quick sign-in is not on your account.")
    row.name = body.name.strip()[:60]
    record(db, user.name, "security", "Passkey renamed", row.name, user.id)
    db.commit()
    return _out(row)
