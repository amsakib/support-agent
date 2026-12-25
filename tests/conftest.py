"""A real Postgres for the tests that ask for one.

A test that needs the database takes `conn` or `pool`. A test that takes neither,
such as order cleaning, also runs without Postgres.
"""

import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fake_provider import FakeProvider
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg_pool import ConnectionPool
from rows import load_export

from support_agent.agent.fake_model import FakeModel
from support_agent.agent.graph import open_checkpointer
from support_agent.agent.models import ChatModel, FallbackModel
from support_agent.api import create_app
from support_agent.config import Settings
from support_agent.db.migrate import migrate
from support_agent.db.pool import create_pool
from support_agent.staff.add_approver import save

TEST_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql://support_agent:local-only@127.0.0.1:55432/support_agent_test",
)

# Different for each test run, so that several can work side by side
API_PORT = 20000 + os.getpid() % 20000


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
    with open_checkpointer(TEST_URL) as checkpointer:
        checkpointer.setup()
    # The owner's rights, to empty tables and to look at everything
    with create_pool(TEST_URL, role=None) as pool:
        yield pool


@pytest.fixture
def pool(migrated_pool: ConnectionPool) -> ConnectionPool:
    """Every table exists and is empty."""
    with migrated_pool.connection() as conn:
        tables = conn.execute(
            "select tablename from pg_tables"
            " where schemaname = 'public' and tablename not like '%migrations'"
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
    # Named after the test database, so that test runs with their own database can
    # work side by side
    name = str(conninfo_to_dict(TEST_URL)["dbname"]).removesuffix("_test")
    url = make_conninfo(TEST_URL, dbname=f"{name}_empty_test")
    recreate_database(url)
    return url


@pytest.fixture
def provider() -> Iterator[FakeProvider]:
    with FakeProvider() as provider:
        yield provider


type Serve = Callable[..., AbstractContextManager[TestClient]]


@pytest.fixture
def serve(pool: ConnectionPool) -> Serve:
    """`with serve(main, fallback) as client:` is the whole service with these models.
    The orders and the policies are loaded."""
    with pool.connection() as conn:
        load_export(conn)

    def start(*models: ChatModel, **settings: Any) -> TestClient:
        chosen = Settings(TEST_URL, "http://never-called", version="abc123", **settings)
        chain = FallbackModel(*models, timeout=chosen.model_timeout_seconds)
        return TestClient(create_app(chosen, chain))

    return start


type Browser = Callable[..., TestClient]


@pytest.fixture
def browser(serve: Serve, pool: ConnectionPool) -> Iterator[Browser]:
    """`browser("Rahim", "aurora")` is this person's browser, logged in. Without a name
    nobody is. All of them look at the same running service."""
    with serve(FakeModel(), session_secret="s" * 32, demo_mode=True) as service:

        def open_browser(name: str | None = None, *brands: str) -> TestClient:
            # https, because the cookie is not sent without it
            client = TestClient(
                service.app, base_url="https://testserver", follow_redirects=False
            )
            if name is not None:
                with pool.connection() as conn:
                    token = save(conn, name, brands)
                assert client.post("/login", data={"token": token}).status_code == 303
            return client

        yield open_browser


@pytest.fixture
def start_worker(
    pool: ConnectionPool, provider: FakeProvider
) -> Iterator[Callable[..., subprocess.Popen]]:
    """Start a real worker process on the test database and the fake provider. It
    never outlives the test, because the next one empties the tables."""
    started: list[subprocess.Popen] = []

    def start(**settings: float) -> subprocess.Popen:
        environment = {name.upper(): str(value) for name, value in settings.items()}
        worker = subprocess.Popen(
            [sys.executable, "-m", "support_agent.worker"],
            env=os.environ
            | {"DATABASE_URL": TEST_URL, "PAYMENT_URL": provider.url, "FAKE_MODEL": "1"}
            | environment,
        )
        started.append(worker)
        return worker

    yield start
    for worker in started:
        worker.kill()
        worker.wait()


@pytest.fixture
def start_api(serve: Serve) -> Iterator[Callable[..., subprocess.Popen]]:
    """Start a real API process on the test database. It listens on `API_PORT`."""
    started: list[subprocess.Popen] = []

    def start(model: str = "fake") -> subprocess.Popen:
        script = Path(__file__).with_name("run_api.py")
        api = subprocess.Popen(
            [sys.executable, str(script), str(API_PORT), model],
            env=os.environ
            | {
                "DATABASE_URL": TEST_URL,
                "PAYMENT_URL": "http://never-called",
                "FAKE_MODEL": "1",
                "MODEL_TIMEOUT_SECONDS": "1.4",
                "RUN_LEASE_SECONDS": "3",
            },
        )
        started.append(api)
        return api

    yield start
    for api in started:
        api.kill()
        api.wait()
