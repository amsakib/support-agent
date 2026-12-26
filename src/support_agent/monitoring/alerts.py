"""Which numbers need somebody's attention.

The worker calls `check` every minute. One problem of one brand is one alert: it is opened
once, and closed when the problem has ended. Alerts are shown on the dashboard only.

A worker that has stopped cannot raise an alert. The dashboard and /health look at that.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import psycopg
from psycopg.rows import class_row

from support_agent.config import Settings
from support_agent.monitoring.metrics import HOURS, Numbers, numbers
from support_agent.orders.cleaning import TENANTS

COST_LIMIT_USD = 0.005  # for each message, from the assignment
ENOUGH_MESSAGES = 10  # with fewer, one failure would already be "more than 10%"
QUERY_SECONDS = 5  # the worker has refunds to send


@dataclass(frozen=True)
class Alert:
    tenant: str
    kind: str
    detail: str
    opened_at: datetime
    closed_at: datetime | None


def problems(one: Numbers, settings: Settings, now: datetime) -> dict[str, str]:
    """What is wrong at this brand now, and in words why. Pure."""
    found = {}
    if one.cost_per_message > COST_LIMIT_USD:
        found["cost"] = (
            f"USD {one.cost_per_message:.4f} for each message,"
            f" the limit is {COST_LIMIT_USD}"
        )
    limit = settings.run_limit_seconds
    if one.p95_ms is not None and one.p95_ms > limit * 1000:
        found["slow"] = (
            f"5% of the replies took {one.p95_ms / 1000:.1f} seconds or longer,"
            f" the limit is {limit:g}"
        )
    if (
        one.messages >= ENOUGH_MESSAGES
        and one.fallback_percent > settings.alert_fallback_percent
    ):
        found["fallback"] = (
            f"The main model was not enough for {one.fallback} of {one.messages} messages"
        )
    longest = timedelta(hours=settings.alert_approval_hours)
    if one.oldest_request is not None and now - one.oldest_request > longest:
        found["approval"] = (
            f"A refund waits for approval for more than"
            f" {settings.alert_approval_hours} hours"
        )
    if one.unresolved:
        found["unresolved"] = (
            f"{one.unresolved} refunds without a clear answer from the payment provider"
            if one.unresolved > 1
            else "A refund without a clear answer from the payment provider"
        )
    return found


def check(conn: psycopg.Connection, settings: Settings) -> None:
    """Open what is new, close what has ended, for all brands."""
    conn.execute(f"set local statement_timeout = '{QUERY_SECONDS}s'")
    now = datetime.now(UTC)
    open_now = [
        (one.tenant, kind, detail)
        for one in numbers(conn, sorted(TENANTS))
        for kind, detail in problems(one, settings, now).items()
    ]
    for problem in open_now:
        # The index allows one open alert for each problem. A second one is ignored
        conn.execute(
            "insert into alerts (tenant, kind, detail) values (%s, %s, %s)"
            " on conflict (tenant, kind) where closed_at is null do nothing",
            problem,
        )
    conn.execute(
        "update alerts set closed_at = now() where closed_at is null"
        " and (tenant, kind) not in"
        " (select * from unnest(%s::text[], %s::text[]))",
        [[tenant for tenant, _, _ in open_now], [kind for _, kind, _ in open_now]],
    )


def list_alerts(conn: psycopg.Connection, tenants: Collection[str]) -> list[Alert]:
    """The open ones first, then those that ended lately. Within them, the newest first."""
    columns = ", ".join(Alert.__dataclass_fields__)
    with conn.cursor(row_factory=class_row(Alert)) as cursor:
        return cursor.execute(
            f"select {columns} from alerts where tenant = any(%s)"
            " and (closed_at is null or closed_at > now() - make_interval(hours => %s))"
            " order by closed_at desc nulls first, opened_at desc, id desc",
            [list(tenants), HOURS],
        ).fetchall()
