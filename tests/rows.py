"""Rows that a test needs before it can start."""

import json
from functools import cache
from pathlib import Path
from typing import Any

import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from support_agent.orders import report
from support_agent.orders.cleaning import CleanResult, Hold, Order
from support_agent.orders.store import load_orders
from support_agent.policies.store import seed
from support_agent.refunds import states

SAMPLES = Path(__file__).parents[1] / "data-pack" / "events.jsonl"


def load_export(conn: psycopg.Connection) -> None:
    """The client's 184 orders and the four policy versions."""
    load_orders(conn, clean_export().orders)
    seed(conn)


@cache
def clean_export() -> CleanResult:
    return report.load(report.EXPORT)


def sample(event_id: str) -> dict[str, Any]:
    """One line of the client's events.jsonl."""
    lines = SAMPLES.read_text(encoding="utf-8").splitlines()
    return next(one for one in map(json.loads, lines) if one["event_id"] == event_id)


def without_our_script(page: str) -> str:
    """A staff page without its one script. What is left must not contain any."""
    ours = '<script src="/static/staff.js" defer></script>'
    assert page.count(ours) <= 1
    return page.replace(ours, "")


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
    conn: psycopg.Connection,
    tenant: str = "aurora",
    event_id: str = "e01",
    *,
    phone: str = "+8801711000001",
    seq: int = 1,
    state: str = "received",
    actions: list[dict[str, str]] | None = None,
    body: str = "hello",
    sent_at: str = "2026-12-21T10:00:00+06:00",
) -> int:
    reply = None if state == "received" else f"reply to {event_id}"
    row = conn.execute(
        "insert into events (tenant, event_id, phone, seq, sent_at, body, state,"
        " reply, actions) values (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
        " returning id",
        [
            *(tenant, event_id, phone, seq, sent_at, body),
            *(state, reply, Jsonb(actions or [])),
        ],
    ).fetchone()
    assert row is not None
    return row[0]


def add_model_call(
    conn: psycopg.Connection,
    event: int,
    *,
    cost_usd: float | None = 0.001,
    outcome: str = "ok",
    is_fallback: bool = False,
) -> None:
    conn.execute(
        "insert into model_calls (tenant, run_event, model, prompt_version,"
        " is_fallback, outcome, cost_usd)"
        " select tenant, id, 'm', 'p', %s, %s, %s from events where id = %s",
        [is_fallback, outcome, cost_usd, event],
    )


def age(conn: psycopg.Connection, event: int, hours: float) -> None:
    """As if it had arrived so long ago."""
    conn.execute(
        "update events set received_at = now() - %s * interval '1 hour' where id = %s",
        [hours, event],
    )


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
