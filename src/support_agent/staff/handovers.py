"""The page with the messages that wait for a person.

The person answers in the support team's own channel, then closes the ticket here with
a note. We can only answer a webhook call, not start a conversation.
"""

from dataclasses import dataclass
from typing import Annotated

import psycopg
from fastapi import APIRouter, Form, Request, Response
from fastapi.responses import RedirectResponse
from psycopg.rows import class_row

from support_agent.db.pool import limit_to_brand
from support_agent.messages.handovers import Closing, Handover, close, list_handovers
from support_agent.messages.intake import StoredEvent, read_event
from support_agent.orders.cleaning import Order
from support_agent.orders.store import Customer, find_order
from support_agent.staff.auth import LoggedIn, Staff
from support_agent.staff.pages import HOLDS, local_time, page

MESSAGES_SHOWN = 6  # this one and the five before it
CLOSED_SHOWN = 20

router = APIRouter()


@dataclass(frozen=True)
class Ticket:
    handover: Handover
    event: StoredEvent
    messages: list[StoredEvent]  # with our replies and actions, the oldest first
    order: Order | None


@router.get("/handovers")
def handovers(request: Request, staff: LoggedIn) -> Response:
    return _show(request, staff)


@router.post("/handovers/{handover_id}/close")
def close_handover(
    request: Request,
    staff: LoggedIn,
    handover_id: int,
    note: Annotated[str, Form(max_length=1000)] = "",
) -> Response:
    with request.app.state.pool.connection() as conn:
        result, handover = close(
            conn, handover_id, by=staff.name, tenants=staff.tenants, note=note
        )
    match result:
        case Closing.DONE:
            return RedirectResponse("/handovers", 303)
        case Closing.NOT_FOUND:
            return _show(request, staff, 404, "Handover not found.")
        case Closing.NOTE_REQUIRED:
            message = "Nothing was changed. Write what you did first."
            return _show(request, staff, 400, message)
        case Closing.ALREADY_CLOSED:
            assert handover is not None and handover.closed_at is not None
            when = local_time(handover.closed_at)
            message = f"Already closed by {handover.closed_by} at {when}."
            return _show(request, staff, 409, message)


def _show(
    request: Request, staff: Staff, status: int = 200, message: str = ""
) -> Response:
    with request.app.state.pool.connection() as conn:
        waiting = list_handovers(conn, "open", tenants=staff.tenants)
        tickets = [_ticket(conn, handover) for handover in waiting]
        closed = list_handovers(
            conn, "closed", tenants=staff.tenants, latest=CLOSED_SHOWN
        )
    return page(
        request,
        "handovers.html",
        status,
        staff=staff,
        message=message,
        tickets=tickets,
        closed=closed,
        holds=HOLDS,
    )


def _ticket(conn: psycopg.Connection, handover: Handover) -> Ticket:
    event = read_event(conn, handover.event)
    order = None
    if handover.order_id is not None:
        limit_to_brand(conn, handover.tenant)
        order = find_order(
            conn, Customer(handover.tenant, event.phone), handover.order_id
        )
    return Ticket(handover, event, _messages_until(conn, event), order)


def _messages_until(conn: psycopg.Connection, event: StoredEvent) -> list[StoredEvent]:
    columns = ", ".join(StoredEvent.__dataclass_fields__)
    with conn.cursor(row_factory=class_row(StoredEvent)) as cursor:
        latest = cursor.execute(
            f"select {columns} from events where tenant = %s and phone = %s"
            " and id <= %s order by id desc limit %s",
            [event.tenant, event.phone, event.id, MESSAGES_SHOWN],
        ).fetchall()
    return latest[::-1]
