"""Prepare the database: migrate it, then load orders and policies. Safe to repeat.

Run: uv run --env-file .env python -m support_agent.bootstrap
"""

from pathlib import Path

import psycopg

from support_agent.config import Settings, load_settings
from support_agent.db.migrate import migrate
from support_agent.orders import report
from support_agent.orders.store import load_orders
from support_agent.policies.store import seed

EXPORT = Path(__file__).parents[2] / "data-pack" / "orders.csv"


def run(settings: Settings) -> None:
    applied = migrate(settings.database_url)
    print(f"Migrations applied: {len(applied)}")

    # The same reader as the cleaning report, so the report describes what we load
    orders = report.load(EXPORT).orders
    with psycopg.connect(settings.database_url) as conn:
        print(f"{load_orders(conn, orders)} orders loaded")
        print(f"{seed(conn)} policy versions added")


if __name__ == "__main__":
    run(load_settings())
