import os

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool, StaticPool

from app.models import Base


def create_database_engine(database_url: str) -> Engine:
    if database_url.startswith("postgres://"):
        database_url = database_url.replace("postgres://", "postgresql+psycopg://", 1)
    elif database_url.startswith("postgresql://"):
        database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)

    is_sqlite = database_url.startswith("sqlite:")
    if is_sqlite:
        # In-memory/shared SQLite for tests uses StaticPool; file DB uses defaults.
        connect_args = {"check_same_thread": False}
        if database_url in {"sqlite://", "sqlite:///:memory:"} or ":memory:" in database_url:
            return create_engine(database_url, connect_args=connect_args, poolclass=StaticPool)
        return create_engine(database_url, connect_args=connect_args)

    # Supabase session/transaction poolers already multiplex clients. SQLAlchemy's
    # default QueuePool (5 + 10 overflow) saturates a 15-slot session pool and
    # blocks deploys/restarts. NullPool opens a connection only while in use.
    return create_engine(
        database_url,
        poolclass=NullPool,
        pool_pre_ping=True,
        connect_args={
            "connect_timeout": 3,
            "options": "-c statement_timeout=4000 -c lock_timeout=2000",
        },
    )


engine = create_database_engine(os.getenv("DATABASE_URL", "sqlite:///./aurum.db"))
SessionLocal = sessionmaker(bind=engine, autoflush=False)


def init_db() -> None:
    Base.metadata.create_all(bind=engine)
