"""Database connections.

`with pool.connection() as conn:` is one transaction: it commits at the end of the
block and rolls back when the block raises. Never call the model or the payment
provider inside one.
"""

from psycopg_pool import ConnectionPool


def create_pool(url: str, max_size: int = 10) -> ConnectionPool:
    return ConnectionPool(
        url,
        min_size=1,
        max_size=max_size,
        open=True,
        timeout=10,  # seconds to wait for a free connection
        # Test a connection before handing it out, so that a restart of Postgres
        # does not make the next requests fail.
        check=ConnectionPool.check_connection,
    )
