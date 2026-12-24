"""Apply the numbered SQL files in migrations/, in order, each one once."""

from pathlib import Path

import psycopg

MIGRATIONS = Path(__file__).parents[3] / "migrations"

# Any fixed number works, as long as nothing else in this database locks it.
LOCK_ID = 20261224


def migrate(url: str, folder: Path = MIGRATIONS) -> list[str]:
    """Apply what is new and return the file names. Safe to run twice at once.

    It opens a connection of its own instead of using the pool. The lock belongs to
    this connection, so Postgres releases it when the connection closes, also when
    the process is killed."""
    files = sorted(folder.glob("*.sql"))
    if not files:
        raise RuntimeError(f"No migrations found in {folder}")

    # autocommit: nothing opens a transaction except `conn.transaction()` below
    with psycopg.connect(url, autocommit=True) as conn:
        # First the lock, then the look at what is applied. The other way round,
        # two processes would both see an empty list.
        conn.execute("select pg_advisory_lock(%s)", [LOCK_ID])
        conn.execute(
            "create table if not exists schema_migrations ("
            " name text primary key,"
            " applied_at timestamptz not null default now())"
        )
        applied = {
            name for (name,) in conn.execute("select name from schema_migrations")
        }
        new_files = [file for file in files if file.name not in applied]
        for file in new_files:
            with conn.transaction():
                conn.execute(file.read_bytes())
                conn.execute(
                    "insert into schema_migrations (name) values (%s)", [file.name]
                )
        return [file.name for file in new_files]
