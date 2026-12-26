"""What the running app cannot do, even with a bug."""

from collections.abc import Iterator

import psycopg
import pytest
from conftest import TEST_URL
from psycopg.errors import InsufficientPrivilege
from psycopg_pool import ConnectionPool
from rows import load_export

from support_agent.db.pool import create_pool, limit_to_brand


@pytest.fixture
def app(pool: ConnectionPool) -> Iterator[ConnectionPool]:
    """The pool that the API and the worker use."""
    with pool.connection() as conn:
        load_export(conn)
    with create_pool(TEST_URL, max_size=1) as app:
        yield app


def brands(conn: psycopg.Connection) -> list[tuple[str, int]]:
    """A query that forgot the brand."""
    return conn.execute("select tenant, count(*) from orders group by 1").fetchall()


def test_a_query_without_a_brand_returns_only_the_brand_of_the_transaction(
    app: ConnectionPool,
) -> None:
    with app.connection() as conn:
        assert brands(conn) == []
    with app.connection() as conn:
        limit_to_brand(conn, "bytekart")
        assert brands(conn) == [("bytekart", 61)]
    with app.connection() as conn:  # the same connection, the next transaction
        assert brands(conn) == []


def test_an_update_cannot_reach_another_brand(app: ConnectionPool) -> None:
    with app.connection() as conn:
        limit_to_brand(conn, "bytekart")
        # ORD-2001 exists at Aurora and at ByteKart
        changed = conn.execute(
            "update orders set delivery_address = 'x' where order_id = 'ORD-2001'"
        )
        assert changed.rowcount == 1
        with pytest.raises(InsufficientPrivilege):
            conn.execute(
                "update orders set tenant = 'aurora' where order_id = 'ORD-2001'"
            )


@pytest.mark.parametrize(
    "query",
    [
        "update audit_log set decision = 'x'",
        "delete from audit_log",
        "truncate audit_log",
        "update policies set body = 'x'",
        "update tool_results set tool = 'x'",
        "delete from refunds",
        "delete from events",
        "delete from alerts",
        "insert into orders select * from orders",
        "update approvers set tenants = '{aurora}'",
        "select * from checkpoints",  # customer text, only for LangGraph
    ],
)
def test_forbidden(app: ConnectionPool, query: str) -> None:
    with app.connection() as conn, pytest.raises(InsufficientPrivilege):
        conn.execute(query)
