"""Prepare the database: tables, orders, policies, LangGraph's own tables. Safe to
repeat, but not to run twice at the same moment: LangGraph's part has no lock.

Run: uv run --env-file .env python -m support_agent.bootstrap
"""

from pathlib import Path

import psycopg

from support_agent.agent.graph import open_checkpointer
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

    with open_checkpointer(settings.database_url) as checkpointer:
        checkpointer.setup()


if __name__ == "__main__":
    run(load_settings())
