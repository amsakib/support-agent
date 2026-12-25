"""Give a person a token for the staff pages. It is shown once and only its hash is
saved, so a lost token is replaced and not looked up.

Run: uv run --env-file .env python -m support_agent.staff.add_approver NAME BRAND...

The same name again gives a new token and these brands, and the old token stops working.
Without a brand, the person is removed. What they decided stays in the audit log.
"""

import argparse
from collections.abc import Sequence

import psycopg

from support_agent.config import load_settings
from support_agent.orders.cleaning import TENANTS
from support_agent.staff.auth import hash_token, new_token


def save(conn: psycopg.Connection, name: str, tenants: Sequence[str]) -> str | None:
    """The new token, or None for a person who was removed. Needs the owner's rights:
    the running app may only read this table."""
    if not tenants:
        conn.execute("delete from approvers where name = %s", [name])
        return None
    token = new_token()
    conn.execute(
        "insert into approvers (name, token_hash, tenants) values (%s, %s, %s)"
        " on conflict (name) do update"
        " set token_hash = excluded.token_hash, tenants = excluded.tenants",
        [name, hash_token(token), sorted(set(tenants))],
    )
    return token


def main() -> None:
    parser = argparse.ArgumentParser(description="Add, change or remove an approver")
    parser.add_argument("name")
    parser.add_argument("brands", nargs="*", help=", ".join(sorted(TENANTS)))
    chosen = parser.parse_args()
    if unknown := set(chosen.brands) - TENANTS:
        parser.error(f"unknown brand: {', '.join(sorted(unknown))}")
    with psycopg.connect(load_settings().database_url) as conn:
        token = save(conn, chosen.name, chosen.brands)
    if token is None:
        print(f"{chosen.name} can no longer log in")
    else:
        print(f"{chosen.name}: {', '.join(chosen.brands)}")
        print(f"Token, shown only now: {token}")


if __name__ == "__main__":
    main()
