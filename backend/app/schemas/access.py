"""Request and response shapes for the access endpoints."""
from pydantic import BaseModel, EmailStr, Field


class LoginIn(BaseModel):
    # Deliberately a plain string, not EmailStr: signing in only looks the
    # address up. Rejecting an unusual-but-real address here would lock a
    # genuine user out with a confusing validation error.
    email: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=1)
    # The kind of account the person says they are signing in as. When given,
    # it has to match the account's role, so nobody ends up on the wrong
    # screens by accident (a manager signing in on the counter's cashier
    # login, say). Optional, so scripts and older screens still work.
    role_id: str | None = Field(default=None, max_length=40)
    # A device trusted earlier: its secret lets the emailed code be skipped,
    # never the password.
    device_trust: str | None = Field(default=None, max_length=200)
    # This browser is a registered shared till (1.49.0): a personal device is
    # never remembered here, and management still gets the emailed code.
    shared_device: bool = False


class UserOut(BaseModel):
    id: str
    name: str
    email: str | None = None
    username: str | None = None
    employee_no: str | None = None
    role_id: str
    role_label: str
    # Further everyday roles the person also works in, e.g. ["kitchen"].
    extra_role_ids: list[str] = []
    extra_role_labels: list[str] = []
    is_active: bool
    must_change_password: bool
    photo_id: str | None = None
    totp_enabled: bool = False
    # An owner without two-step sign-in: the screens send them to set it up.
    two_step_required: bool = False
    email_verified: bool = False
    two_step_method: str = ""
    demo: bool = False          # a made-up account signed in by the demo link
    # 1.40.0: what this account may use, whether it has a PIN and passkeys,
    # and how this session was opened.
    pin_set: bool = False
    pin_allowed: bool = False
    passkey_allowed: bool = False
    passkeys: int = 0
    signed_in_with: str = ""


class LoginOut(BaseModel):
    token: str
    expires_at: str
    user: UserOut
    permissions: list[str]
    # The password was right and the account uses two-step sign-in: the
    # ticket goes back with the six-digit code to /auth/login/code.
    needs_code: bool = False
    # "app" or "email"; for email, the masked address the code went to.
    code_by: str = ""
    sent_to: str = ""
    ticket: str = ""
    session_id: str = ""
    # When the person asked to trust this device: its secret, kept by the
    # browser for this account, and until when it is trusted.
    trust_token: str = ""
    trust_until: str = ""
    # Whether the code was skipped because this device is trusted.
    trusted_device: bool = False
    # The sign-in is in an HttpOnly cookie, not in `token`.
    cookie_session: bool = False
    # Seconds the emailed code stays good, for the countdown on screen.
    code_seconds: int = 0
    # Whether this person may tick "Trust this device".
    may_trust: bool = False
    # How long a remembered device lasts, for the checkbox wording (1.49.0).
    trust_days: int = 0
    shared_device: bool = False



class CodeIn(BaseModel):
    ticket: str = Field(min_length=10, max_length=1000)
    code: str = Field(min_length=6, max_length=12)
    trust: bool = False
    # A registered shared till: never remembered for a person (1.49.0).
    shared_device: bool = False
    # A name for the remembered device ("My laptop"), optional.
    device_name: str = Field(default="", max_length=60)


class PasswordIn(BaseModel):
    password: str = Field(min_length=1, max_length=200)


class LogoutIn(BaseModel):
    # True when the person is handing the screen to someone else.
    switch: bool = False


class TwoStepConfirmIn(BaseModel):
    code: str = Field(min_length=6, max_length=12)


class TwoStepOffIn(BaseModel):
    password: str = Field(min_length=1, max_length=200)
    code: str = Field(min_length=6, max_length=12)


class PermissionOut(BaseModel):
    code: str
    label: str
    area: str


class RoleOut(BaseModel):
    id: str
    label: str
    description: str
    is_system: bool
    permissions: list[str]
    # Owner, IT, accounts and the like: never offered as an "also works as" role.
    privileged: bool = False


class RoleUpdateIn(BaseModel):
    label: str | None = Field(default=None, max_length=60)
    permissions: list[str]


class RoleCreateIn(BaseModel):
    label: str = Field(min_length=3, max_length=60)
    description: str = Field(default="", max_length=200)
    permissions: list[str] = []


class UserCreateIn(BaseModel):
    name: str = Field(min_length=3, max_length=80)
    # Optional for roles that may work without email (services/authpolicy.py);
    # such an account needs a username or a staff number instead.
    email: EmailStr | None = None
    username: str | None = Field(default=None, max_length=40)
    employee_no: str | None = Field(default=None, max_length=20)
    role_id: str
    # Left out, the server invents a temporary one and returns it once.
    password: str | None = Field(default=None, min_length=8, max_length=100)


class UserCreateOut(UserOut):
    # Shown to the administrator once, to pass on to the new member of staff.
    temporary_password: str | None = None
    # For an account without email: a one-time access code (24 hours) the
    # person uses to choose their own password and PIN. Shown once.
    access_code: str | None = None
    access_code_until: str | None = None


class UserPatchIn(BaseModel):
    name: str | None = Field(default=None, min_length=3, max_length=80)
    email: EmailStr | None = None
    username: str | None = Field(default=None, max_length=40)
    employee_no: str | None = Field(default=None, max_length=20)
    role_id: str | None = None
    is_active: bool | None = None


class PasswordResetOut(BaseModel):
    user: UserOut
    # Cashier and kitchen: a temporary password shown once. Owner and
    # management accounts get nothing on screen; a link goes to their own
    # email instead (1.47.4), and ``sent_to`` is the masked address.
    temporary_password: str | None = None
    sent_to: str | None = None
    sent: str | None = None          # "reset link" or "invitation"


class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=100)
