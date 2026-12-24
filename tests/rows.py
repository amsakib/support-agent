"""Rows that a refund needs before it can exist."""

import psycopg

from support_agent.orders.cleaning import Hold, Order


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
