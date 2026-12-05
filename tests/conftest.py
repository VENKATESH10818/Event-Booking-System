"""Pytest configuration: isolated test database + FastAPI TestClient.

- The test database is a SEPARATE database whose name must end with "_test";
  the fixture refuses to run against any other database so a misconfigured
  DATABASE_URL can never drop the development/production database.
- The schema is applied via the real Alembic migrations (subprocess
  `alembic upgrade head`), NOT Base.metadata.create_all(), so every test run
  also validates the migrations themselves.
- Organizer accounts are provisioned the trusted way (direct database
  promotion), mirroring scripts/provision_organizer.py.
"""

import os
import subprocess
import sys
from pathlib import Path

# Must be set BEFORE importing app modules so the engine binds to the test DB.
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+psycopg2://postgres:postgres@localhost:5432/event_booking_test",
)
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-do-not-use-in-production")
os.environ.setdefault(
    "TEST_ADMIN_DB_URL",
    "postgresql://postgres:postgres@localhost:5432/postgres",
)

import psycopg2  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, update  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.models.user import User, UserRole  # noqa: E402
from app.main import app  # noqa: E402

ADMIN_DB_URL = os.environ["TEST_ADMIN_DB_URL"]
TEST_DB_NAME = os.environ["DATABASE_URL"].rsplit("/", 1)[-1]
REPO_ROOT = Path(__file__).resolve().parents[1]

TEST_ENGINE = create_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)


def _guard_test_database_name() -> None:
    """Refuse to touch any database that is not clearly a test database."""
    if not TEST_DB_NAME.endswith("_test"):
        raise RuntimeError(
            f"Refusing to use database {TEST_DB_NAME!r}: the test database name "
            "must end with '_test' so development/production databases are never "
            "dropped or modified by the test suite."
        )
    if TEST_DB_NAME == "event_booking":
        raise RuntimeError("Test database must differ from the development database.")


def _create_test_database() -> None:
    conn = psycopg2.connect(ADMIN_DB_URL)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(f'DROP DATABASE IF EXISTS "{TEST_DB_NAME}" WITH (FORCE)')
            cur.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')
    finally:
        conn.close()


def _drop_test_database() -> None:
    TEST_ENGINE.dispose()
    conn = psycopg2.connect(ADMIN_DB_URL)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(f'DROP DATABASE IF EXISTS "{TEST_DB_NAME}" WITH (FORCE)')
    finally:
        conn.close()


def _run_alembic(*args: str) -> None:
    """Run Alembic against the test database via subprocess (real migrations).

    Uses the installed 'alembic' console script rather than
    'python -m alembic', because the repository's own alembic/ migration
    directory would otherwise shadow the installed package.
    """
    result = subprocess.run(
        ["alembic", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"alembic {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}"
        )


@pytest.fixture(scope="session", autouse=True)
def _database():
    _guard_test_database_name()
    _create_test_database()
    _run_alembic("upgrade", "head")
    yield
    _run_alembic("downgrade", "base")
    _drop_test_database()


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
        session.rollback()
        session.close()


@pytest.fixture()
def make_organizer(db_session):
    """Provision an organizer the trusted way: direct database promotion.

    Mirrors scripts/provision_organizer.py. Public registration always
    creates customers, so tests cannot create organizers via the API.
    """

    def _promote(email: str) -> None:
        db_session.execute(
            update(User).where(User.email == email.lower()).values(role=UserRole.ORGANIZER)
        )
        db_session.commit()

    return _promote
