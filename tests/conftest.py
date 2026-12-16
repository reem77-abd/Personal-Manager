"""
Test setup shared by all test files.

The tests use a SEPARATE database (TEST_DATABASE_URL in .env), never your
normal one, because they create and change rows. If TEST_DATABASE_URL is not
set, every database test is skipped instead of touching real data.

Each test runs inside a transaction that is rolled back at the end, so the
test database stays empty and tests do not affect each other.
"""
import os

import pytest
from dotenv import load_dotenv

from app.db import connect
from db.migrate import run_migrations

load_dotenv()
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")


@pytest.fixture(scope="session")
def migrated_db():
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL is not set in .env")
    if TEST_DATABASE_URL == os.environ.get("DATABASE_URL"):
        pytest.exit("TEST_DATABASE_URL must be a different database than DATABASE_URL!")
    run_migrations(TEST_DATABASE_URL)
    return TEST_DATABASE_URL


@pytest.fixture
def conn(migrated_db):
    connection = connect(migrated_db)
    yield connection
    connection.rollback()     # undo everything the test wrote
    connection.close()


@pytest.fixture(autouse=True)
def _encryption_key(monkeypatch):
    """A throwaway key so tests never need the team's real key."""
    from cryptography.fernet import Fernet
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())


@pytest.fixture
def user(conn):
    from app.repositories import users
    return users.create_user(conn, phone="212600000001", name="Test User")


@pytest.fixture
def other_user(conn):
    from app.repositories import users
    return users.create_user(conn, phone="212600000002", name="Someone Else")
