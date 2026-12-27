"""One customer of one brand on one page: the chat, the order, the policy, the decision,
and who decided what.

It only reads. The buttons are in approvals.py and handovers.py, and whether a decision
is allowed is decided in refunds/states.py. So nothing here can pay a refund twice.
"""

from dataclasses import dataclass
from itertools import pairwise
from typing import Any

import psycopg
from fastapi import APIRouter, Request, Response
from fastapi.responses import RedirectResponse

from support_agent import audit
from support_agent.config import AUTOMATIC_REFUND_LIMIT_BDT
from support_agent.db.pool import limit_to_brand
from support_agent.messages.handovers import Handover, handovers_of
from support_agent.messages.intake import StoredEvent, find_event, messages_of
from support_agent.orders.cleaning import Order
from support_agent.orders.store import Customer, find_orders
from support_agent.policies.rules import Policy
from support_agent.policies.store import get_policy
from support_agent.refunds.states import Refund, State, get_refund
from support_agent.staff.auth import LoggedIn, Staff
from support_agent.staff.history import Answer, Entry, answers, refund_history
from support_agent.staff.pages import HOLDS, page
from support_agent.staff.queue import open_needs

# "Paid" only when the provider has confirmed it
STATE_TEXTS = {
    State.NEEDS_APPROVAL: "Waiting for approval",
    State.APPROVED: "Approved, sending",
    State.SENDING: "Approved, sending",
    State.PAID: "Paid",
    State.REJECTED: "Rejected",
    State.UNRESOLVED: "Payment not confirmed",
    State.SETTLED: "Settled by hand",
}
REASONS = {
    "cancelled": "The order was cancelled.",
    "damaged": "The customer reports damage, which is not verified. The policy asks for"
    " a photo.",
    "changed_mind": "The customer changed their mind. Our data has no delivery date,"
    " so check the time limit for returns.",
    "not_received": "The customer says it did not arrive.",
    "other": "The customer asks for a refund. The agent found no clear reason.",
}
OUT_OF_ORDER = (
    "Messages arrived in the wrong order. Check that the customer still wants this."
)
ACTIONS = {
    "request_refund": "Refund",
    "cancel_order": "Cancellation",
    "change_address": "Address change",
}

# We can only answer a message. So a decision reaches the customer through a person
TELL_THEM = "The customer has not been told. Write to them in your own channel."

# What the page says after a form. The address only names one of these
DONE = {
    "approved": "Approved. It shows as paid when the payment provider confirms. "
    + TELL_THEM,
    "rejected": "Rejected. No money is sent. " + TELL_THEM,
    "reopened": "Open again. It waits for a decision.",
    "recheck": "The provider is asked first. Money is sent only if it has no payment.",
    "settled": "Marked as settled by hand. No money was sent.",
    "answered": "Marked as answered.",
}

router = APIRouter()


@dataclass(frozen=True)
class Line:
    """One message in the chat, with what we did about it."""

    event: StoredEvent
    out_of_order: bool  # it arrived before a message that was written earlier
    answers: list[Answer]
    with_next: bool  # the reply is the same as that of the message below
    handover: Handover | None

    @property
    def did(self) -> str:
        return what_we_did(self.event.actions)


@dataclass(frozen=True)
class Case:
    """One order that somebody must look at, or has looked at."""

    order: Order
    holds: list[str]
    refund: Refund | None
    policy: Policy | None
    quotes: list[str]
    why: list[str]  # why a person decides about the refund
    problem: str  # why the payment is not confirmed
    note: str  # what the person wrote when they rejected or settled it
    history: list[Entry]
    is_open: bool
    asked_by: int  # the message behind it. IDs count in order of arrival


@router.get("/conversations/{event_id}")
def conversation(
    request: Request,
    staff: LoggedIn,
    event_id: int,
    done: str = "",
    live: bool = False,
) -> Response:
    """With `live` only the parts that change, for static/staff.js. The same login and
    the same brands."""
    return show(request, staff, event_id, notice=DONE.get(done, ""), live=live)


def back(event_id: int, done: str) -> Response:
    """After a change, load the page again: reloading then repeats no form."""
    return RedirectResponse(f"/conversations/{event_id}?done={done}", 303)


def not_found(request: Request, staff: Staff, what: str) -> Response:
    """The same answer for "another brand" and "does not exist"."""
    message = f"{what} not found."
    return page(request, "message.html", 404, staff=staff, message=message)


def show(
    request: Request,
    staff: Staff,
    event_id: int,
    status: int = 200,
    message: str = "",
    notice: str = "",
    live: bool = False,
) -> Response:
    """The page as it is now. `message` says why a form changed nothing."""
    with request.app.state.pool.connection() as conn:
        event = find_event(conn, event_id, tenants=staff.tenants)
        if event is None:
            return not_found(request, staff, "Conversation")
        values = read_conversation(conn, event)
        needs = len(open_needs(conn, staff.tenants))
    return page(
        request,
        "conversation_live.html" if live else "conversation.html",
        status,
        address=f"/conversations/{event_id}",  # also after a form that was refused
        staff=staff,
        needs=needs,
        message=message,
        notice=notice,
        state_texts=STATE_TEXTS,
        **values,
    )


def read_conversation(conn: psycopg.Connection, event: StoredEvent) -> dict[str, Any]:
    """The brand was checked when the message was found. From here on everything
    belongs to its brand and its phone number."""
    limit_to_brand(conn, event.tenant)
    customer = Customer(event.tenant, event.phone)
    events = messages_of(conn, event.tenant, event.phone)
    answered = answers(conn, [one.id for one in events])
    handovers = handovers_of(conn, [one.id for one in events])
    orders = find_orders(conn, customer)
    cases = _cases(conn, orders, events, answered, handovers)
    shown = {case.order.order_id for case in cases}
    policy, quotes = None, []
    if not cases:
        policy, quotes = _policy_for(conn, _last_answered(events), answered)
    return {
        "event": event,
        "customer": customer,
        "lines": chat_lines(events, answered, handovers),
        "waiting": [one for one in handovers if one.state == "open"],
        "cases": cases,
        "other_orders": [order for order in orders if order.order_id not in shown],
        "policy": policy,
        "quotes": quotes,
        # Approving needs the same number: see refunds/states.py
        "seen_messages": len(events),
    }


def what_we_did(actions: list[dict[str, Any]] | None) -> str:
    done = []
    for action in actions or []:
        if action["type"] == "handover_to_human":
            done.append("Handed over to a person")
            continue
        result = action["result"].replace("_", " ")
        order = f" {action['order_id']}" if "order_id" in action else ""
        done.append(f"{ACTIONS[action['type']]}{order}: {result}")
    return ". ".join(done) or "Answered, no action"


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
    if order.status in ("placed", "packed", "shipped"):
        # A refund request does not cancel. Only `cancel_order` does both
        why.append(
            "The order is not cancelled. The customer could get the money and still"
            " receive the item."
        )
    return why + [HOLDS[hold] for hold in sorted(order.holds)]


def chat_lines(
    events: list[StoredEvent],
    answered: dict[int, list[Answer]],
    handovers: list[Handover],
) -> list[Line]:
    tickets = {handover.event: handover for handover in handovers}
    last = {event.id: one[-1].id for event in events if (one := answered.get(event.id))}
    with_next = {
        this.id
        for this, following in pairwise(events)
        if this.id in last and last[this.id] == last.get(following.id)
    }
    lines, newest = [], 0
    for event in events:
        lines.append(
            Line(
                event,
                event.id < newest,
                answered.get(event.id, []),
                event.id in with_next,
                tickets.get(event.id),
            )
        )
        newest = max(newest, event.id)
    return lines


def _cases(
    conn: psycopg.Connection,
    orders: list[Order],
    events: list[StoredEvent],
    answered: dict[int, list[Answer]],
    handovers: list[Handover],
) -> list[Case]:
    """The open ones first, the longest wait at the top."""
    by_id = {event.id: event for event in events}
    cases = []
    for order in orders:
        refund = get_refund(conn, order)
        waiting = [
            by_id[one.event]
            for one in handovers
            if one.state == "open" and one.order_id == order.order_id
        ]
        if refund is not None:
            asked = by_id[refund.requested_by_event]
            policy, quotes = _policy_for(conn, asked, answered, refund.policy_version)
        elif waiting:
            asked = waiting[0]
            policy, quotes = _policy_for(conn, asked, answered)
        else:
            continue
        cases.append(_case(conn, order, refund, asked, events, waiting, policy, quotes))
    return sorted(cases, key=lambda case: (not case.is_open, case.asked_by))


def _case(
    conn: psycopg.Connection,
    order: Order,
    refund: Refund | None,
    asked: StoredEvent,
    events: list[StoredEvent],
    waiting: list[StoredEvent],
    policy: Policy | None,
    quotes: list[str],
) -> Case:
    why: list[str] = []
    problem = note = ""
    history: list[Entry] = []
    if refund is not None:
        why = why_a_person(refund, order)
        if any(_overtook(event, asked) for event in events):
            why.append(OUT_OF_ORDER)
        history = refund_history(conn, refund)
        inputs = audit.last_inputs(conn, refund.id)
        if refund.state == State.UNRESOLVED:
            problem = inputs.get("why", "unknown")
        if refund.state in (State.REJECTED, State.SETTLED):
            note = inputs.get("reason") or inputs.get("note") or ""
    undecided = refund is not None and refund.state in (
        State.NEEDS_APPROVAL,
        State.UNRESOLVED,
    )
    return Case(
        order=order,
        holds=[HOLDS[hold] for hold in sorted(order.holds)],
        refund=refund,
        policy=policy,
        quotes=quotes,
        why=why,
        problem=problem,
        note=note,
        history=history,
        is_open=undecided or bool(waiting),
        asked_by=asked.id,
    )


def _overtook(message: StoredEvent, asked: StoredEvent) -> bool:
    """Written after the request, but here before it. IDs count in order of arrival."""
    return message.seq > asked.seq and message.id < asked.id


def _last_answered(events: list[StoredEvent]) -> StoredEvent | None:
    known = [event for event in events if event.policy_version is not None]
    return known[-1] if known else None


def _policy_for(
    conn: psycopg.Connection,
    event: StoredEvent | None,
    answered: dict[int, list[Answer]],
    version: int | None = None,
) -> tuple[Policy | None, list[str]]:
    """The version that was used for this message, and the lines the model quoted from
    it. Only lines that are really in it: the model may have written anything."""
    if event is None:
        return None, []
    version = version or event.policy_version
    if version is None:
        return None, []  # nobody has worked on this message yet
    policy = get_policy(conn, event.tenant, version)
    quoted = [
        quote.strip().removeprefix("-").strip()
        for answer in answered.get(event.id, [])
        for quote in answer.quotes
    ]
    return policy, [
        quote for quote in dict.fromkeys(quoted) if quote and quote in policy.body
    ]
