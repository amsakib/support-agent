"""Back to the client's data, so that a second visitor does not see what the first did.

Only for the demo, like the test chat. It deletes, which the running app may not do, so
it opens a connection of its own with the owner's rights.

The payment provider keeps its records, as a real one would. The same refund after a
reset sends the same key, so the provider returns the payment that it knows: the refund
ends as `paid`, and nothing is paid a second time.
"""

import psycopg
from psycopg import sql

from support_agent.orders import report
from support_agent.orders.store import load_orders
from support_agent.policies.store import seed

# People keep their login. The worker says every second that it is alive
KEPT = ["approvers", "worker_status"]
WAIT_SECONDS = 5  # for whoever is writing at this moment


class Busy(Exception):
    """Something is in progress. Nothing was deleted."""


def reset(database_url: str) -> None:
    """All of it in one transaction: whoever looks sees everything old or everything
    new. The numbers go on and do not start at 1 again, so a page that was open before
    cannot decide about a new refund."""
    orders = report.load(report.EXPORT).orders
    try:
        with psycopg.connect(database_url) as conn:
            conn.execute(f"set local lock_timeout = '{WAIT_SECONDS}s'")
            # Every step of a run and of a refund changes one of these three
            conn.execute("lock customers, events, refunds in access exclusive mode")
            [busy] = conn.execute(
                "select exists (select from events where state = 'received')"
                " or exists (select from refunds where state in ('approved', 'sending'))"
            ).fetchone()
            if busy:
                raise Busy("A message or a refund is still in progress")
            conn.execute(
                sql.SQL("truncate {}").format(
                    sql.SQL(", ").join(sql.Identifier(name) for name in _tables(conn))
                )
            )
            load_orders(conn, orders)
            seed(conn)
    except (psycopg.errors.LockNotAvailable, psycopg.errors.DeadlockDetected) as error:
        raise Busy("The system is working at this moment") from error


def _tables(conn: psycopg.Connection) -> list[str]:
    """LangGraph's too: they hold the steps of the runs that are deleted here."""
    rows = conn.execute(
        "select tablename from pg_tables where schemaname = 'public'"
        " and tablename not like '%%migrations' and tablename <> all(%s)",
        [KEPT],
    )
    return [name for (name,) in rows]
