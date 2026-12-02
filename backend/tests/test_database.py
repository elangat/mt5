import pytest
from sqlalchemy.pool import NullPool

from app.database import create_database_engine


@pytest.mark.parametrize(
    "database_url",
    [
        "postgres://demo:password@localhost:5432/aurum?sslmode=require",
        "postgresql://demo:password@localhost:5432/aurum?sslmode=require",
    ],
)
def test_postgres_urls_use_psycopg(database_url):
    engine = create_database_engine(database_url)
    try:
        assert engine.url.drivername == "postgresql+psycopg"
        assert engine.url.query["sslmode"] == "require"
        assert isinstance(engine.pool, NullPool)
    finally:
        engine.dispose()
