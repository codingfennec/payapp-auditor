"""SQLAlchemy setup with SQLite (foreign keys enforced on every connection)."""
from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import DATABASE_URL, DB_PATH


class Base(DeclarativeBase):
    pass


engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})


@event.listens_for(engine, "connect")
def _fk_pragma_on_connect(dbapi_connection, _record):
    """SQLite ignores FK constraints unless the pragma is set per connection."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)


def get_session():
    """FastAPI dependency yielding a request-scoped session."""
    with SessionLocal() as session:
        yield session


def check_db() -> bool:
    """Return True if the database is reachable."""
    from sqlalchemy import text

    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return True


def init_db() -> None:
    """Bring the database schema up to date via reversible migrations.

    If the database has no domain data yet, seed the demo dataset so the
    app boots with coherent sample data (idempotent; never overwrites).
    """
    from sqlalchemy import text

    from .migrations import upgrade

    upgrade(engine)
    with engine.connect() as conn:
        has_data = conn.execute(text("SELECT COUNT(*) FROM contracts")).scalar()
    if not has_data:
        from .seed import seed

        seed(engine)