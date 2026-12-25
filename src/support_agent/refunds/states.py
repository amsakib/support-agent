"""Creating a refund, and every change a person can make to it.

Each change is one UPDATE that names the state it starts from. Postgres lets only
one of two simultaneous updates through; the other one finds the row changed,
changes nothing, and reads who was first.

What the worker does (sending, paid, unresolved) is in sending.py.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

import psycopg
from psycopg.rows import class_row

from support_agent import audit
from support_agent.config import AUTOMATIC_REFUND_LIMIT_BDT
from support_agent.orders.cleaning import Order


class State(StrEnum):
    NEEDS_APPROVAL = "needs_approval"
    APPROVED = "approved"
    SENDING = "sending"
    PAID = "paid"
    REJECTED = "rejected"
    UNRESOLVED = "unresolved"
    SETTLED = "settled"  # by a person, outside the system. Final, and we sent nothing


@dataclass(frozen=True)
class Refund:
    id: int
    tenant: str
    order_id: str
    amount_bdt: int
    state: str  # one of State
    reason: str
    photo_required: bool
    photo_confirmed_by: str | None
    policy_version: int
    requested_by_event: int
    decided_by: str | None
    decided_at: datetime | None
    attempts: int
    provider_refund_id: str | None


COLUMNS = ", ".join(Refund.__dataclass_fields__)

# How many messages the customer of a refund has written to this brand
CUSTOMER_MESSAGES = (
    "(select count(*) from events asked join events every using (tenant, phone)"
    " where asked.id = refunds.requested_by_event)"
)


class Result(StrEnum):
    DONE = "done"
    NOT_FOUND = "not_found"  # also when it belongs to a brand this person may not see
    NEW_MESSAGE = "new_message"  # the customer wrote after the page was loaded
    PHOTO_REQUIRED = "photo_required"
    NOTE_REQUIRED = "note_required"
    WRONG_STATE = "wrong_state"  # usually: somebody else was first


@dataclass(frozen=True)
class Decision:
    """What came of it, and the refund as it is now. When somebody else was first,
    the refund says who and when."""

    result: Result
    refund: Refund | None


def create_refund(
    conn: psycopg.Connection,
    order: Order,
    *,
    reason: str,
    event: int,
    policy_version: int,
    automatic: bool,
    photo_required: bool,
) -> Refund:
    """Create the refund of this order, or return the one that exists, unchanged.

    `automatic` is a request. The facts are checked here again, so a caller with a
    bug gets a human instead of a payment.
    """
    if order.total_bdt is None:
        raise ValueError(f"{order.key} has no valid total. Hand it over to a human")

    may_pay = (
        automatic
        and order.total_bdt <= AUTOMATIC_REFUND_LIMIT_BDT
        and not order.holds
        and not photo_required
    )
    state = State.APPROVED if may_pay else State.NEEDS_APPROVAL

    with conn.transaction():
        # If another transaction is inserting the same order right now, this waits
        # for it to end. So the select below always finds a row.
        refund = _one(
            conn,
            "insert into refunds (tenant, order_id, amount_bdt, state, reason,"
            " photo_required, policy_version, requested_by_event, next_try_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s,"
            " case when %s then now() end)"
            f" on conflict (tenant, order_id) do nothing returning {COLUMNS}",
            [
                order.tenant,
                order.order_id,
                order.total_bdt,
                state,
                reason,
                photo_required,
                policy_version,
                event,
                may_pay,
            ],
        )
        if refund is None:
            existing = get_refund(conn, order)
            assert existing is not None  # refunds are never deleted
            return existing

        audit.record(
            conn,
            tenant=refund.tenant,
            event=event,
            refund_id=refund.id,
            actor_type="code",
            actor="create_refund",
            decision=f"refund_{state}",
            inputs={
                "order_id": order.order_id,
                "amount_bdt": order.total_bdt,
                "reason": reason,
                "automatic": automatic,
                "photo_required": photo_required,
                "holds": sorted(order.holds),
            },
            policy_version=policy_version,
        )
        return refund


def get_refund(conn: psycopg.Connection, order: Order) -> Refund | None:
    """Takes the order and not its ID: whoever has the order was allowed to see it."""
    return _one(
        conn,
        f"select {COLUMNS} from refunds where tenant = %s and order_id = %s",
        [order.tenant, order.order_id],
    )


def list_refunds(
    conn: psycopg.Connection,
    states: Collection[State],
    *,
    tenants: Collection[str],
    latest: int | None = None,
) -> list[Refund]:
    """For the staff pages. The oldest first, or the `latest` ones with the newest
    first. A refund without a decision counts from the message that asked for it."""
    since = (
        "coalesce(decided_at,"
        " (select received_at from events where events.id = requested_by_event))"
    )
    with conn.cursor(row_factory=class_row(Refund)) as cursor:
        return cursor.execute(
            f"select {COLUMNS} from refunds"
            " where state = any(%s) and tenant = any(%s)"
            f" order by {since} {'desc' if latest else 'asc'}, id limit %s",
            [list(states), list(tenants), latest],
        ).fetchall()


def approve(
    conn: psycopg.Connection,
    refund_id: int,
    *,
    by: str,
    tenants: Collection[str],
    photo_confirmed: bool,
    seen_messages: int,
) -> Decision:
    """Approve and queue in one update: the row is the worker's job.

    `seen_messages` is how many messages of this customer the person had on the screen.
    With another number now, nothing changes: the new one may say "no refund, please".
    It is a count and not the last ID, because IDs are given out before a transaction
    ends. A message with a lower ID can appear later."""
    with conn.transaction():
        refund = _one(
            conn,
            "update refunds set state = 'approved', decided_by = %(by)s,"
            " decided_at = now(), next_try_at = now(),"
            " photo_confirmed_by = case when photo_required then %(by)s end"
            " where id = %(id)s and tenant = any(%(tenants)s)"
            " and state = 'needs_approval'"
            " and (not photo_required or %(photo_confirmed)s)"
            f" and {CUSTOMER_MESSAGES} = %(seen_messages)s"
            f" returning {COLUMNS}",
            {
                "by": by,
                "id": refund_id,
                "tenants": list(tenants),
                "photo_confirmed": photo_confirmed,
                "seen_messages": seen_messages,
            },
        )
        if refund is None:
            refused = _refused(conn, refund_id, tenants)
            if refused.refund and refused.refund.state == State.NEEDS_APPROVAL:
                # Still waiting, so a new message or the photo has stopped it
                photo_missing = refused.refund.photo_required and not photo_confirmed
                messages = _count_messages(conn, refund_id)
                if messages != seen_messages or not photo_missing:
                    return Decision(Result.NEW_MESSAGE, refused.refund)
                return Decision(Result.PHOTO_REQUIRED, refused.refund)
            return refused
        return _done(
            conn,
            refund,
            by,
            "refund_approved",
            {"photo_confirmed": photo_confirmed, "seen_messages": seen_messages},
        )


def reject(
    conn: psycopg.Connection,
    refund_id: int,
    *,
    by: str,
    tenants: Collection[str],
    reason: str,
) -> Decision:
    """The reason goes to the audit log. `refunds.reason` stays the customer's."""
    reason = reason.strip()
    with conn.transaction():
        refund = _one(
            conn,
            "update refunds set state = 'rejected', decided_by = %s,"
            " decided_at = now()"
            " where id = %s and tenant = any(%s) and state = 'needs_approval'"
            " and %s <> ''"
            f" returning {COLUMNS}",
            [by, refund_id, list(tenants), reason],
        )
        if refund is None:
            refused = _refused(conn, refund_id, tenants)
            if refused.refund and refused.refund.state == State.NEEDS_APPROVAL:
                # Still waiting, so only the reason can have stopped it
                return Decision(Result.NOTE_REQUIRED, refused.refund)
            return refused
        return _done(conn, refund, by, "refund_rejected", {"reason": reason})


def reopen(
    conn: psycopg.Connection, refund_id: int, *, by: str, tenants: Collection[str]
) -> Decision:
    """Undo a rejection. The old decision stays in the audit log."""
    with conn.transaction():
        refund = _one(
            conn,
            "update refunds set state = 'needs_approval', decided_by = null,"
            " decided_at = null"
            " where id = %s and tenant = any(%s) and state = 'rejected'"
            f" returning {COLUMNS}",
            [refund_id, list(tenants)],
        )
        if refund is None:
            return _refused(conn, refund_id, tenants)
        return _done(conn, refund, by, "refund_reopened", {})


def recheck(
    conn: psycopg.Connection, refund_id: int, *, by: str, tenants: Collection[str]
) -> Decision:
    """Let the worker try an unresolved refund again. Its earlier attempts stay in
    `refund_attempts`, so the worker still asks the provider before it sends."""
    with conn.transaction():
        refund = _one(
            conn,
            "update refunds set state = 'sending', attempts = 0,"
            " next_try_at = now(), lease_until = null"
            " where id = %s and tenant = any(%s) and state = 'unresolved'"
            f" returning {COLUMNS}",
            [refund_id, list(tenants)],
        )
        if refund is None:
            return _refused(conn, refund_id, tenants)
        return _done(conn, refund, by, "refund_recheck", {})


def settle(
    conn: psycopg.Connection,
    refund_id: int,
    *,
    by: str,
    tenants: Collection[str],
    note: str,
) -> Decision:
    """A person has sorted it out with the provider. This sends no money and it is
    final: the worker never picks up a settled refund, and the row stays, so this order
    can never get a second one. The note says what was done."""
    with conn.transaction():
        refund = _one(
            conn,
            "update refunds set state = 'settled', decided_by = %(by)s,"
            " decided_at = now()"
            " where id = %(id)s and tenant = any(%(tenants)s)"
            " and state = 'unresolved' and %(note)s <> ''"
            f" returning {COLUMNS}",
            {
                "by": by,
                "id": refund_id,
                "tenants": list(tenants),
                "note": note.strip(),
            },
        )
        if refund is None:
            refused = _refused(conn, refund_id, tenants)
            if refused.refund and refused.refund.state == State.UNRESOLVED:
                # Still unresolved, so only the note can have stopped it
                return Decision(Result.NOTE_REQUIRED, refused.refund)
            return refused
        return _done(conn, refund, by, "refund_settled", {"note": note.strip()})


def _done(
    conn: psycopg.Connection,
    refund: Refund,
    by: str,
    decision: str,
    inputs: dict[str, Any],
) -> Decision:
    audit.record(
        conn,
        tenant=refund.tenant,
        refund_id=refund.id,
        actor_type="approver",
        actor=by,
        decision=decision,
        inputs={"order_id": refund.order_id, "amount_bdt": refund.amount_bdt} | inputs,
        policy_version=refund.policy_version,
    )
    return Decision(Result.DONE, refund)


def _refused(
    conn: psycopg.Connection, refund_id: int, tenants: Collection[str]
) -> Decision:
    """Nothing was changed. Say why, and show the refund as it is now."""
    refund = _one(
        conn,
        f"select {COLUMNS} from refunds where id = %s and tenant = any(%s)",
        [refund_id, list(tenants)],
    )
    if refund is None:
        return Decision(Result.NOT_FOUND, None)
    return Decision(Result.WRONG_STATE, refund)


def _count_messages(conn: psycopg.Connection, refund_id: int) -> int:
    row = conn.execute(
        f"select {CUSTOMER_MESSAGES} from refunds where id = %s", [refund_id]
    ).fetchone()
    assert row is not None  # refunds are never deleted
    return row[0]


def _one(conn: psycopg.Connection, query: str, params: Any) -> Refund | None:
    with conn.cursor(row_factory=class_row(Refund)) as cursor:
        return cursor.execute(query, params).fetchone()
