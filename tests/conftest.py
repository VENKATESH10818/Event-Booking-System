"""Pytest configuration: isolated test database + FastAPI TestClient.

The test database is created from the admin connection in TEST_ADMIN_DB_URL
(default: localhost postgres) and is separate from the development database.
Tables are created from the SQLAlchemy metadata (equivalent schema to the
Alembic migration) and dropped after the session.
"""

import os
import warnings

# Must be set BEFORE importing app modules so the engine binds to the test DB.
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+psycopg2://postgres:postgres@localhost:5432/event_booking_test",
)
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-do-not-use-in-production")

import psycopg2  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.db.base import Base  # noqa: E402
import app.models  # noqa: E402, F401
from app.main import app  # noqa: E402

ADMIN_DB_URL = "postgresql://postgres:postgres@localhost:5432/postgres"
TEST_DB_NAME = os.environ["DATABASE_URL"].rsplit("/", 1)[-1]

TEST_ENGINE = create_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)


def _create_test_database() -> None:
    conn = psycopg2.connect(ADMIN_DB_URL)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(f'DROP DATABASE IF EXISTS "{TEST_DB_NAME}" WITH (FORCE)')
            cur.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')
    finally:
        conn.close()


@pytest.fixture(scope="session", autouse=True)
def _database():
    _create_test_database()
    Base.metadata.create_all(TEST_ENGINE)
    yield
    Base.metadata.drop_all(TEST_ENGINE)
    TEST_ENGINE.dispose()


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def db_session():
    """Direct DB access for arranging/verifying state in tests."""
    factory = sessionmaker(bind=TEST_ENGINE, autocommit=False, autoflush=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()
