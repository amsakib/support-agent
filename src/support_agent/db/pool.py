"""Database connections.

`with pool.connection() as conn:` is one transaction: it commits at the end of the
block and rolls back when the block raises. Never call the model or the payment
provider inside one.
"""

import psycopg
from psycopg_pool import ConnectionPool

APP_ROLE = "support_agent_app"  # see migrations/0004_app_role.sql


def create_pool(
    url: str, max_size: int = 10, *, role: str | None = APP_ROLE
) -> ConnectionPool:
    """Connections with the limited rights of the app. `role=None` keeps the rights of
    the login."""
    return ConnectionPool(
        url,
        kwargs={"options": f"-c role={role}"} if role else None,
        min_size=1,
        max_size=max_size,
        open=True,
        timeout=10,  # seconds to wait for a free connection
        # Test a connection before handing it out, so that a restart of Postgres
        # does not make the next requests fail.
        check=ConnectionPool.check_connection,
    )


def limit_to_brand(conn: psycopg.Connection, tenant: str) -> None:
    """From here to the end of this transaction, `orders` has only this brand's rows,
    also for a query that forgets to ask for the brand. Without it, it has none."""
    conn.execute("select set_config('app.tenant', %s, true)", [tenant])
