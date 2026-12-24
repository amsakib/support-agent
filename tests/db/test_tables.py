"""The database refuses bad rows even when our code has a bug."""

import psycopg
import pytest
from psycopg import errors


def add_order(conn: psycopg.Connection, tenant: str, order_id: str = "ORD-1") -> None:
    conn.execute(
        "insert into orders (tenant, order_id, phone, item, qty, total_bdt)"
        " values (%s, %s, '+8801711000001', 'Cotton kurti', 1, 1500)",
        [tenant, order_id],
    )


def add_event(conn: psycopg.Connection, tenant: str, event_id: str = "e01") -> int:
    row = conn.execute(
        "insert into events (tenant, event_id, phone, seq, sent_at, body, state)"
        " values (%s, %s, '+8801711000001', 1, now(), 'hello', 'received')"
        " returning id",
        [tenant, event_id],
    ).fetchone()
    assert row is not None
    return row[0]


def add_refund(
    conn: psycopg.Connection,
    event: int,
    *,
    amount: int = 1500,
    state: str = "needs_approval",
) -> None:
    conn.execute(
        "insert into refunds (tenant, order_id, amount_bdt, state, reason,"
        " policy_version, requested_by_event)"
        " values ('aurora', 'ORD-1', %s, %s, 'damaged', 1, %s)",
        [amount, state, event],
    )


def test_a_second_refund_for_one_order_is_refused(conn: psycopg.Connection) -> None:
    add_order(conn, "aurora")
    add_refund(conn, add_event(conn, "aurora", "e01"))
    second_message = add_event(conn, "aurora", "e02")
    with pytest.raises(errors.UniqueViolation), conn.transaction():
        add_refund(conn, second_message)


@pytest.mark.parametrize("amount", [0, -1500])
def test_a_refund_must_be_more_than_zero(conn: psycopg.Connection, amount: int) -> None:
    add_order(conn, "aurora")
    event = add_event(conn, "aurora")
    with pytest.raises(errors.CheckViolation), conn.transaction():
        add_refund(conn, event, amount=amount)


def test_an_unknown_refund_state_is_refused(conn: psycopg.Connection) -> None:
    add_order(conn, "aurora")
    event = add_event(conn, "aurora")
    with pytest.raises(errors.CheckViolation), conn.transaction():
        add_refund(conn, event, state="refunded")


def test_a_refund_cannot_point_at_another_brands_message(
    conn: psycopg.Connection,
) -> None:
    add_order(conn, "aurora")
    event = add_event(conn, "bytekart")
    with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
        add_refund(conn, event)


def test_a_handover_cannot_point_at_another_brands_message(
    conn: psycopg.Connection,
) -> None:
    event = add_event(conn, "bytekart")
    with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
        conn.execute(
            "insert into handovers (tenant, event, reason) values ('aurora', %s, 'x')",
            [event],
        )


def test_every_test_starts_with_empty_tables(conn: psycopg.Connection) -> None:
    assert conn.execute("select count(*) from events").fetchone() == (0,)
