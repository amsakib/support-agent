"""How each brand is doing: cost, speed, failures, and refunds that wait for a person.

It only reads what the other parts have saved anyway. Messages count when they arrived in
the last 24 hours, and everything about them counts with them. Refunds that wait count
however old they are.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import psycopg
from psycopg.rows import dict_row

HOURS = 24


@dataclass(frozen=True)
class Numbers:
    tenant: str
    messages: int = 0
    # The first reply. Empty when no message has one yet
    median_ms: int | None = None
    p95_ms: int | None = None
    cost_usd: float = 0
    timeouts: int = 0  # calls that we may pay for without knowing how much
    fallback: int = 0  # messages for which the main model was not enough
    no_answer: int = 0  # messages that code gave to a person, without a usable answer
    refused_calls: int = 0  # tool calls with impossible arguments
    to_approve: int = 0
    oldest_request: datetime | None = None
    unresolved: int = 0

    @property
    def cost_per_message(self) -> float:
        return self.cost_usd / self.messages if self.messages else 0

    @property
    def fallback_percent(self) -> float:
        return 100 * self.fallback / self.messages if self.messages else 0


RECENT = "events.tenant = any(%(tenants)s) and events.received_at > now() - %(age)s::interval"

# Each gives some of the fields above, one row for each brand that has any
QUERIES = (
    (
        "select tenant, count(*) as messages,"
        " percentile_disc(0.5) within group (order by latency_ms) as median_ms,"
        " percentile_disc(0.95) within group (order by latency_ms) as p95_ms"
        f" from events where {RECENT} group by tenant"
    ),
    (
        "select events.tenant, coalesce(sum(cost_usd), 0)::float as cost_usd,"
        " count(*) filter (where outcome = 'timeout') as timeouts,"
        " count(distinct run_event) filter (where is_fallback) as fallback"
        " from model_calls join events on events.id = run_event"
        f" where {RECENT} group by events.tenant"
    ),
    # `why` is there only when code decided. A person that the customer or the model
    # asked for is no failure
    (
        "select events.tenant, count(distinct events.id) as no_answer"
        " from audit_log join events on events.id = audit_log.event"
        " where decision = 'handed_over' and inputs ->> 'why' is not null"
        f" and {RECENT} group by events.tenant"
    ),
    (
        "select events.tenant, count(*) as refused_calls"
        " from tool_results join events on events.id = run_event"
        f" where result ->> 'result' = 'invalid' and {RECENT} group by events.tenant"
    ),
    (
        "select refunds.tenant,"
        " count(*) filter (where refunds.state = 'needs_approval') as to_approve,"
        " min(received_at) filter (where refunds.state = 'needs_approval')"
        "  as oldest_request,"
        " count(*) filter (where refunds.state = 'unresolved') as unresolved"
        " from refunds join events on events.id = requested_by_event"
        " where refunds.tenant = any(%(tenants)s) group by refunds.tenant"
    ),
)


def numbers(conn: psycopg.Connection, tenants: Collection[str]) -> list[Numbers]:
    """One for each of these brands, also for one where nothing happened."""
    found: dict[str, dict[str, Any]] = {name: {"tenant": name} for name in tenants}
    values = {"tenants": list(tenants), "age": f"{HOURS} hours"}
    with conn.cursor(row_factory=dict_row) as cursor:
        for query in QUERIES:
            for row in cursor.execute(query, values):
                found[row["tenant"]] |= row
    return [Numbers(**fields) for fields in found.values()]


def worker_is_alive(conn: psycopg.Connection, silent_seconds: float) -> bool:
    row = conn.execute(
        "select 1 from worker_status where seen_at > now() - make_interval(secs => %s)",
        [silent_seconds],
    ).fetchone()
    return row is not None
