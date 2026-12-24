"""Rows that a test needs before it can start."""

import psycopg
from psycopg_pool import ConnectionPool

from support_agent.orders.cleaning import Hold, Order
from support_agent.refunds import states


def add_order(
    conn: psycopg.Connection,
    total_bdt: int | None = 1500,
    *,
    tenant: str = "aurora",
    order_id: str = "ORD-1",
    holds: frozenset[Hold] = frozenset(),
) -> Order:
    order = Order(
        tenant=tenant,
        order_id=order_id,
        phone="+8801711000001",
        item="Cotton kurti",
        qty=1,
        total_bdt=total_bdt,
        order_date=None,
        status="placed",
        payment="bKash",
        holds=holds,
    )
    conn.execute(
        "insert into orders (tenant, order_id, phone, item, qty, total_bdt, status,"
        " payment, holds) values (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
        [
            order.tenant,
            order.order_id,
            order.phone,
            order.item,
            order.qty,
            order.total_bdt,
            order.status,
            order.payment,
            sorted(order.holds),
        ],
    )
    return order


def add_event(
    conn: psycopg.Connection, tenant: str = "aurora", event_id: str = "e01"
) -> int:
    row = conn.execute(
        "insert into events (tenant, event_id, phone, seq, sent_at, body, state)"
        " values (%s, %s, '+8801711000001', 1, now(), 'hello', 'received')"
        " returning id",
        [tenant, event_id],
    ).fetchone()
    assert row is not None
    return row[0]


def approved_refund(pool: ConnectionPool, order_id: str = "ORD-1") -> int:
    """A refund of 1,500 for Aurora that is ready to be sent."""
    with pool.connection() as conn:
        refund = states.create_refund(
            conn,
            add_order(conn, 1500, order_id=order_id),
            reason="cancelled",
            event=add_event(conn, event_id=order_id),
            policy_version=1,
            automatic=True,
            photo_required=False,
        )
    assert refund.state == "approved"
    return refund.id
