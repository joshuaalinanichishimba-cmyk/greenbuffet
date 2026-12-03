"""Database engine and session handling."""
from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings

# A restaurant at lunch has several tills, the kitchen board and a manager's
# dashboard all talking at once. The default pool of five is too small for
# that: requests queue behind each other and the till feels slow.
engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
    pool_recycle=1800,
    # Fail fast when the database cannot be reached, rather than hanging a
    # request for minutes.
    pool_timeout=10,
    connect_args={"connect_timeout": 10} if settings.DATABASE_URL.startswith("postgresql") else {},
    future=True,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


_limited = False


def limit_statement_time(milliseconds: int) -> None:
    """Every new database connection of this process gets a statement time
    limit. Called once by the web server at start-up (app.main), so requests
    are limited while updates, backups and scripts are not."""
    from sqlalchemy import event

    global _limited
    if milliseconds <= 0 or engine.dialect.name != "postgresql" or _limited:
        return
    _limited = True

    @event.listens_for(engine, "connect")
    def _limit(dbapi_connection, _record):  # noqa: ANN001
        cursor = dbapi_connection.cursor()
        cursor.execute(f"SET statement_timeout = {int(milliseconds)}")
        cursor.close()
        # psycopg starts a transaction for the SET; end it so the connection
        # goes back to the pool clean.
        dbapi_connection.commit()


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency: one database session per request.

    The session is rolled back and closed even if the endpoint raises, so a
    half-finished sale can never be left committed.
    """
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
