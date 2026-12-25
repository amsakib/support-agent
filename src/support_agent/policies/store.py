"""Policy versions in Postgres. A version is added, never changed or deleted."""

import json
from collections.abc import Collection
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


def list_policies(
    conn: psycopg.Connection, tenants: Collection[str]
) -> dict[str, list[Policy]]:
    """Every version of these brands, the newest first."""
    with conn.cursor(row_factory=class_row(Policy)) as cursor:
        found = cursor.execute(
            f"select {COLUMNS} from policies where tenant = any(%s)"
            " order by tenant, version desc",
            [list(tenants)],
        ).fetchall()
    return {
        tenant: [one for one in found if one.tenant == tenant]
        for tenant in sorted(tenants)
    }


class NotAdded(Exception):
    """Why nothing was saved, in words for the person."""


def add_version(
    conn: psycopg.Connection,
    tenant: str,
    *,
    after: int,
    starts: datetime | None,
    body: str,
    cancel_until: str | None,
    cancel_payment: str | None,
    address_until: str | None,
    by: str,
) -> Policy:
    """Save the version that follows `after`, the newest one that the person has seen.
    Without `starts` it is in effect from now on.

    When two people save at once, the primary key lets one of them through. The other
    must read the new version first: their text does not contain its changes."""
    with conn.cursor(row_factory=class_row(Policy)) as cursor:
        added = cursor.execute(
            f"insert into policies ({COLUMNS}, created_by)"
            " select tenant, version + 1, coalesce(%(starts)s, now()), %(body)s,"
            " %(cancel_until)s, %(cancel_payment)s, %(address_until)s, %(by)s"
            " from policies where tenant = %(tenant)s and version = %(after)s"
            # In order, and never in the past: answers that were given stay right
            " and coalesce(%(starts)s, now()) >= greatest(effective_from,"
            "  date_trunc('minute', now()))"
            f" on conflict (tenant, version) do nothing returning {COLUMNS}",
            {
                "tenant": tenant,
                "after": after,
                "starts": starts,
                "body": body,
                "cancel_until": cancel_until,
                "cancel_payment": cancel_payment,
                "address_until": address_until,
                "by": by,
            },
        ).fetchone()
    if added is not None:
        return added
    newest = conn.execute(
        "select version, created_by from policies where tenant = %s"
        " order by version desc limit 1",
        [tenant],
    ).fetchone()
    if newest is not None and newest[0] != after:
        raise NotAdded(
            f"{newest[1]} has saved version {newest[0]} in the meantime. Read it first."
        )
    raise NotAdded(
        "It must start now or later, and not before the version that it follows."
    )
