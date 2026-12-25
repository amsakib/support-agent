"""The test chat: write as an invented customer, and see what the system does.

Only with DEMO_MODE, and behind the login. A person here can ask for a refund as the
customer and then approve it, so it must not exist in real use.

It hands each message to the function behind /webhook, so there is no second way in. A
customer is chosen by the place in a fixed list. No form takes a phone number.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Form, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import ValidationError

from support_agent.agent import fake_model as samples
from support_agent.messages.handovers import handovers_of
from support_agent.messages.intake import (
    MAX_TEXT,
    IncomingEvent,
    StoredEvent,
    messages_of,
)
from support_agent.orders.cleaning import TENANTS
from support_agent.orders.store import Customer
from support_agent.staff.auth import LoggedIn, Staff
from support_agent.staff.conversation import chat_lines, not_found
from support_agent.staff.demo_reset import Busy, reset
from support_agent.staff.history import answers
from support_agent.staff.pages import page
from support_agent.staff.queue import open_needs


@dataclass(frozen=True)
class Invented:
    """A customer from the client's sample messages, with what they write there."""

    customer: Customer
    about: str
    examples: tuple[str, ...]
    # Two messages that belong together, for "the wrong order"
    earlier: str = ""
    later: str = ""


INVENTED = [
    Invented(
        Customer("aurora", "+8801711000001"),
        "a torn saree, ORD-2001",
        (samples.E01, samples.E02, samples.E11),
    ),
    Invented(
        Customer("aurora", "+8801711000002"),
        "a delivered kurti, ORD-2002",
        (samples.E03,),
    ),
    Invented(
        Customer("aurora", "+8801799999999"),
        "no orders, asks about somebody else",
        (samples.E08,),
    ),
    Invented(
        Customer("bytekart", "+8801711000003"),
        "a shipped monitor, ORD-2001",
        (samples.E04, samples.E05, samples.E10),
        earlier=samples.E04,
        later=samples.E05,
    ),
    Invented(
        Customer("bytekart", "+8801711000001"),
        "no orders at this brand",
        (samples.E06,),
    ),
    Invented(
        Customer("greenleaf", "+8801711000001"),
        "honey, not packed yet, ORD-2003",
        (samples.E09, samples.E07),
    ),
]

NOTICES = {
    "again": "Sent again, with the same ID. The saved reply came back, and nothing ran"
    " a second time.",
    "reset": "Everything is as in the client's data again. The payment provider keeps"
    " its records, so a refund that it knows is not paid a second time.",
    "wrong-order": "Sent the later message first. It had to wait for the earlier one.",
}

type Place = Annotated[int, Form()]
type Text = Annotated[str, Form()]

router = APIRouter()

log = logging.getLogger(__name__)


@router.get("/chat")
def chat(
    request: Request,
    staff: LoggedIn,
    customer: int | None = None,
    done: str = "",
    live: bool = False,
) -> Response:
    if customer is None:
        customer = next(iter(_choices(staff)))
    return _show(request, staff, customer, notice=NOTICES.get(done, ""), live=live)


@router.post("/chat/send")
def send(
    request: Request, staff: LoggedIn, customer: Place, text: Text = ""
) -> Response:
    def act(who: Customer, earlier: list[StoredEvent]) -> None:
        _receive(request, _event(who, _highest(earlier) + 1, text))

    return _do(request, staff, customer, act)


@router.post("/chat/again")
def send_again(request: Request, staff: LoggedIn, customer: Place) -> Response:
    """The same event, unchanged. A channel does this when it got no answer in time."""

    def act(_: Customer, earlier: list[StoredEvent]) -> None:
        if not earlier:
            raise ValueError("this customer has not written yet")
        last = max(earlier, key=lambda event: event.id)
        same = {
            "event_id": last.event_id,
            "tenant": last.tenant,
            "from": last.phone,
            "seq": last.seq,
            "sent_at": last.sent_at,
            "text": last.body,
        }
        _receive(request, IncomingEvent.model_validate(same))

    return _do(request, staff, customer, act, done="again")


@router.post("/chat/wrong-order")
def send_in_the_wrong_order(
    request: Request,
    staff: LoggedIn,
    customer: Place,
    earlier: Text = "",
    later: Text = "",
) -> Response:
    def act(who: Customer, before: list[StoredEvent]) -> None:
        seq, now = _highest(before), datetime.now(UTC)
        # Both are checked before the first one is sent
        first = _event(who, seq + 1, earlier, now - timedelta(seconds=5))
        second = _event(who, seq + 2, later, now)
        _receive(request, second)
        _receive(request, first)

    return _do(request, staff, customer, act, done="wrong-order")


@router.post("/demo/reset")
def start_again(
    request: Request, staff: LoggedIn, sure: Annotated[bool, Form()] = False
) -> Response:
    """Deletes what visitors did, for every brand. So only for a person with all."""
    if not _may_reset(staff):
        return not_found(request, staff, "Page")
    place = next(iter(_choices(staff)))
    if not sure:
        message = "Nothing was deleted. Tick that you are sure first."
        return _show(request, staff, place, 400, message)
    try:
        reset(request.app.state.settings.database_url)
    except Busy as error:
        message = f"Nothing was deleted. {error}. Try again in a minute."
        return _show(request, staff, place, 409, message)
    log.warning("demo reset by %s", staff.name)
    return RedirectResponse("/chat?done=reset", 303)


def _may_reset(staff: Staff) -> bool:
    return TENANTS <= set(staff.tenants)


def _choices(staff: Staff) -> dict[int, Invented]:
    """This person's part of the list. The number is the place in the whole list."""
    return {
        place: one
        for place, one in enumerate(INVENTED, 1)
        if one.customer.tenant in staff.tenants
    }


def _do(
    request: Request,
    staff: Staff,
    place: int,
    act: Callable[[Customer, list[StoredEvent]], None],
    done: str = "",
) -> Response:
    chosen = _choices(staff).get(place)
    if chosen is None:
        return not_found(request, staff, "Customer")
    with request.app.state.pool.connection() as conn:
        written = messages_of(conn, chosen.customer.tenant, chosen.customer.phone)
    try:
        # No connection is held here. This can wait for the model
        act(chosen.customer, written)
    except ValidationError:
        message = f"Nothing was sent. Write 1 to {MAX_TEXT:,} characters."
        return _show(request, staff, place, 400, message)
    except ValueError as error:
        return _show(request, staff, place, 400, f"Nothing was sent: {error}.")
    except HTTPException as error:  # what a channel would get, such as "too many"
        return _show(request, staff, place, error.status_code, error.detail)
    return RedirectResponse(f"/chat?customer={place}&done={done}", 303)


def _receive(request: Request, event: IncomingEvent) -> None:
    """The function behind /webhook. `staff/` may not import api.py, so api.py has put
    it here."""
    request.app.state.receive(event)


def _event(
    customer: Customer, seq: int, text: str, sent_at: datetime | None = None
) -> IncomingEvent:
    return IncomingEvent.model_validate(
        {
            "event_id": f"chat-{uuid4()}",
            "tenant": customer.tenant,
            "from": customer.phone,
            "seq": seq,
            "sent_at": sent_at or datetime.now(UTC),
            "text": text.strip(),
        }
    )


def _highest(events: list[StoredEvent]) -> int:
    return max((event.seq for event in events), default=0)


def _show(
    request: Request,
    staff: Staff,
    place: int,
    status: int = 200,
    message: str = "",
    notice: str = "",
    live: bool = False,
) -> Response:
    choices = _choices(staff)
    if place not in choices:
        return not_found(request, staff, "Customer")
    customer = choices[place].customer
    with request.app.state.pool.connection() as conn:
        events = messages_of(conn, customer.tenant, customer.phone)
        ids = [event.id for event in events]
        lines = chat_lines(events, answers(conn, ids), handovers_of(conn, ids))
        needs = len(open_needs(conn, staff.tenants))
    return page(
        request,
        "chat_live.html" if live else "chat.html",
        status,
        address=f"/chat?customer={place}",
        staff=staff,
        needs=needs,
        here="chat",
        message=message,
        notice=notice,
        choices=choices,
        place=place,
        chosen=choices[place],
        lines=lines,
        max_text=MAX_TEXT,
        may_reset=_may_reset(staff),
    )
