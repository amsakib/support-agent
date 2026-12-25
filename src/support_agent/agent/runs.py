"""One run per customer at a time.

A run handles one event, together with the messages that waited for it. While it
works it holds a lease on the customer's row. No transaction stays open while the
model is thinking, so the lease does what a lock would do: every step renews it, and
every change checks it.

If a process dies, its lease ends and another one continues the same run.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import psycopg
from psycopg_pool import ConnectionPool

from support_agent.config import Settings
from support_agent.messages.intake import StoredEvent, read_event
from support_agent.messages.ordering import has_gap, is_late
from support_agent.orders.store import Customer
from support_agent.policies.rules import Policy
from support_agent.policies.store import get_policy, policy_at

POLL_SECONDS = 0.2

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RunContext:
    """What a run knows and the model cannot change."""

    run_event: int  # the event this run belongs to
    tenant: str  # from the event, never from the model
    phone: str = field(repr=False)
    policy: Policy = field(repr=False)  # fixed when the run starts
    has_gap: bool  # an earlier message is missing: actions wait
    is_late: bool  # a later message was answered: changes go to a human
    owner: UUID  # this attempt. Another one that takes over has its own
    attempt: int  # 1 for the first
    # This attempt's own clock, for its time limit. Another process cannot read it
    started: float = field(default_factory=time.monotonic)

    @property
    def customer(self) -> Customer:
        return Customer(self.tenant, self.phone)


class LeaseLost(Exception):
    """Another attempt has taken over this run. Stop, and change nothing."""

    def __init__(self, ctx: RunContext) -> None:
        super().__init__(f"event {ctx.run_event}")


def take_lease(
    conn: psycopg.Connection, event: StoredEvent, lease_seconds: float
) -> RunContext | None:
    """Start the run of this event, or continue it when its last owner is gone. None
    when there is nothing to do now: somebody works on it, it is finished, or another
    run of this customer is not."""
    who = [event.tenant, event.phone]
    conn.execute(
        "insert into customers (tenant, phone) values (%s, %s) on conflict do nothing",
        who,
    )
    # The lock first. What we read after it cannot change until we commit
    row = conn.execute(
        "select run_event, run_lease_until <= now() from customers"
        " where tenant = %s and phone = %s for update",
        who,
    ).fetchone()
    assert row is not None  # customers are never deleted
    run_event, expired = row
    if run_event is not None and not (run_event == event.id and expired):
        # Also when another event's lease has ended. That run may have done half of
        # its work, so it is finished first: by the worker, or by sending it again
        return None

    event = read_event(conn, event.id)
    if event.state != "received":
        return None  # finished or put on hold while we waited for the lock

    owner = uuid4()
    conn.execute(
        "update customers set run_event = %s, run_owner = %s,"
        " run_lease_until = now() + make_interval(secs => %s)"
        " where tenant = %s and phone = %s",
        [event.id, owner, lease_seconds, *who],
    )
    [attempt] = conn.execute(
        "update events set run_attempts = run_attempts + 1 where id = %s"
        " returning run_attempts",
        [event.id],
    ).fetchone()
    return RunContext(
        run_event=event.id,
        tenant=event.tenant,
        phone=event.phone,
        policy=_policy_of(conn, event),
        has_gap=has_gap(conn, event),
        is_late=is_late(conn, event),
        owner=owner,
        attempt=attempt,
    )


def still_holds(conn: psycopg.Connection, ctx: RunContext) -> bool:
    """Ask this first in every transaction that changes something. It also locks the
    customer's row, so nobody can take over before this transaction ends."""
    row = conn.execute(
        "select 1 from customers where tenant = %s and phone = %s"
        " and run_owner = %s for update",
        [ctx.tenant, ctx.phone, ctx.owner],
    ).fetchone()
    return row is not None


def renew_lease(conn: psycopg.Connection, ctx: RunContext, seconds: float) -> bool:
    """False when somebody else has taken over."""
    changed = conn.execute(
        "update customers set run_lease_until = now() + make_interval(secs => %s)"
        " where tenant = %s and phone = %s and run_owner = %s",
        [seconds, ctx.tenant, ctx.phone, ctx.owner],
    )
    return changed.rowcount == 1


def release_lease(conn: psycopg.Connection, ctx: RunContext) -> bool:
    """The run is finished. Call it in the transaction that saves the reply."""
    changed = conn.execute(
        "update customers set run_event = null, run_owner = null,"
        " run_lease_until = null"
        " where tenant = %s and phone = %s and run_owner = %s",
        [ctx.tenant, ctx.phone, ctx.owner],
    )
    return changed.rowcount == 1


def answer(
    pool: ConnectionPool,
    event_id: int,
    run: Callable[[RunContext], None],
    settings: Settings,
) -> StoredEvent:
    """Get this event a reply: run it, or wait for whoever is running it.

    `run` saves the reply and releases the lease. At the time limit the event comes
    back without a reply, and the worker finishes it."""
    end = time.monotonic() + settings.webhook_limit_seconds
    while True:
        with pool.connection() as conn:
            event = read_event(conn, event_id)
            if event.reply is not None:
                return event
            ctx = take_lease(conn, event, settings.run_lease_seconds)
        if ctx is not None:
            try:
                run(ctx)
            except LeaseLost as error:
                # Too slow. The one who took over saves the reply, so wait for it
                log.warning("lease lost: %s", error)
        elif time.monotonic() >= end:
            return event
        else:
            time.sleep(POLL_SECONDS)


def continue_one(
    pool: ConnectionPool, run: Callable[[RunContext], None], settings: Settings
) -> bool:
    """For the worker: finish one message that nobody is working on any more. False
    when there is none."""
    with pool.connection() as conn:
        event_id = _abandoned(conn, settings.run_lease_seconds)
        if event_id is None:
            return False
        event = read_event(conn, event_id)
        ctx = take_lease(conn, event, settings.run_lease_seconds)
    if ctx is None:
        return True  # somebody was faster
    log.info("event %s: continued, attempt %s", event_id, ctx.attempt)
    try:
        run(ctx)
    except LeaseLost as error:
        log.warning("lease lost: %s", error)
    except Exception:
        # The other customers must not wait for this one. Its lease ends, then it is
        # tried again, a few times
        log.exception("event %s: failed", event_id)
    return True


def _abandoned(conn: psycopg.Connection, lease_seconds: float) -> int | None:
    """A run whose lease has ended, or else a message that never got a run. The second
    kind must be older than a lease, because the API may be about to start it."""
    row = conn.execute(
        "select run_event from customers where run_lease_until <= now()"
        " order by run_lease_until limit 1"
    ).fetchone()
    if row is None:
        row = conn.execute(
            "select events.id from events left join customers using (tenant, phone)"
            " where state = 'received' and run_event is null"
            " and received_at <= now() - make_interval(secs => %s)"
            " order by seq, events.id limit 1",
            [lease_seconds],
        ).fetchone()
    return row[0] if row else None


def _policy_of(conn: psycopg.Connection, event: StoredEvent) -> Policy:
    """The version from the first start of this run. A version that is added during a
    crash, even with an earlier date, does not change a run that has begun."""
    if event.policy_version is not None:
        return get_policy(conn, event.tenant, event.policy_version)
    policy = policy_at(conn, event.tenant, event.sent_at)
    assert policy is not None  # the webhook refuses such an event
    conn.execute(
        "update events set policy_version = %s where id = %s",
        [policy.version, event.id],
    )
    return policy
