"""Application settings, loaded from the .env file in backend/.

The file is found by its full path, not "whatever folder we were started
from", so the Windows scheduled task, a terminal and the tests all read the
same file. A DATABASE_URL set as a Windows environment variable still takes
priority over the file; run_server.py logs a warning when that happens.
"""
from functools import lru_cache
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# Where the system may be running. Anything else is refused at start-up,
# so a typo such as "prodution" cannot quietly fall back to relaxed rules.
ENVIRONMENTS = ("development", "test", "demo", "staging", "production")
# Only these may use the shared test password and skip owner two-step sign-in.
TEST_SIGN_IN_ALLOWED = ("development", "test", "demo")
# Only these may run with the built-in development secret and database.
RELAXED = ("development", "test")
# Reached from the internet by real people: the strictest rules apply.
SECURE = ("staging", "production")
WEAK_SECRETS = {"change-me-in-env", "changeme", "change-me", "secret", "jwt-secret", "password",
                "greenbuffet", "greenbuffet2026", "test", "dev", "development"}
LENCO_MODES = ("off", "sandbox", "live")
LENCO_LIVE_URL = "https://api.lenco.co/access/v2"
LENCO_APPROVAL_WORDS = "approved-by-both-owners"
DEFAULT_DATABASE_URL = "postgresql+psycopg://gb_dev:devpass@localhost:5432/greenbuffet_dev"


class UnsafeSettings(ValueError):
    """The settings are not safe for where the system is running. The server
    does not start; the message says what to fix, never a secret's value."""


def _secure_or_local(url: str) -> bool:
    """https anywhere, or plain http to this computer or the restaurant's own
    network (localhost, a computer name, 127.x, 10.x, 172.16-31.x, 192.168.x)."""
    import ipaddress
    from urllib.parse import urlparse
    parts = urlparse(url.strip())
    if parts.scheme == "https":
        return True
    if parts.scheme != "http" or not parts.hostname:
        return False
    # A computer name with no dots (GREENBUFFET-PC) or a .local name only
    # resolves inside the restaurant's own network.
    if parts.hostname == "localhost" or parts.hostname.endswith(".local") or "." not in parts.hostname:
        return True
    try:
        address = ipaddress.ip_address(parts.hostname)
    except ValueError:
        return False
    return address.is_loopback or address.is_private


def _is_test_database(url: str) -> bool:
    """True when the database name says it is a test database, such as the
    isolated test stack's greenbuffet_test. Real data must never go there,
    and test data must never be mistaken for the restaurant's books."""
    from urllib.parse import urlparse
    name = urlparse(url.replace("postgresql+psycopg://", "postgresql://")).path.lstrip("/").lower()
    return name == "test" or name.startswith("test_") or "_test" in name


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(ENV_FILE), env_file_encoding="utf-8", extra="ignore")

    DATABASE_URL: str = DEFAULT_DATABASE_URL
    JWT_SECRET: str = "change-me-in-env"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 480
    CORS_ORIGINS: str = "http://localhost:5173"
    ENVIRONMENT: str = "development"
    APP_TIMEZONE: str = "Africa/Lusaka"
    BUSINESS_NAME: str = "The Green Buffet"
    # Where links in emails point (password reset).
    APP_URL: str = "http://localhost:8000"
    # Email: "off", "smtp", or "file" (development and tests only: each
    # message is written to EMAIL_FILE_DIR instead of being sent).
    EMAIL_MODE: str = "off"
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    EMAIL_FROM: str = ""
    EMAIL_FROM_NAME: str = "The Green Buffet"
    EMAIL_FILE_DIR: str = ""
    # "brevo": send through Brevo's web API (https, port 443). For hosts that
    # block the email ports, such as Render's free plan. The key stays on the
    # server; the sender address must be verified in the Brevo account.
    BREVO_API_KEY: str = ""
    # Sandbox testing only: with EMAIL_TEST_MODE on, every email goes to
    # EMAIL_TEST_RECIPIENT instead of the account's own address, marked as a
    # sandbox test with the account, role and event it was for. Separate
    # accounts and passwords stay separate. Refused in production, and only
    # active when both are set.
    EMAIL_TEST_MODE: bool = False
    # Background job worker in the server process (1.48.0). On by default
    # everywhere except the automated tests, which run jobs themselves so
    # each test sees a predictable state; set to true to run it there too.
    GB_JOB_WORKER: bool = False
    EMAIL_TEST_RECIPIENT: str = ""
    # In sandbox testing, only mail for these made-up domains (and for the
    # demo accounts) goes to EMAIL_TEST_RECIPIENT. A real person's address is
    # never redirected to the developer's inbox.
    EMAIL_TEST_DOMAINS: str = "greenbuffet.zm,example.com,example.org,test"
    # The header a proxy in front of the server sets to the visitor's real
    # address (cf-connecting-ip on Render). Empty on the counter computer.
    CLIENT_IP_HEADER: str = ""
    # The test system (ENVIRONMENT=demo) as a working system: everything can
    # be changed and changes stay; no made-up trade is added, and the test
    # accounts keep whatever password they were last given.
    SYSTEM_LIVE: bool = False
    # Hosted test system only: switch the second sign-in step off for
    # everyone while emailed codes cannot be delivered (a free sending domain
    # lands in Spam or is refused). The password alone signs in. Each
    # person's two-step set-up is kept and comes back when this is removed.
    # The server refuses to start with it in production.
    TWO_STEP_PAUSED: bool = False
    # A private link that shows one-tap sign-in for the made-up demo
    # accounts only (pos.example.com/demo#<key>). Empty = no demo link. At
    # least 24 characters; refused in production. Demo accounts can look at
    # and use everything a role can, but cannot change accounts, security,
    # settings or IT controls, or send email to anyone (services/demo.py).
    DEMO_LINK_KEY: str = ""
    # Server-side key mixed into staff PIN hashes and access codes (1.40.0).
    # Optional: when empty one is derived from JWT_SECRET. Changing it (or
    # JWT_SECRET while it is empty) switches every staff PIN off.
    PIN_PEPPER: str = ""
    # Passkeys: the site name the browser ties them to, and the exact
    # addresses allowed to use them. Empty = taken from APP_URL. A passkey
    # made for one name never works on another, so staging and production
    # keep separate passkeys as long as they live on separate names.
    WEBAUTHN_RP_ID: str = ""
    WEBAUTHN_ORIGINS: str = ""
    # Shown on the sign-in page with the made-up demo accounts' email
    # addresses, and given to those accounts at start-up (app/demo_public.py).
    # Empty = nothing shown. At least 10 characters; refused in production.
    # Real people's accounts are never listed and never given it.
    DEMO_PUBLIC_PASSWORD: str = ""
    # The longest one database statement may run for a request from a
    # screen, in milliseconds (0 = no limit). A report asked for over years
    # of data stops here instead of holding a connection the till needs.
    # Updates and backups run in their own processes and are not limited.
    DB_STATEMENT_TIMEOUT_MS: int = 30000
    # Where staff photos, receipts and other uploaded files are kept. Empty
    # means backend/uploads next to the code, as on the restaurant computer.
    # On Render it must be the mounted disk, or every deploy wipes the files.
    UPLOADS_DIR: str = ""
    # Lenco mobile money collections (stage 28B foundation). Off until the
    # business has Lenco keys. "sandbox" needs LENCO_BASE_URL set to the
    # sandbox address Lenco gives with the sandbox keys; "live" is refused
    # unless this is production and the owners' approval is recorded in
    # LENCO_LIVE_APPROVED. The token never leaves the server.
    LENCO_MODE: str = "off"
    LENCO_API_TOKEN: str = ""
    LENCO_BASE_URL: str = ""
    LENCO_LIVE_APPROVED: str = ""

    @field_validator("DATABASE_URL")
    @classmethod
    def _driver(cls, value: str) -> str:
        # Hosts such as Render hand out "postgres://..." or "postgresql://...";
        # the system talks to PostgreSQL through psycopg 3.
        for plain in ("postgres://", "postgresql://"):
            if value.startswith(plain):
                return "postgresql+psycopg://" + value[len(plain):]
        return value

    @model_validator(mode="after")
    def _safe_for_environment(self) -> "Settings":
        """Fails closed. Outside development and the isolated test stack the
        server will not start with a missing, default or weak signing secret,
        the development database, or email written to files."""
        env = self.ENVIRONMENT.strip().lower()
        if env not in ENVIRONMENTS:
            raise UnsafeSettings(f"ENVIRONMENT must be one of {', '.join(ENVIRONMENTS)}.")
        self.ENVIRONMENT = env
        self._lenco_safe(env)
        if env in RELAXED:
            return self
        problems = []
        secret = self.JWT_SECRET.strip()
        if (not secret or secret.lower() in WEAK_SECRETS or len(secret) < 32 or len(set(secret)) < 12):
            problems.append("JWT_SECRET must be a long random value (at least 32 characters; "
                            "for example the output of: python -c \"import secrets;print(secrets.token_urlsafe(48))\")")
        if self.DATABASE_URL == DEFAULT_DATABASE_URL or ":devpass@" in self.DATABASE_URL:
            problems.append("DATABASE_URL must be this environment's own database, not the development default")
        elif env in SECURE and _is_test_database(self.DATABASE_URL):
            problems.append("DATABASE_URL points at a test database, which staging and production must never use")
        if self.EMAIL_MODE.strip().lower() == "file":
            problems.append("EMAIL_MODE=file is for development and tests only")
        if self.EMAIL_MODE.strip().lower() not in ("off", "smtp", "brevo", "file", ""):
            problems.append("EMAIL_MODE must be off, smtp or brevo")
        if env == "production" and self.DEMO_PUBLIC_PASSWORD.strip():
            problems.append("DEMO_PUBLIC_PASSWORD is for the hosted test system only")
        if self.DEMO_PUBLIC_PASSWORD.strip() and len(self.DEMO_PUBLIC_PASSWORD.strip()) < 10:
            problems.append("DEMO_PUBLIC_PASSWORD must be at least 10 characters")
        if env == "production" and self.DEMO_LINK_KEY.strip():
            problems.append("DEMO_LINK_KEY is for the hosted test system only")
        if self.DEMO_LINK_KEY.strip() and len(self.DEMO_LINK_KEY.strip()) < 24:
            problems.append("DEMO_LINK_KEY must be at least 24 characters (it is the only thing protecting the demo link)")
        if env == "production" and self.TWO_STEP_PAUSED:
            problems.append("TWO_STEP_PAUSED is for the hosted test system only; production always asks owners "
                            "and IT for a second step")
        if env == "production" and (self.EMAIL_TEST_MODE or self.EMAIL_TEST_RECIPIENT.strip()):
            problems.append("EMAIL_TEST_MODE and EMAIL_TEST_RECIPIENT are for sandbox testing; in production every "
                            "email goes to the person's own address")
        # The browser may only call this API from the restaurant's own front
        # end. A wildcard would let any website use a signed-in person's
        # session; a plain http address on the internet would send sign-in
        # tokens in the clear. Plain http is still fine for the counter
        # computer and the restaurant's own network.
        for origin in self.cors_list:
            if origin == "*" or "*" in origin:
                problems.append("CORS_ORIGINS must list the front end's exact address, never a wildcard")
            elif not _secure_or_local(origin):
                problems.append(f"CORS_ORIGINS entry {origin} must use https")
        # The address in password reset emails is opened from a phone or
        # another computer, so in staging and production it must be the
        # public https address. A local address there would be a dead link.
        if env in SECURE and not self.APP_URL.strip().lower().startswith("https://"):
            problems.append("APP_URL must be the https address people open (it is the address in password reset emails)")
        elif not _secure_or_local(self.APP_URL):
            problems.append("APP_URL must use https (it is the address in password reset emails)")
        if problems:
            raise UnsafeSettings(f"Unsafe settings for {env}: " + "; ".join(problems) + ".")
        return self

    def _lenco_safe(self, env: str) -> None:
        """Lenco fails closed everywhere, including development and tests:
        a mistake here would move real money."""
        mode = self.LENCO_MODE.strip().lower() or "off"
        if mode not in LENCO_MODES:
            raise UnsafeSettings(f"LENCO_MODE must be one of {', '.join(LENCO_MODES)}.")
        self.LENCO_MODE = mode
        if mode == "off":
            return
        token, base = self.LENCO_API_TOKEN.strip(), self.LENCO_BASE_URL.strip().rstrip("/")
        problems = []
        if len(token) < 20:
            problems.append("LENCO_API_TOKEN is missing or too short")
        if mode == "sandbox":
            if not base.startswith("https://"):
                problems.append("LENCO_BASE_URL must be the https sandbox address from Lenco")
            elif base.startswith(LENCO_LIVE_URL):
                problems.append("LENCO_BASE_URL points at live Lenco while LENCO_MODE=sandbox")
        if mode == "live":
            if env != "production":
                problems.append("live Lenco payments are only allowed in production")
            if self.LENCO_LIVE_APPROVED.strip() != LENCO_APPROVAL_WORDS:
                problems.append(f"live Lenco payments need the owners' approval recorded as "
                                f"LENCO_LIVE_APPROVED={LENCO_APPROVAL_WORDS}")
            base = base or LENCO_LIVE_URL
            if base != LENCO_LIVE_URL:
                problems.append(f"live Lenco must use {LENCO_LIVE_URL}")
        if problems:
            raise UnsafeSettings("Unsafe Lenco settings: " + "; ".join(problems) + ".")
        self.LENCO_BASE_URL = base

    @property
    def email_test_recipient(self) -> str:
        """The one inbox that receives every email in sandbox testing, or ''.
        Never in production, whatever is set."""
        if self.ENVIRONMENT == "production" or not self.EMAIL_TEST_MODE:
            return ""
        return self.EMAIL_TEST_RECIPIENT.strip()

    @property
    def secure_deployment(self) -> bool:
        """Staging and production: real people sign in from the internet, so
        every check that fails closed applies in full."""
        return self.ENVIRONMENT in SECURE

    @property
    def lenco_enabled(self) -> bool:
        return self.LENCO_MODE in ("sandbox", "live")

    @property
    def demo_link_on(self) -> bool:
        return len(self.DEMO_LINK_KEY.strip()) >= 24 and self.ENVIRONMENT != "production" and not self.SYSTEM_LIVE

    @property
    def demo_public_on(self) -> bool:
        return len(self.DEMO_PUBLIC_PASSWORD.strip()) >= 10 and self.ENVIRONMENT != "production" and not self.SYSTEM_LIVE

    @property
    def demo_on(self) -> bool:
        """Either kind of demo is switched on: made-up accounts are then demo accounts."""
        return self.demo_link_on or self.demo_public_on

    @property
    def two_step_paused(self) -> bool:
        """Whether the second sign-in step is switched off. Never in production."""
        return self.TWO_STEP_PAUSED and self.ENVIRONMENT != "production" and not self.SYSTEM_LIVE

    @property
    def test_sign_in_allowed(self) -> bool:
        """Whether the shared test password and the owner two-step exception
        may apply here at all. Never in staging or production, whatever the
        switch in the database says."""
        return self.ENVIRONMENT in TEST_SIGN_IN_ALLOWED

    @property
    def cors_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
