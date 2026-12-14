"""User accounts, roles and permissions, and the audit log."""
from fastapi.responses import JSONResponse
from fastapi import Request, APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.permissions import ALL_PERMISSIONS, PERMISSION_CATALOGUE, current_user, requires, check_fresh
from app.core.security import generate_temp_password, hash_password
from app.models.access import AuditLog, LoginAttempt, Permission, Role, RolePermission, User
from app.schemas.access import (
    PasswordResetOut, PermissionOut, RoleCreateIn, RoleOut, RoleUpdateIn, UserCreateIn,
    UserCreateOut, UserOut, UserPatchIn,
)
from app.services.accounts import PRIVILEGED, end_sessions, notify_owners, two_step_roles
from app.services import authpolicy, dual, staffcreds
from app.services import email as mail
import secrets
from app.services.audit import record

router = APIRouter(prefix="/admin", tags=["admin"])


def _role_out(role: Role) -> RoleOut:
    return RoleOut(
        id=role.id,
        label=role.label,
        description=role.description,
        is_system=role.is_system,
        permissions=role.permission_codes,
        privileged=authpolicy.privileged(role),
    )


def _user_out(u: User) -> UserOut:
    return UserOut(
        id=u.id, name=u.name, email=u.email, username=u.username, employee_no=u.employee_no, role_id=u.role_id,
        role_label=u.role.label, is_active=u.is_active,
        extra_role_ids=[r.id for r in u.extra_roles], extra_role_labels=[r.label for r in u.extra_roles],
        must_change_password=u.must_change_password,
    )


@router.get("/permissions", response_model=list[PermissionOut])
def permissions(db: Session = Depends(get_db), _: User = Depends(requires("roles.manage", "staff.manage"))):
    rows = db.scalars(select(Permission).order_by(Permission.sort)).all()
    return [PermissionOut(code=p.code, label=p.label, area=p.area) for p in rows]


@router.get("/roles", response_model=list[RoleOut])
def roles(db: Session = Depends(get_db), _: User = Depends(requires("roles.manage", "staff.manage"))):
    return [_role_out(r) for r in db.scalars(select(Role).order_by(Role.label)).all()]


@router.post("/roles", response_model=RoleOut, status_code=status.HTTP_201_CREATED)
def create_role(body: RoleCreateIn, db: Session = Depends(get_db), user: User = Depends(requires("roles.manage"))):
    role_id = "".join(ch if ch.isalnum() else "-" for ch in body.label.strip().lower()).strip("-")[:40]
    if not role_id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Give the role a name.")
    if db.get(Role, role_id):
        raise HTTPException(status.HTTP_409_CONFLICT, "A role with that name already exists.")
    bad = [p for p in body.permissions if p not in ALL_PERMISSIONS]
    if bad:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Unknown permission: {bad[0]}")

    if set(body.permissions) & CRITICAL_PERMISSIONS:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "A new role cannot start with permissions that control the business (roles, staff, "
                            "settings, security, approvals). Create it without them, then add them: both owners approve that.")
    role = Role(id=role_id, label=body.label.strip(), description=body.description, is_system=False)
    db.add(role)
    db.flush()
    for code in dict.fromkeys(body.permissions):
        db.add(RolePermission(role_id=role.id, permission_code=code))
    record(db, user.name, "security", "Role created", role.label, role.id, after=body.permissions)
    db.commit()
    db.refresh(role)
    return _role_out(role)


# Permissions that decide who controls the business: changing who holds them,
# or changing the owner or IT roles at all, needs both owners.
CRITICAL_PERMISSIONS = {
    "roles.manage", "staff.manage", "settings.edit", "security.manage", "audit.view", "periods.close",
    "journal.approve", "payroll.approve", "expenses.approve", "bank.approve", "it.control", "it.repair",
}


def _role_change_is_critical(role_id: str, before: list[str], after: list[str]) -> bool:
    if role_id in ("owner", "it"):
        return True
    changed = set(before) ^ set(after)
    return bool(changed & CRITICAL_PERMISSIONS)


@router.put("/roles/{role_id}", response_model=RoleOut)
def update_role(role_id: str, body: RoleUpdateIn, request: Request, db: Session = Depends(get_db),
                user: User = Depends(requires("roles.manage"))):
    role = db.get(Role, role_id)
    if not role:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Role not found.")
    check_fresh(db, request, "roles")      # confirm it's you (1.49.0)
    codes = list(dict.fromkeys(body.permissions))
    bad = [p for p in codes if p not in ALL_PERMISSIONS]
    if bad:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Unknown permission: {bad[0]}")

    # Nobody may lock themselves, or the last administrator, out of role management.
    if role_id == "owner" and "roles.manage" not in codes:
        raise HTTPException(status.HTTP_409_CONFLICT, "Owner and administrator must keep role management.")
    if user.role_id == role_id and "roles.manage" not in codes:
        raise HTTPException(status.HTTP_409_CONFLICT, "You cannot remove role management from your own role.")

    # Checked before asking the other owner, so nobody approves a change
    # that cannot be applied (1.47.0).
    _refuse_high_trust_without_email(db, role, codes)
    if _role_change_is_critical(role_id, role.permission_codes, codes):
        added = sorted(set(codes) - set(role.permission_codes))
        removed = sorted(set(role.permission_codes) - set(codes))
        what = ", ".join(([f"add {', '.join(added)}"] if added else []) + ([f"remove {', '.join(removed)}"] if removed else []))
        req = dual.ask(db, user, "change_role", role_id, f"{role.label}: {what or 'rename'}",
                       {"role_id": role_id, "permissions": codes, "label": body.label or ""})
        db.commit()
        return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=dual.pending(req))
    _apply_role(db, role, codes, body.label or "", user.name, user.id)
    db.commit()
    db.refresh(role)
    return _role_out(role)


# Permissions that hand over the business itself: people and roles, security,
# settings, approving money and pay, closing periods, repairing the system.
# A role with these may only hold people who sign in with a confirmed email
# (1.47.0). Everything else, from the till to stock counts, needs no email.
HIGH_TRUST_PERMISSIONS = frozenset(CRITICAL_PERMISSIONS | {"payroll.pay", "payroll.manage", "accounts.manage",
                                                          "offline.manage", "books.edit", "journal.post"})


def _role_holders(db: Session, role_id: str) -> list[User]:
    """Everyone who has this role, as their main role or as an extra role."""
    people = db.scalars(select(User).where(User.is_active.is_(True), User.archived_at.is_(None))).all()
    return [u for u in people if u.role_id == role_id or role_id in (u.extra_role_ids or "").split(",")]


def _refuse_high_trust_without_email(db: Session, role: Role, codes: list[str]) -> None:
    before = role.permission_codes
    adding = sorted((set(codes) - set(before or [])) & HIGH_TRUST_PERMISSIONS)
    from app.services.accounts import two_step_roles
    # Roles that must sign in with email and a code are already covered: their
    # people cannot use anything until their email is confirmed.
    if adding and role.id != "owner" and role.id not in two_step_roles(db):
        without = [u.name for u in _role_holders(db, role.id) if not (u.email and u.email_verified_at)]
        if without:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"{', '.join(adding)} give access to protected administrative or financial functions, so everyone "
                f"holding {role.label} must sign in with a confirmed email. These people have no confirmed email: "
                f"{', '.join(without[:8])}{' and others' if len(without) > 8 else ''}. Give the permission to a "
                "role whose people sign in with email (such as Manager), or add and confirm their own email first. "
                "Other permissions can be given to this role without email.")


def _apply_role(db: Session, role: Role, codes: list[str], label: str, who: str, who_id: str | None) -> None:
    before = role.permission_codes
    # Authentication and permissions are separate (1.47.0). Ordinary
    # permissions (till, orders, kitchen, clocking, food safety, stock) never
    # need an email. Only the high-trust ones below do, and only for the
    # people in the role who have no confirmed email: they are named, so the
    # owner knows exactly what to do.
    _refuse_high_trust_without_email(db, role, codes)
    if (role.id == "owner" or set(codes) & authpolicy.PRIVILEGED_PERMISSIONS) and \
            not (role.id == "owner" or set(before or []) & authpolicy.PRIVILEGED_PERMISSIONS):
        # A staff PIN is never kept on a role with sensitive permissions.
        for member in _role_holders(db, role.id):
            if member.pin_hash:
                staffcreds.clear_pin(member)
    role.permissions.clear()
    db.flush()
    for code in codes:
        db.add(RolePermission(role_id=role.id, permission_code=code))
    if label:
        role.label = label.strip()
    record(db, who, "security", "Role permissions changed", role.label, role.id, before=before, after=codes)
    added = sorted(set(codes) - set(before or []))
    removed = sorted(set(before or []) - set(codes))
    if added or removed:
        notify_owners(db, "access_changed", f"{role.label} permissions changed",
                      (f"Added: {', '.join(added)}. " if added else "") + (f"Removed: {', '.join(removed)}. " if removed else "")
                      + f"By {who}.", "/roles", exclude=who_id)


@dual.register("change_role", "Change a role's permissions")
def _change_role(db: Session, payload: dict, approver: User, requester: User) -> str:
    role = db.get(Role, payload["role_id"])
    if not role:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That role no longer exists.")
    codes = [c for c in payload["permissions"] if c in ALL_PERMISSIONS]
    if role.id == "owner" and "roles.manage" not in codes:
        raise HTTPException(status.HTTP_409_CONFLICT, "Owner must keep role management.")
    _apply_role(db, role, codes, payload.get("label", ""), f"{requester.name}, approved by {approver.name}", None)
    return f"{role.label} now has {len(codes)} permissions."


@router.get("/users", response_model=list[UserOut])
def users(archived: bool = False, db: Session = Depends(get_db), _: User = Depends(requires("staff.manage"))):
    """Everyone who can sign in, or has been switched off. People who have
    left (removed / archived) only appear when asked for (1.47.1)."""
    stmt = select(User).order_by(User.name)
    if not archived:
        stmt = stmt.where(User.archived_at.is_(None))
    return [_user_out(u) for u in db.scalars(stmt).all()]


def _names(db: Session, username: str | None, employee_no: str | None, except_id: str = "") -> tuple[str | None, str | None]:
    """Checks and tidies a username and staff number, and that nobody else has them."""
    try:
        username = authpolicy.clean_username(username)
        employee_no = authpolicy.clean_employee_no(employee_no)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc))
    if username and db.scalar(select(User.id).where(func.lower(User.username) == username, User.id != except_id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "That username is already taken.")
    from app.models.people import Employee
    # One name, one person (1.47.0): a username or sign-in number may not be
    # another person's username, sign-in number or staff-record number.
    for value in [v for v in (username, employee_no) if v]:
        clash = db.scalar(select(User.id).where(User.id != except_id, (func.lower(User.username) == value.lower())
                                                | (func.lower(User.employee_no) == value.lower())))
        clash = clash or db.scalar(select(Employee.user_id).where(func.lower(Employee.number) == value.lower(),
                                                                  Employee.user_id.is_not(None),
                                                                  Employee.user_id != except_id))
        if clash:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"{value} is already someone else's username or staff number. Choose another.")
    if employee_no and db.scalar(select(User.id).where(func.lower(User.employee_no) == employee_no.lower(),
                                                       User.id != except_id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "That staff number already has an account.")
    return username, employee_no


def _may_manage(db: Session, manager: User, role: Role | None) -> None:
    """Owners (staff.manage) manage every account; a manager (hr.manage) only
    everyday roles, never a privileged one (1.40.0)."""
    if "staff.manage" in manager.permission_codes:
        return
    if role is None or authpolicy.privileged(role):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Managers look after cashier and kitchen accounts. An owner handles this one.")



# Roles whose new accounts get an emailed invitation instead of a password
# or code shown on screen: the owner and the management roles that always
# sign in with email and a code (services.accounts.PRIVILEGED, 1.47.2).
INVITED_ROLES = PRIVILEGED

@router.post("/users", response_model=UserCreateOut, status_code=status.HTTP_201_CREATED)
def create_user(body: UserCreateIn, db: Session = Depends(get_db),
                user: User = Depends(requires("staff.manage", "hr.manage"))):
    role = db.get(Role, body.role_id)
    if not role:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose a role.")
    _may_manage(db, user, role)
    email = (str(body.email).strip().lower() if body.email else None) or None
    if email:
        # A removed account gives its email up; a current one never does (1.47.3).
        staffcreds.free_email(db, email, user)
    if not email and role.id in two_step_roles(db):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"{role.label} accounts need an email address, for sign-in codes and recovery.")
    username, employee_no = _names(db, body.username, body.employee_no)
    if not email and not username and not employee_no:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "Give a username or a staff number, so the person has something to sign in with.")
    access_code = until = None
    temporary = None
    # Owners (1.41.0) and every role that signs in with email and a code,
    # Manager, Accountant, Business Analyst and IT (1.47.2), are invited by
    # email: a single-use link to the person's own address, so nobody, the
    # person creating the account included, ever sees or chooses their
    # password. Only an owner may invite another owner.
    invite = role.id in INVITED_ROLES
    if invite:
        if role.id == "owner" and user.role_id != "owner":
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an owner can invite another owner.")
        if not mail.configured():
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                                f"{role.label} accounts are invited by email, and email is not set up on this "
                                "server yet.")
        if body.password:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                f"A {role.label.lower()} chooses their own password from the invitation. "
                                "Leave the password empty.")
        secret_hash = hash_password(secrets.token_urlsafe(32))
    elif email:
        temporary = body.password or generate_temp_password()
        secret_hash = hash_password(temporary)
    else:
        # No password exists until the person chooses one with their access
        # code: nobody, the manager included, ever knows it.
        secret_hash = hash_password(secrets.token_urlsafe(32))
    created = User(
        name=body.name.strip(), email=email, username=username, employee_no=employee_no, role_id=body.role_id,
        password_hash=secret_hash, must_change_password=True, created_by=user.name,
    )
    db.add(created)
    db.flush()
    # The staff record, with its staff number, in the same transaction: the
    # person is registered once and can clock in straight away (1.44.0).
    from app.services import staffrecord
    try:
        staff_row, _ = staffrecord.ensure_employee(db, created, user.name)
    except Exception:
        db.rollback()
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR,
                            "The staff record could not be made, so no account was saved. Try again.")
    if invite:
        code, until = staffcreds.new_access_code(db, created, user.name, emailed=True)
        try:
            mail.send_invite(db, created, code, user.name, staffcreds.ACCESS_CODE_HOURS)
        except mail.EmailNotSent:
            db.rollback()
            raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                                "The invitation email could not be sent, so no account was made. Try again.")
        until = None
    elif not email:
        access_code, until = staffcreds.new_access_code(db, created, user.name)
    # Failed attempts are tracked by email, so an address someone mistyped into
    # the login form before this account existed would otherwise start it locked out.
    if email:
        db.query(LoginAttempt).filter(LoginAttempt.email == email).delete()
    record(db, user.name, "security", "User account created",
           (f"staff no. {staff_row.number}, " if staff_row else "") + f"{created.name} as {body.role_id}" + (", invitation emailed" if invite else
                                                   "" if email else ", no email: access code issued"),
           staffcreds.shown_identity(created))
    notify_owners(db, "account_created", f"New account: {created.name}",
                  f"{created.name}, {role.label}, made by {user.name}.", "/team", exclude=user.id)
    db.commit()
    db.refresh(created)
    # The password or code itself is never stored in the audit log, only handed back here.
    return UserCreateOut(**_user_out(created).model_dump(), temporary_password=temporary,
                         access_code=access_code, access_code_until=until.isoformat() if until else None)


@router.post("/users/{user_id}/invite")
def resend_invite(user_id: str, db: Session = Depends(get_db),
                  user: User = Depends(requires("staff.manage"))) -> dict:
    """Sends a fresh invitation to someone who has not used theirs yet. The
    earlier link stops working. For owner and management accounts that have
    never signed in; only an owner re-invites an owner (1.41.0, 1.47.2)."""
    target = db.get(User, user_id)
    if not target or target.role_id not in INVITED_ROLES or not target.is_active or not target.email \
            or target.archived_at:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No invitation to send for that account.")
    if target.role_id == "owner" and user.role_id != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an owner can invite another owner.")
    if target.last_login_at is not None or not target.must_change_password:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "This person has already set up their account. They can use Forgot password.")
    if not mail.configured():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "Invitations are sent by email, and email is not set up on this server yet.")
    code, _until = staffcreds.new_access_code(db, target, user.name, emailed=True)
    try:
        mail.send_invite(db, target, code, user.name, staffcreds.ACCESS_CODE_HOURS)
    except mail.EmailNotSent:
        db.rollback()
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "The invitation email could not be sent. Try again.")
    record(db, user.name, "security", f"{target.role.label} invitation sent again", target.name, target.id)
    db.commit()
    return {"sent_to": mail.mask(target.email), "hours": staffcreds.ACCESS_CODE_HOURS}


@router.patch("/users/{user_id}", response_model=UserOut)
def patch_user(user_id: str, body: UserPatchIn, request: Request, db: Session = Depends(get_db),
               user: User = Depends(requires("staff.manage", "hr.manage"))):
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found.")
    _may_manage(db, user, target.role)
    extras_now = {i for i in (target.extra_role_ids or "").split(",") if i}
    extras_changed = "extra_role_ids" in body.model_fields_set and set(body.extra_role_ids) != extras_now
    if (body.role_id and body.role_id != target.role_id) or extras_changed:
        check_fresh(db, request, "roles")      # a role change: confirm it's you (1.49.0)
    if body.role_id:
        _may_manage(db, user, db.get(Role, body.role_id))
    if target.id == user.id:
        if body.is_active is False:
            raise HTTPException(status.HTTP_409_CONFLICT, "You cannot disable your own account.")
        # Several two-person checks (journal approval, cash moves, payroll
        # runs) compare the name on a record with the person deciding. Renaming
        # yourself would let you approve what you entered under the old name,
        # so someone else changes your name.
        if body.name and body.name.strip() != target.name:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                "Someone else who manages staff changes your name, not you.")
        if body.role_id and body.role_id != target.role_id:
            new_role = db.get(Role, body.role_id)
            if not new_role or "staff.manage" not in new_role.permission_codes:
                raise HTTPException(status.HTTP_409_CONFLICT, "You cannot remove your own administrator access.")
    # Owners are equal, so neither can switch the other off or demote them
    # alone; and the business can never be left with no owner. (Both-owner
    # confirmation for this comes with the approval centre.)
    taking_away = (body.is_active is False) or (body.role_id is not None and body.role_id != "owner")
    if target.role_id == "owner" and taking_away:
        if target.id != user.id:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "One owner cannot switch off or demote the other. If an owner account is "
                "compromised, reset its password (that ends its sessions), or use "
                "scripts\\reset-owner.ps1 on the server computer.",
            )
        others = db.scalar(select(func.count(User.id)).where(
            User.role_id == "owner", User.is_active.is_(True), User.id != target.id)) or 0
        if not others:
            raise HTTPException(status.HTTP_409_CONFLICT, "The business must always have at least one active owner.")
    before = {"name": target.name, "email": target.email, "role": target.role_id, "active": target.is_active,
              "username": target.username, "employee_no": target.employee_no}
    if body.username is not None or body.employee_no is not None:
        username, employee_no = _names(
            db, body.username if body.username is not None else target.username,
            body.employee_no if body.employee_no is not None else target.employee_no, except_id=target.id)
        target.username, target.employee_no = username, employee_no
    if body.role_id:
        new_role = db.get(Role, body.role_id)
        if new_role and not target.email and not body.email and new_role.id in two_step_roles(db):
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"{new_role.label} accounts need an email address. Add one first.")
        if new_role and authpolicy.privileged(new_role) and target.pin_hash:
            # A PIN is never kept on a privileged account.
            staffcreds.clear_pin(target)
    if not target.email and not body.email and not target.username and not target.employee_no:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "An account without email needs a username or a staff number.")
    if body.name:
        target.name = body.name.strip()
        from app.services import staffrecord
        staffrecord.follow_account(db, target)
    if body.email:
        new_email = body.email.strip().lower()
        if new_email != target.email:
            staffcreds.free_email(db, new_email, user, keep_for=target.id)
            if target.id == user.id:
                raise HTTPException(status.HTTP_409_CONFLICT,
                                    "Change your own email from your profile, where both addresses are confirmed.")
            if target.role_id == "owner":
                # Sign-in codes and reset links go to this address; one owner
                # must never be able to redirect the other's.
                raise HTTPException(status.HTTP_409_CONFLICT,
                                    "An owner's email can only be changed by that owner, from their profile.")
            from app.services import email as mail
            mail.send_alert(db, target, "Your Green Buffet email address was changed",
                            f"{user.name} changed it to {mail.mask(new_email)}.")
            target.email = new_email
            from app.api.v1.auth import revoke_trusted
            revoke_trusted(db, target.id, "email address changed")      # 1.49.0
            # The new address has not been proved, so it gets no codes or
            # links until its owner confirms it.
            target.email_verified_at = None
            if target.two_step_method == "email":
                target.two_step_method = ""
            mail.cancel_all(db, target)
            db.query(LoginAttempt).filter(LoginAttempt.email == new_email).delete()
    if body.role_id:
        if not db.get(Role, body.role_id):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown role.")
        target.role_id = body.role_id
        if target.extra_role_ids:
            keep = [r for r in target.extra_role_ids.split(",") if r and r != target.role_id]
            target.extra_role_ids = "" if target.role_id == "owner" or authpolicy.privileged(db.get(Role, body.role_id)) \
                else ",".join(keep)
    role_changed = bool(body.role_id and before["role"] != body.role_id)
    if body.is_active is not None:
        if body.is_active is False and target.is_active:
            target.token_version = (target.token_version or 0) + 1
            end_sessions(db, target, "suspended", user.name)
        target.is_active = body.is_active
    if role_changed:
        from app.services import staffrecord
        staffrecord.follow_role(db, target, before["role"])
        # New permissions take effect on the next sign-in; end the old sessions
        # so nobody keeps powers they no longer have.
        target.token_version = (target.token_version or 0) + 1
        end_sessions(db, target, "revoked", user.name)
        notify_owners(db, "access_changed", f"{target.name}'s role changed",
                      f"{before['role']} to {target.role_id}, by {user.name}.", f"/team/{target.id}", exclude=user.id)
    if body.is_active is not None and body.is_active != before["active"]:
        notify_owners(db, "account_suspended",
                      f"{target.name}'s account {'restored' if body.is_active else 'switched off'}",
                      f"By {user.name}.", f"/team/{target.id}",
                      level="info" if body.is_active else "warn", exclude=user.id)
    record(db, user.name, "security", "User account changed", target.name, staffcreds.shown_identity(target),
           before=before,
           after={"name": target.name, "email": target.email, "role": target.role_id, "active": target.is_active,
                  "username": target.username, "employee_no": target.employee_no})
    db.commit()
    db.refresh(target)
    return _user_out(target)


class ExtraRolesIn(BaseModel):
    role_ids: list[str] = Field(default_factory=list, max_length=5)


@router.put("/users/{user_id}/extra-roles", response_model=UserOut)
def set_extra_roles(user_id: str, body: ExtraRolesIn, db: Session = Depends(get_db),
                    user: User = Depends(requires("staff.manage", "hr.manage"))):
    """Let one person work in more than one area, e.g. Cashier and also Kitchen.

    Only everyday roles can be added this way. An owner, IT or accounts role is
    never an "extra": those are given as the main role, where the existing
    protections (email, two-step, dual-owner rules) apply in full.
    """
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found.")
    if target.id == user.id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Someone else who manages staff changes your roles, not you.")
    if target.role_id == "owner":
        raise HTTPException(status.HTTP_409_CONFLICT, "Owners can already do everything; they need no extra roles.")
    _may_manage(db, user, target.role)
    wanted: list[str] = []
    for rid in body.role_ids:
        rid = rid.strip()
        if not rid or rid == target.role_id or rid in wanted:
            continue
        role = db.get(Role, rid)
        if not role:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown role.")
        if role.id == "owner" or authpolicy.privileged(role):
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"{role.label} cannot be added as an extra role. Make it their main role instead.")
        wanted.append(rid)
    before = [r.id for r in target.extra_roles]
    if sorted(before) == sorted(wanted):
        return _user_out(target)
    target.extra_role_ids = ",".join(wanted)
    # New permissions take effect at once: end the old sessions.
    target.token_version = (target.token_version or 0) + 1
    end_sessions(db, target, "revoked", user.name)
    labels = ", ".join(db.get(Role, r).label for r in wanted) or "none"
    notify_owners(db, "access_changed", f"{target.name} now also works as: {labels}",
                  f"By {user.name}.", f"/team/{target.id}", exclude=user.id)
    record(db, user.name, "security", "Extra roles changed", target.name, staffcreds.shown_identity(target),
           before={"extra_roles": before}, after={"extra_roles": wanted})
    db.commit()
    db.refresh(target)
    return _user_out(target)


@router.get("/audit")
def audit(
    area: str | None = None,
    limit: int = Query(default=100, le=500),
    db: Session = Depends(get_db),
    _: User = Depends(requires("audit.view")),
):
    stmt = select(AuditLog).order_by(AuditLog.at.desc()).limit(limit)
    if area:
        stmt = stmt.where(AuditLog.area == area)
    return [
        {
            "id": a.id, "at": a.at.isoformat(), "actor": a.actor, "area": a.area,
            "action": a.action, "detail": a.detail, "reference": a.reference,
            "before": a.before, "after": a.after,
        }
        for a in db.scalars(stmt).all()
    ]


def _reset_by_email(db: Session, user: User, target: User) -> PasswordResetOut:
    """Owner and management accounts (IT, Manager, Accountant, Business
    Analyst) sign in with their own email, so a reset never shows a password
    to the person pressing the button (1.47.4). Someone who has never set up
    gets a fresh invitation; anyone else gets a one-time reset link at their
    own address. Their old password stops working and their devices are
    signed out straight away, so a lost or shared password is shut off even
    before they open the email."""
    label = target.role.label
    if not target.email:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{label} accounts sign in with their own email, and {target.name} has none yet. Add "
                            "their email address first, then reset.")
    if not mail.configured():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            f"{label} passwords are reset by email, and email is not set up on this server yet.")
    never_set_up = target.last_login_at is None and target.must_change_password
    target.password_hash = hash_password(secrets.token_urlsafe(32))   # nobody knows it; the link sets the next one
    target.must_change_password = True
    target.token_version = (target.token_version or 0) + 1
    end_sessions(db, target, "password", user.name)
    db.query(LoginAttempt).filter(LoginAttempt.email == staffcreds.sign_in_key(target)).delete()
    try:
        if never_set_up:
            code, _until = staffcreds.new_access_code(db, target, user.name, emailed=True)
            mail.send_invite(db, target, code, user.name, staffcreds.ACCESS_CODE_HOURS)
            sent = "invitation"
        else:
            _, token = mail.issue(db, target, "reset", target.email, link=True)
            mail.send_reset(db, target, token)
            sent = "reset link"
    except mail.EmailNotSent:
        db.rollback()
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "The email could not be sent. Nothing was changed. Try again.")
    record(db, user.name, "security", f"Password reset: {sent} emailed", target.name,
           staffcreds.shown_identity(target))
    db.commit()
    db.refresh(target)
    return PasswordResetOut(user=_user_out(target), sent_to=mail.mask(target.email), sent=sent)


@router.post("/users/{user_id}/reset-password", response_model=PasswordResetOut)
def reset_password(user_id: str, db: Session = Depends(get_db), user: User = Depends(requires("staff.manage"))):
    """Issues a temporary password and lifts any sign-in lockout on the account."""
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found.")
    # Another owner may request recovery, but never choose their password,
    # obtain the reset token, or terminate their sessions before redemption.
    if target.role_id == "owner" and target.id != user.id:
        if user.role_id != "owner":
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an owner can request another owner's recovery email.")
        if not target.is_active or not target.email or "@" not in target.email:
            raise HTTPException(status.HTTP_409_CONFLICT, "The owner must have an active account with a registered email address.")
        if not mail.configured():
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Email delivery is not configured.")
        try:
            _, token = mail.issue(db, target, "reset", target.email, link=True)
            mail.send_reset(db, target, token)
        except mail.TooSoon:
            db.rollback()
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "A reset email was requested recently. Please use the latest email or try again later.")
        except mail.EmailNotSent:
            db.rollback()
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "The reset email could not be sent. No password was changed.")
        record(db, user.name, "security", "Owner recovery email requested", target.name, target.id)
        db.commit()
        return PasswordResetOut(user=_user_out(target), sent_to=mail.mask(target.email), sent="reset link")
    if target.role_id in INVITED_ROLES and target.id != user.id:
        return _reset_by_email(db, user, target)
    temporary = generate_temp_password()
    target.password_hash = hash_password(temporary)
    target.must_change_password = True
    target.token_version = (target.token_version or 0) + 1   # ends their open sessions
    end_sessions(db, target, "password", user.name)
    # Failed attempts would otherwise keep the account locked out after the reset.
    db.query(LoginAttempt).filter(LoginAttempt.email == staffcreds.sign_in_key(target)).delete()
    record(db, user.name, "security", "Password reset", target.name, staffcreds.shown_identity(target))
    db.commit()
    db.refresh(target)
    return PasswordResetOut(user=_user_out(target), temporary_password=temporary)
