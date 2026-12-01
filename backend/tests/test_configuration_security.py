"""Production and staging authentication configuration fails closed."""
import asyncio
from types import SimpleNamespace

import pytest

from app.core.config import Settings, settings


def _secure_settings(**overrides):
    values = {
        "ENVIRONMENT": "production",
        "DATABASE_URL": "postgresql+psycopg://gb:pw@db.example.net/greenbuffet",
        "JWT_SECRET": "a-long-random-test-secret-with-more-than-32-bytes-93f4",
        "JWT_ALGORITHM": "HS256",
        "APP_URL": "https://greenbuffet.example",
        "CORS_ORIGINS": "https://greenbuffet.example",
        "EMAIL_MODE": "smtp",
        "SMTP_HOST": "smtp.example.net",
        "SMTP_USER": "greenbuffet@example.net",
        "SMTP_PASSWORD": "synthetic-test-password",
        "EMAIL_FROM": "greenbuffet@example.net",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.mark.parametrize("secret", ["change-me-in-env", "short", "a" * 64])
def test_secure_environment_rejects_default_weak_or_repetitive_jwt_secret(secret):
    with pytest.raises(ValueError, match="JWT_SECRET"):
        _secure_settings(JWT_SECRET=secret)


def test_secure_environment_accepts_a_strong_secret_and_real_postgres_url():
    config = _secure_settings()
    assert config.secure_deployment is True


@pytest.mark.parametrize("url", ["http://greenbuffet.example", "http://localhost:5173"])
def test_secure_environment_rejects_non_https_application_url(url):
    with pytest.raises(ValueError, match="APP_URL"):
        _secure_settings(APP_URL=url)


def test_secure_environment_rejects_test_database_and_file_email():
    with pytest.raises(ValueError, match="DATABASE_URL"):
        _secure_settings(DATABASE_URL="postgresql+psycopg://gb_app_x:pw@127.0.0.1:55433/greenbuffet_test_x")
    with pytest.raises(ValueError, match="EMAIL_MODE=file"):
        _secure_settings(EMAIL_MODE="file", EMAIL_FILE_DIR="C:/temp/mail")


def test_unknown_environment_is_rejected_and_development_defaults_remain_available():
    with pytest.raises(ValueError, match="ENVIRONMENT"):
        Settings(_env_file=None, ENVIRONMENT="prod-ish")
    assert Settings(_env_file=None, ENVIRONMENT="development").secure_deployment is False


def test_staging_does_not_allow_test_two_step_bypass(monkeypatch):
    from app.services.accounts import two_step_required

    monkeypatch.setattr(settings, "ENVIRONMENT", "staging")
    db = SimpleNamespace(get=lambda *_args: SimpleNamespace(value="true"))
    assert two_step_required(db, SimpleNamespace(role_id="owner")) is True


def test_secure_startup_refuses_database_test_sign_in_flag(monkeypatch):
    from app import main

    class FakeDb:
        def get(self, *_args):
            return SimpleNamespace(value="true")

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr("app.core.database.SessionLocal", FakeDb)

    async def enter_lifespan():
        async with main._lifespan(main.app):
            pass

    with pytest.raises(RuntimeError, match="signin.fill_passwords"):
        asyncio.run(enter_lifespan())
