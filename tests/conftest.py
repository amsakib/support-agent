"""A real Postgres for the tests that ask for one.

A test that needs the database takes `conn` or `pool`. A test that takes neither,
such as order cleaning, also runs without Postgres.
"""

import os
from collections.abc import Iterator

import psycopg
import pytest
from fake_provider import FakeProvider
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg_pool import ConnectionPool

from support_agent.db.migrate import migrate
from support_agent.db.pool import create_pool

TEST_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql://support_agent:local-only@127.0.0.1:55432/support_agent_test",
)


def recreate_database(url: str) -> None:
    name = str(conninfo_to_dict(url)["dbname"])
    if not name.endswith("_test"):
        raise RuntimeError(f"Refusing to delete {name!r}: its name must end in _test")
    try:
        admin = psycopg.connect(
            make_conninfo(url, dbname="postgres"), autocommit=True, connect_timeout=3
        )
    except psycopg.OperationalError as error:
        pytest.fail(f"Postgres is not running. Start it: make up\n{error}", False)
    with admin:
        database = sql.Identifier(name)
        admin.execute(
            sql.SQL("drop database if exists {} with (force)").format(database)
        )
        admin.execute(sql.SQL("create database {}").format(database))


@pytest.fixture(scope="session")
def migrated_pool() -> Iterator[ConnectionPool]:
    recreate_database(TEST_URL)
    migrate(TEST_URL)
    with create_pool(TEST_URL) as pool:
        yield pool


@pytest.fixture
def pool(migrated_pool: ConnectionPool) -> ConnectionPool:
    """Every table exists and is empty."""
    with migrated_pool.connection() as conn:
        tables = conn.execute(
            "select tablename from pg_tables"
            " where schemaname = 'public' and tablename <> 'schema_migrations'"
        ).fetchall()
        names = sql.SQL(", ").join(sql.Identifier(name) for (name,) in tables)
        conn.execute(sql.SQL("truncate {} restart identity cascade").format(names))
    return migrated_pool


@pytest.fixture
def conn(pool: ConnectionPool) -> Iterator[psycopg.Connection]:
    with pool.connection() as conn:
        yield conn


@pytest.fixture
def empty_database_url() -> str:
    """A database without any table, for testing the migrations themselves."""
    url = make_conninfo(TEST_URL, dbname="support_agent_empty_test")
    recreate_database(url)
    return url


@pytest.fixture
def provider() -> Iterator[FakeProvider]:
    with FakeProvider() as provider:
        yield provider
