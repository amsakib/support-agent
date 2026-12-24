"""Giving a message to a person."""

import psycopg


def hand_over(
    conn: psycopg.Connection,
    *,
    tenant: str,
    event: int,
    reason: str,
    order_id: str | None = None,
) -> None:
    """One ticket for one message. The first reason stays, the audit log has all."""
    conn.execute(
        "insert into handovers (tenant, event, order_id, reason)"
        " values (%s, %s, %s, %s) on conflict (event) do nothing",
        [tenant, event, order_id, reason],
    )
