"""Orders in Postgres.

Every function that reads or changes an order needs the customer. None finds an order
by its ID alone.
"""

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, fields
from typing import Any

import psycopg

from support_agent.orders.cleaning import Hold, Order

COLUMNS = ", ".join(one.name for one in fields(Order))


@dataclass(frozen=True)
class Customer:
    """A brand and a phone, always together. 35 of the 43 phone numbers in the export
    have orders in more than one brand."""

    tenant: str
    phone: str = field(repr=False)


def find_orders(conn: psycopg.Connection, customer: Customer) -> list[Order]:
    rows = conn.execute(
        f"select {COLUMNS} from orders where tenant = %s and phone = %s"
        " order by order_date desc nulls last, order_id",
        [customer.tenant, customer.phone],
    ).fetchall()
    return [_order(row) for row in rows]


def find_order(
    conn: psycopg.Connection, customer: Customer, order_id: str, *, lock: bool = False
) -> Order | None:
    """None when it does not exist, and also when it is somebody else's. `lock`: the
    order stays as it is until this transaction ends."""
    row = conn.execute(
        f"select {COLUMNS} from orders"
        " where tenant = %s and phone = %s and order_id = %s"
        + (" for update" if lock else ""),
        [customer.tenant, customer.phone, order_id],
    ).fetchone()
    return _order(row) if row else None


def mark_cancelled(conn: psycopg.Connection, customer: Customer, order_id: str) -> None:
    conn.execute(
        "update orders set status = 'cancelled'"
        " where tenant = %s and phone = %s and order_id = %s",
        [customer.tenant, customer.phone, order_id],
    )


def set_address(
    conn: psycopg.Connection, customer: Customer, order_id: str, address: str
) -> None:
    conn.execute(
        "update orders set delivery_address = %s"
        " where tenant = %s and phone = %s and order_id = %s",
        [address, customer.tenant, customer.phone, order_id],
    )


def changed_address(
    conn: psycopg.Connection, customer: Customer, order_id: str
) -> str | None:
    """None when nobody has changed it. The client's export has no addresses."""
    row = conn.execute(
        "select delivery_address from orders"
        " where tenant = %s and phone = %s and order_id = %s",
        [customer.tenant, customer.phone, order_id],
    ).fetchone()
    return row[0] if row else None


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


def _order(row: tuple[Any, ...]) -> Order:
    values = dict(zip(COLUMNS.split(", "), row, strict=True))
    values["holds"] = frozenset(Hold(name) for name in values["holds"])
    return Order(**values)
