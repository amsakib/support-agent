from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from support_agent.orders.cleaning import Hold, Order
from support_agent.orders.report import load
from support_agent.orders.store import load_orders

EXPORT = Path(__file__).parents[2] / "data-pack" / "orders.csv"


@pytest.fixture(scope="module")
def cleaned() -> list[Order]:
    return load(EXPORT).orders


def stored_orders(conn: psycopg.Connection) -> dict[tuple[str, str], Order]:
    with conn.cursor(row_factory=dict_row) as cursor:
        rows = cursor.execute(
            "select tenant, order_id, phone, item, qty, total_bdt, order_date,"
            " status, payment, holds from orders"
        ).fetchall()
    orders = [
        Order(**row | {"holds": frozenset(map(Hold, row["holds"]))}) for row in rows
    ]
    return {order.key: order for order in orders}


def test_the_export_is_loaded(conn: psycopg.Connection, cleaned: list[Order]) -> None:
    assert load_orders(conn, cleaned) == 184
    held = conn.execute("select count(*) from orders where holds <> '{}'").fetchone()
    assert held == (31,)


def test_every_field_survives_the_round_trip(
    conn: psycopg.Connection, cleaned: list[Order]
) -> None:
    load_orders(conn, cleaned)
    assert stored_orders(conn) == {order.key: order for order in cleaned}

    # Worth naming, because these are the easy ones to lose
    wrong_total = stored_orders(conn)["aurora", "ORD-1005"]
    assert wrong_total.total_bdt is None
    assert wrong_total.holds == {Hold.TOTAL_INVALID, Hold.POSSIBLE_DOUBLE_ORDER}


def test_one_order_id_can_belong_to_two_brands(
    conn: psycopg.Connection, cleaned: list[Order]
) -> None:
    load_orders(conn, cleaned)
    rows = conn.execute(
        "select tenant, phone from orders where order_id = 'ORD-2001' order by tenant"
    ).fetchall()
    assert rows == [("aurora", "+8801711000001"), ("bytekart", "+8801711000003")]


def test_loading_again_keeps_a_cancellation(
    conn: psycopg.Connection, cleaned: list[Order]
) -> None:
    load_orders(conn, cleaned)
    conn.execute(
        "update orders set status = 'cancelled'"
        " where tenant = 'bytekart' and order_id = 'ORD-1005'"
    )
    before = stored_orders(conn)

    assert load_orders(conn, cleaned) == 0
    assert stored_orders(conn) == before
    assert before["bytekart", "ORD-1005"].status == "cancelled"


def test_a_failed_load_leaves_the_table_empty(
    conn: psycopg.Connection, cleaned: list[Order]
) -> None:
    with pytest.raises(psycopg.errors.UniqueViolation):
        load_orders(conn, [*cleaned, cleaned[0]])
    assert stored_orders(conn) == {}


def test_two_loads_at_the_same_moment(
    pool: ConnectionPool, cleaned: list[Order]
) -> None:
    start_together = Barrier(2)

    def run() -> int:
        with pool.connection() as conn:
            start_together.wait()
            return load_orders(conn, cleaned)

    with ThreadPoolExecutor(2) as threads:
        runs = [threads.submit(run) for _ in range(2)]
        assert sorted(run.result(timeout=20) for run in runs) == [0, 184]
