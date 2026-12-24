"""Orders in Postgres."""

from collections.abc import Iterable
from dataclasses import asdict

import psycopg

from support_agent.orders.cleaning import Order


def load_orders(conn: psycopg.Connection, orders: Iterable[Order]) -> int:
    """Load the cleaned export, only into an empty table. Returns how many were added.

    After the first load our table is newer than the export: it has the
    cancellations and address changes made since. Loading again must not undo them.
    """
    with conn.transaction():
        # Two processes may start together. Without the lock both would see an empty
        # table. Others can still read; only writing waits until we commit.
        conn.execute("lock table orders in share row exclusive mode")
        if conn.execute("select 1 from orders limit 1").fetchone():
            return 0

        rows = [
            asdict(order) | {"holds": sorted(hold.value for hold in order.holds)}
            for order in orders
        ]
        with conn.cursor() as cursor:
            cursor.executemany(
                "insert into orders (tenant, order_id, phone, item, qty, total_bdt,"
                " order_date, status, payment, holds)"
                " values (%(tenant)s, %(order_id)s, %(phone)s, %(item)s, %(qty)s,"
                " %(total_bdt)s, %(order_date)s, %(status)s, %(payment)s, %(holds)s)",
                rows,
            )
        return len(rows)
