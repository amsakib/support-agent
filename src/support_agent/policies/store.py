"""Policy versions in Postgres. A version is added, never changed or deleted."""

import json
from datetime import datetime
from pathlib import Path

import psycopg
from psycopg.rows import class_row

from support_agent.policies.rules import Policy

SEED = Path(__file__).parents[3] / "seed" / "policies"

COLUMNS = ", ".join(Policy.__dataclass_fields__)


def seed(conn: psycopg.Connection, folder: Path = SEED) -> int:
    """Add the versions we start with. Returns how many were new.

    Safe to repeat: a version that exists stays as it is, because an earlier
    decision may point at it. To correct one, add the next version."""
    files = sorted(folder.glob("*.json"))
    if not files:
        raise RuntimeError(f"No policies found in {folder}")
    added = 0
    for file in files:
        row = json.loads(file.read_text(encoding="utf-8"))
        row["body"] = file.with_suffix(".md").read_text(encoding="utf-8")
        added += conn.execute(
            f"insert into policies ({COLUMNS}, created_by)"
            " values (%(tenant)s, %(version)s, %(effective_from)s, %(body)s,"
            " %(cancel_until)s, %(cancel_payment)s, %(address_until)s, 'seed')"
            " on conflict (tenant, version) do nothing",
            row,
        ).rowcount
    return added


def get_policy(conn: psycopg.Connection, tenant: str, version: int) -> Policy:
    with conn.cursor(row_factory=class_row(Policy)) as cursor:
        policy = cursor.execute(
            f"select {COLUMNS} from policies where tenant = %s and version = %s",
            [tenant, version],
        ).fetchone()
    assert policy is not None  # versions are never deleted
    return policy


def policy_at(
    conn: psycopg.Connection, tenant: str, sent_at: datetime
) -> Policy | None:
    """The version in effect when a message was sent. None before the first one."""
    if sent_at.tzinfo is None:
        raise ValueError("sent_at has no time zone")
    with conn.cursor(row_factory=class_row(Policy)) as cursor:
        return cursor.execute(
            f"select {COLUMNS} from policies"
            " where tenant = %s and effective_from <= %s"
            # Two versions may start at the same time: the later one corrects it
            " order by effective_from desc, version desc limit 1",
            [tenant, sent_at],
        ).fetchone()
