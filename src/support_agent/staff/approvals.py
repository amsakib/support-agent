"""The page where a person decides about refunds.

It shows what is known and calls refunds/states.py. Whether a decision is allowed is
decided there, so nothing on this page can pay a refund twice.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

import psycopg
from fastapi import APIRouter, Form, Request, Response
from fastapi.responses import RedirectResponse
from psycopg.rows import class_row

from support_agent import audit
from support_agent.agent.order_choice import mentioned_order_ids
from support_agent.config import AUTOMATIC_REFUND_LIMIT_BDT
from support_agent.db.pool import limit_to_brand
from support_agent.messages.intake import StoredEvent, read_event
from support_agent.orders.cleaning import Order
from support_agent.orders.store import Customer, find_order
from support_agent.policies.store import get_policy
from support_agent.refunds import states
from support_agent.refunds.states import Decision, Refund, Result, State
from support_agent.staff.auth import LoggedIn, Staff
from support_agent.staff.pages import HOLDS, local_time, page

DECIDED = [State.APPROVED, State.SENDING, State.PAID, State.REJECTED, State.SETTLED]
DECIDED_SHOWN = 20
MAX_COUNT = 2**31 - 1  # more than any customer writes, and Postgres can compare it

# "Paid" only when the provider has confirmed it
STATE_TEXTS = {
    State.NEEDS_APPROVAL: "Waiting for approval",
    State.APPROVED: "Approved, sending",
    State.SENDING: "Approved, sending",
    State.PAID: "Paid",
    State.REJECTED: "Rejected",
    State.UNRESOLVED: "Unresolved",
    State.SETTLED: "Settled by hand",
}
REASONS = {
    "cancelled": "The order was cancelled.",
    "damaged": "Damaged item. The policy asks for a photo.",
    "changed_mind": "The customer changed their mind. Our data has no delivery date,"
    " so check the time limit for returns.",
    "not_received": "The customer says it did not arrive.",
    "other": "The customer asks for a refund. The agent found no clear reason.",
}

OUT_OF_ORDER = (
    "Messages arrived in the wrong order. Check that the customer still wants this."
)

type Note = Annotated[str, Form(max_length=1000)]

router = APIRouter()


@dataclass(frozen=True)
class Attempt:
    started_at: datetime
    finished_at: datetime | None
    outcome: str


@dataclass(frozen=True)
class Card:
    """One refund with everything a person needs to decide."""

    refund: Refund
    order: Order
    messages: list[StoredEvent]  # what the customer claims
    why: list[str]
    policy: str
    attempts: list[Attempt]
    problem: str | None  # why it is unresolved
    seen_messages: int  # all of this customer's. Approving needs the same number


@router.get("/approvals")
def approvals(request: Request, staff: LoggedIn) -> Response:
    return _show(request, staff)


@router.post("/refunds/{refund_id}/approve")
def approve(
    request: Request,
    staff: LoggedIn,
    refund_id: int,
    photo: Annotated[bool, Form()] = False,
    seen_messages: Annotated[int, Form(ge=0, le=MAX_COUNT)] = 0,
) -> Response:
    with request.app.state.pool.connection() as conn:
        decision = states.approve(
            conn,
            refund_id,
            by=staff.name,
            tenants=staff.tenants,
            photo_confirmed=photo,
            seen_messages=seen_messages,
        )
    return _answer(request, staff, decision)


@router.post("/refunds/{refund_id}/reject")
def reject(
    request: Request, staff: LoggedIn, refund_id: int, note: Note = ""
) -> Response:
    with request.app.state.pool.connection() as conn:
        decision = states.reject(
            conn, refund_id, by=staff.name, tenants=staff.tenants, reason=note
        )
    return _answer(request, staff, decision)


@router.post("/refunds/{refund_id}/reopen")
def reopen(request: Request, staff: LoggedIn, refund_id: int) -> Response:
    with request.app.state.pool.connection() as conn:
        decision = states.reopen(conn, refund_id, by=staff.name, tenants=staff.tenants)
    return _answer(request, staff, decision)


@router.post("/refunds/{refund_id}/recheck")
def recheck(request: Request, staff: LoggedIn, refund_id: int) -> Response:
    with request.app.state.pool.connection() as conn:
        decision = states.recheck(conn, refund_id, by=staff.name, tenants=staff.tenants)
    return _answer(request, staff, decision)


@router.post("/refunds/{refund_id}/settle")
def settle(
    request: Request, staff: LoggedIn, refund_id: int, note: Note = ""
) -> Response:
    with request.app.state.pool.connection() as conn:
        decision = states.settle(
            conn, refund_id, by=staff.name, tenants=staff.tenants, note=note
        )
    return _answer(request, staff, decision)


def _answer(request: Request, staff: Staff, decision: Decision) -> Response:
    """After a change, load the page again: reloading then repeats no form. Otherwise
    show the page as it is now, and say why nothing was changed."""
    match decision.result:
        case Result.DONE:
            return RedirectResponse("/approvals", 303)
        case Result.NOT_FOUND:
            return _show(request, staff, 404, "Refund not found.")
        case Result.NEW_MESSAGE:
            message = (
                "Nothing was approved. The customer wrote again. Read the new message,"
                " then decide."
            )
            return _show(request, staff, 409, message)
        case Result.PHOTO_REQUIRED:
            message = "Nothing was changed. Tick that you have seen the photo first."
            return _show(request, staff, 400, message)
        case Result.NOTE_REQUIRED:
            message = "Nothing was changed. Write the reason or note first."
            return _show(request, staff, 400, message)
        case Result.WRONG_STATE:
            assert decision.refund is not None
            return _show(request, staff, 409, _who_was_first(decision.refund))


def _who_was_first(refund: Refund) -> str:
    now = STATE_TEXTS[State(refund.state)]
    message = f"Nothing was changed. {refund.order_id} is now: {now}."
    if refund.decided_by and refund.decided_at:
        did = {State.REJECTED: "rejected", State.SETTLED: "settled"}
        verb = did.get(State(refund.state), "approved")
        when = local_time(refund.decided_at)
        message += f" Already {verb} by {refund.decided_by} at {when}."
    return message


def _show(
    request: Request, staff: Staff, status: int = 200, message: str = ""
) -> Response:
    with request.app.state.pool.connection() as conn:

        def cards(state: State) -> list[Card]:
            found = states.list_refunds(conn, [state], tenants=staff.tenants)
            return [_card(conn, refund) for refund in found]

        waiting, unresolved = cards(State.NEEDS_APPROVAL), cards(State.UNRESOLVED)
        decided = [
            (refund, _note(conn, refund))
            for refund in states.list_refunds(
                conn, DECIDED, tenants=staff.tenants, latest=DECIDED_SHOWN
            )
        ]
    return page(
        request,
        "approvals.html",
        status,
        staff=staff,
        message=message,
        waiting=waiting,
        unresolved=unresolved,
        decided=decided,
        state_texts=STATE_TEXTS,
    )


def _card(conn: psycopg.Connection, refund: Refund) -> Card:
    """The brand was checked when the refund was found. The phone comes from the
    message that asked for it."""
    asked = read_event(conn, refund.requested_by_event)
    limit_to_brand(conn, refund.tenant)
    order = find_order(conn, Customer(refund.tenant, asked.phone), refund.order_id)
    assert order is not None  # orders are never deleted
    problem = None
    if refund.state == State.UNRESOLVED:
        problem = audit.last_inputs(conn, refund.id).get("why", "unknown")
    everything = _messages_of(conn, order)
    messages = _messages_about(conn, order, asked, everything)
    why = why_a_person(refund, order)
    if any(_overtook(message, asked) for message in messages):
        why.append(OUT_OF_ORDER)
    return Card(
        refund,
        order,
        messages,
        why,
        get_policy(conn, refund.tenant, refund.policy_version).body,
        _attempts(conn, refund),
        problem,
        len(everything),
    )


def why_a_person(refund: Refund, order: Order) -> list[str]:
    why = [REASONS[refund.reason]]
    if refund.amount_bdt > AUTOMATIC_REFUND_LIMIT_BDT:
        why.append(f"Above BDT {AUTOMATIC_REFUND_LIMIT_BDT:,}.")
    if order.payment == "COD":
        why.append("Paid in cash on delivery, so it cannot go back the same way.")
    if order.status == "cancelled" and refund.reason != "cancelled":
        why.append(
            "The order is already cancelled. Check that it was not refunded before."
        )
    return why + [HOLDS[hold] for hold in sorted(order.holds)]


def _overtook(message: StoredEvent, asked: StoredEvent) -> bool:
    """Written after the request, but here before it. IDs count in order of arrival."""
    return message.seq > asked.seq and message.id < asked.id


def _messages_of(conn: psycopg.Connection, order: Order) -> list[StoredEvent]:
    """Everything this customer has written to this brand, in their order."""
    columns = ", ".join(StoredEvent.__dataclass_fields__)
    with conn.cursor(row_factory=class_row(StoredEvent)) as cursor:
        return cursor.execute(
            f"select {columns} from events where tenant = %s and phone = %s"
            " order by seq, id",
            [order.tenant, order.phone],
        ).fetchall()


def _messages_about(
    conn: psycopg.Connection,
    order: Order,
    asked: StoredEvent,
    events: list[StoredEvent],
) -> list[StoredEvent]:
    """The messages about this order. A tool worked on it, or the customer names it. And
    all that arrived after the request, or overtook it: one of them may take it back."""
    rows = conn.execute(
        "select distinct run_event from tool_results"
        " where run_event = any(%s) and result ->> 'order_id' = %s",
        [[event.id for event in events], order.order_id],
    )
    touched = {run_event for (run_event,) in rows}
    return [
        event
        for event in events
        if event.id in touched
        or order.order_id in mentioned_order_ids(event.body)
        or event.id > asked.id
        or _overtook(event, asked)
    ]


def _attempts(conn: psycopg.Connection, refund: Refund) -> list[Attempt]:
    with conn.cursor(row_factory=class_row(Attempt)) as cursor:
        return cursor.execute(
            "select started_at, finished_at, outcome from refund_attempts"
            " where refund_id = %s order by id",
            [refund.id],
        ).fetchall()


def _note(conn: psycopg.Connection, refund: Refund) -> str:
    """What the person wrote when they rejected or settled it."""
    if refund.state not in (State.REJECTED, State.SETTLED):
        return ""
    inputs = audit.last_inputs(conn, refund.id)
    return inputs.get("reason") or inputs.get("note") or ""
