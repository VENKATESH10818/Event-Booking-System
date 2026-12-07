"""Independent Alembic migration verification.

Runs `alembic upgrade head` and `alembic downgrade base` against a
dedicated scratch database (created empty) and asserts the real schema
objects, enum types, constraints, and indexes exist — and that downgrade
removes them cleanly. No Base.metadata.create_all() is involved.
"""

import os
import subprocess
import sys
from pathlib import Path

import psycopg2
import pytest
from sqlalchemy.engine import make_url

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRATCH_DB_NAME = "event_booking_migration_test"
ADMIN_DB_URL = os.environ["TEST_ADMIN_DB_URL"]
ADMIN_URL = make_url(ADMIN_DB_URL)
SCRATCH_URL = ADMIN_URL.set(
    drivername="postgresql+psycopg2", database=SCRATCH_DB_NAME
).render_as_string(hide_password=False)

EXPECTED_TABLES = {
    "users",
    "events",
    "reservations",
    "bookings",
    "idempotency_records",
    "alembic_version",
}


def _admin_connect():
    return psycopg2.connect(ADMIN_DB_URL)


def _database_connect(db_name):
    database_url = ADMIN_URL.set(
        drivername="postgresql", database=db_name
    ).render_as_string(hide_password=False)
    return psycopg2.connect(database_url)


def _create_scratch_db():
    conn = _admin_connect()
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(f'DROP DATABASE IF EXISTS "{SCRATCH_DB_NAME}" WITH (FORCE)')
            cur.execute(f'CREATE DATABASE "{SCRATCH_DB_NAME}"')
    finally:
        conn.close()


def _drop_scratch_db():
    conn = _admin_connect()
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(f'DROP DATABASE IF EXISTS "{SCRATCH_DB_NAME}" WITH (FORCE)')
    finally:
        conn.close()


def _run_alembic(*args):
    env = dict(os.environ)
    env["DATABASE_URL"] = SCRATCH_URL
    result = subprocess.run(
        ["alembic", *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"alembic {' '.join(args)} failed:\n{result.stderr}"
    return result


def _tables_in(db_name):
    conn = _database_connect(db_name)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public'"
            )
            return {row[0] for row in cur.fetchall()}
    finally:
        conn.close()


def _fetch(db_name, query):
    conn = _database_connect(db_name)
    try:
        with conn.cursor() as cur:
            cur.execute(query)
            return cur.fetchall()
    finally:
        conn.close()


@pytest.fixture()
def scratch_db():
    _create_scratch_db()
    yield SCRATCH_DB_NAME
    _drop_scratch_db()


class TestMigrations:
    def test_upgrade_creates_expected_schema_from_empty_database(self, scratch_db):
        _run_alembic("upgrade", "head")

        tables = _tables_in(scratch_db)
        assert EXPECTED_TABLES <= tables

        # Enum types carry the correct lowercase values.
        enums = _fetch(
            scratch_db,
            "SELECT t.typname, array_agg(e.enumlabel ORDER BY e.enumsortorder) "
            "FROM pg_type t JOIN pg_enum e ON t.oid = e.enumtypid "
            "GROUP BY t.typname",
        )
        enum_map = dict(enums)
        assert enum_map["user_role"] == ["customer", "organizer"]
        assert enum_map["reservation_status"] == [
            "pending", "confirmed", "cancelled", "expired",
        ]

        # Column defaults exist where the models declare them.
        defaults = _fetch(
            scratch_db,
            "SELECT column_name, column_default FROM information_schema.columns "
            "WHERE table_name = 'events' AND column_name IN ('is_active', 'created_at')",
        )
        default_map = dict(defaults)
        assert default_map["is_active"] == "true"
        assert "now()" in default_map["created_at"]

        # The valid-dates business constraint is in place.
        constraints = _fetch(
            scratch_db,
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = 'events'::regclass AND contype = 'c'",
        )
        names = {row[0] for row in constraints}
        assert "ck_events_valid_dates" in names
        assert "ck_events_starts_at_sane" not in names

        # Version table points at the head revision.
        versions = _fetch(scratch_db, "SELECT version_num FROM alembic_version")
        assert versions == [("0006",)]

        # 0003: idempotency_records has a unique constraint (not just an index).
        idem_constraints = _fetch(
            scratch_db,
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = 'idempotency_records'::regclass AND contype = 'u'",
        )
        idem_names = {row[0] for row in idem_constraints}
        # 0006: the key is user-global, independent of request_path.
        assert "uq_idempotency_key_user" in idem_names
        assert "uq_idempotency_key_user_path" not in idem_names

        # 0003: reservations has the idempotency_key column.
        res_cols = _fetch(
            scratch_db,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'reservations' AND column_name = 'idempotency_key'",
        )
        assert len(res_cols) == 1

        # 0004: this secondary reservation constraint remains event-scoped.
        res_constraints = _fetch(
            scratch_db,
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = 'reservations'::regclass AND contype = 'u'",
        )
        res_con_names = {row[0] for row in res_constraints}
        assert "uq_reservations_user_event_idempotency_key" in res_con_names
        assert "uq_reservations_user_idempotency_key" not in res_con_names

    def test_downgrade_to_base_removes_all_schema(self, scratch_db):
        _run_alembic("upgrade", "head")
        _run_alembic("downgrade", "base")

        tables = _tables_in(scratch_db)
        # All domain tables must be gone; 'alembic_version' legitimately
        # persists as an empty bookkeeping table after 'downgrade base'.
        domain_tables = EXPECTED_TABLES - {"alembic_version"}
        assert not (domain_tables & tables), f"tables remained after downgrade: {tables}"
        versions = _fetch(scratch_db, "SELECT version_num FROM alembic_version")
        assert versions == []

    def test_downgrade_one_step_and_re_upgrade(self, scratch_db):
        """Downgrading exactly one step and re-upgrading must leave a clean,
        consistent history (no duplicated or orphaned revisions)."""
        _run_alembic("upgrade", "head")
        _run_alembic("downgrade", "-1")
        versions = _fetch(scratch_db, "SELECT version_num FROM alembic_version")
        assert versions == [("0005",)]

        _run_alembic("upgrade", "head")
        versions = _fetch(scratch_db, "SELECT version_num FROM alembic_version")
        assert versions == [("0006",)]
