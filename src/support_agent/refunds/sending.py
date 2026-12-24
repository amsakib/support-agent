"""Sending one approved refund to the payment provider.

    claim            transaction 1
    ask the provider, if an earlier attempt may have paid
    save `sending`   transaction 2
    call the provider
    save the outcome transaction 3

No transaction is open during a call. The process may die between any two lines:
the lease ends, another worker claims the refund, and the saved attempts tell it
whether it must ask before it sends.
"""

import logging
from dataclasses import dataclass, replace
from datetime import datetime

import psycopg
from psycopg.rows import class_row
from psycopg_pool import ConnectionPool

from support_agent import audit
from support_agent.config import Settings
from support_agent.refunds.payments import (
    Attempt,
    CheckFailed,
    Outcome,
    PaymentClient,
    ProviderRefund,
)
from support_agent.refunds.states import State

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 8


@dataclass(frozen=True)
class Claim:
    """One refund that this worker owns until `lease_until`.

    `lease_until` is also the proof of ownership. Somebody else can claim the refund
    only after that time, and then writes a later one. So as long as the row still
    has our value, nobody took over. It works like a row version in EF Core.
    """

    refund_id: int
    tenant: str
    order_id: str
    amount_bdt: int
    policy_version: int
    attempts: int
    lease_until: datetime
    may_have_paid: bool

    def __str__(self) -> str:
        return f"refund {self.refund_id} ({self.tenant} {self.order_id})"


def send_one(pool: ConnectionPool, client: PaymentClient, settings: Settings) -> bool:
    """Take one due refund a step further. False when nothing is due."""
    with pool.connection() as conn:
        claim = claim_due(conn, settings.refund_lease_seconds)
    if claim is None:
        return False

    if claim.may_have_paid:
        try:
            found = client.find(claim.tenant, claim.order_id)
        except CheckFailed as error:
            # Not knowing is no reason to send. It counts as an attempt, so that a
            # refund cannot stay here for ever without a human seeing it.
            log.warning("%s: check failed, %s", claim, error)
            if claim.attempts < MAX_ATTEMPTS:
                with pool.connection() as conn:
                    _try_later(conn, claim, claim.attempts + 1, settings)
                return True
            found = []
        if found:
            with pool.connection() as conn:
                _settle_from_provider(conn, claim, found)
            return True

    # Here and not after the last call: a last call without an answer may have paid,
    # and the check above has just looked for that.
    if claim.attempts >= MAX_ATTEMPTS:
        with pool.connection() as conn:
            _close(conn, claim, State.UNRESOLVED, f"{claim.attempts} attempts")
        return True

    with pool.connection() as conn:
        started = _start_attempt(conn, claim, settings.refund_lease_seconds)
    if started is None:
        log.warning("%s: lease lost before sending", claim)
        return True
    claim, attempt_id = started

    log.info("%s: sending, attempt %s", claim, claim.attempts)
    attempt = client.send(claim.tenant, claim.order_id, claim.amount_bdt)
    log.info("%s: answer %s", claim, attempt.outcome)

    with pool.connection() as conn:
        _save_outcome(conn, claim, attempt_id, attempt, settings)
    return True


def claim_due(conn: psycopg.Connection, lease_seconds: float) -> Claim | None:
    """Take the refund that has waited longest. SKIP LOCKED: two workers asking at
    once get two different refunds and do not wait for each other."""
    with conn.cursor(row_factory=class_row(Claim)) as cursor:
        return cursor.execute(
            "update refunds set lease_until = now() + make_interval(secs => %s)"
            " where id = ("
            "  select id from refunds"
            "  where state in ('approved', 'sending') and next_try_at <= now()"
            "  and (lease_until is null or lease_until <= now())"
            "  order by next_try_at, id limit 1 for update skip locked)"
            " returning id as refund_id, tenant, order_id, amount_bdt,"
            " policy_version, attempts, lease_until,"
            # `started`: the worker died before it could save the answer.
            # `conflict`: the provider has something for this order.
            " exists (select from refund_attempts a where a.refund_id = refunds.id"
            "  and a.outcome in ('started', 'unknown', 'conflict')) as may_have_paid",
            [lease_seconds],
        ).fetchone()


def wait_after(attempts: int, settings: Settings) -> float:
    """Seconds until the next try: 1, 2, 4, 8, 16, 30, 30."""
    doubled = settings.refund_first_wait_seconds * 2 ** (attempts - 1)
    return min(doubled, settings.refund_longest_wait_seconds)


# Every function below changes a refund only while `lease_until` is still ours.


def _start_attempt(
    conn: psycopg.Connection, claim: Claim, lease_seconds: float
) -> tuple[Claim, int] | None:
    """Write down that we are about to call. After a crash this row is the only sign
    that money may have moved. The lease starts again, so the call gets all of it."""
    row = conn.execute(
        "update refunds set state = 'sending', attempts = attempts + 1,"
        " lease_until = now() + make_interval(secs => %s)"
        " where id = %s and lease_until = %s returning lease_until, attempts",
        [lease_seconds, claim.refund_id, claim.lease_until],
    ).fetchone()
    if row is None:
        return None
    lease_until, attempts = row
    [attempt_id] = conn.execute(
        "insert into refund_attempts (refund_id, started_at, outcome)"
        " values (%s, now(), 'started') returning id",
        [claim.refund_id],
    ).fetchone()
    return replace(claim, lease_until=lease_until, attempts=attempts), attempt_id


def _save_outcome(
    conn: psycopg.Connection,
    claim: Claim,
    attempt_id: int,
    attempt: Attempt,
    settings: Settings,
) -> None:
    match attempt.outcome:
        case Outcome.PAID:
            ours = _close(conn, claim, State.PAID, "answer", attempt.provider_refund_id)
        case Outcome.CONFLICT | Outcome.BAD_REQUEST:
            ours = _close(conn, claim, State.UNRESOLVED, attempt.outcome)
        case Outcome.RATE_LIMITED | Outcome.FAILED | Outcome.UNKNOWN:
            ours = _try_later(conn, claim, claim.attempts, settings)
    if ours:
        conn.execute(
            "update refund_attempts set outcome = %s, finished_at = now()"
            " where id = %s",
            [attempt.outcome, attempt_id],
        )


def _settle_from_provider(
    conn: psycopg.Connection, claim: Claim, found: list[ProviderRefund]
) -> None:
    if len(found) == 1 and found[0].amount_bdt == claim.amount_bdt:
        _close(conn, claim, State.PAID, "found at provider", found[0].refund_id)
    else:
        amounts = ", ".join(str(refund.amount_bdt) for refund in found)
        _close(conn, claim, State.UNRESOLVED, f"provider has BDT {amounts}")


def _close(
    conn: psycopg.Connection,
    claim: Claim,
    state: State,
    why: str,
    provider_refund_id: str | None = None,
) -> bool:
    """The worker is finished with this refund. False when the lease was lost."""
    changed = conn.execute(
        "update refunds set state = %s, provider_refund_id = %s,"
        " next_try_at = null, lease_until = null"
        " where id = %s and lease_until = %s",
        [state, provider_refund_id, claim.refund_id, claim.lease_until],
    )
    if changed.rowcount == 0:
        log.warning("%s: lease lost, %s not saved", claim, state)
        return False
    audit.record(
        conn,
        tenant=claim.tenant,
        refund_id=claim.refund_id,
        actor_type="worker",
        actor="send_one",
        decision=f"refund_{state}",
        inputs={
            "order_id": claim.order_id,
            "amount_bdt": claim.amount_bdt,
            "why": why,
            "provider_refund_id": provider_refund_id,
        },
        policy_version=claim.policy_version,
    )
    log.info("%s: %s, %s", claim, state, why)
    return True


def _try_later(
    conn: psycopg.Connection, claim: Claim, attempts: int, settings: Settings
) -> bool:
    """Give the refund back until its next try. False when the lease was lost."""
    changed = conn.execute(
        "update refunds set attempts = %s, lease_until = null,"
        " next_try_at = now() + make_interval(secs => %s)"
        " where id = %s and lease_until = %s",
        [attempts, wait_after(attempts, settings), claim.refund_id, claim.lease_until],
    )
    if changed.rowcount == 0:
        log.warning("%s: lease lost, nothing saved", claim)
    return changed.rowcount == 1
