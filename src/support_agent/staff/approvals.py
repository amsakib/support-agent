"""The buttons for a refund. The page around them is in conversation.py.

They call refunds/states.py. Whether a decision is allowed is decided there, so nothing
here can pay a refund twice.
"""

from typing import Annotated

from fastapi import APIRouter, Form, Request, Response
from fastapi.responses import RedirectResponse

from support_agent.refunds import states
from support_agent.refunds.states import Decision, Refund, Result, State
from support_agent.staff.auth import LoggedIn, Staff
from support_agent.staff.conversation import STATE_TEXTS, back, not_found, show
from support_agent.staff.pages import local_time

MAX_COUNT = 2**31 - 1  # more than any customer writes, and Postgres can compare it

type Note = Annotated[str, Form(max_length=1000)]

router = APIRouter()


@router.get("/approvals")
def old_page(_: LoggedIn) -> Response:
    return RedirectResponse("/queue", 303)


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
    return _answer(request, staff, decision, "approved")


@router.post("/refunds/{refund_id}/reject")
def reject(
    request: Request, staff: LoggedIn, refund_id: int, note: Note = ""
) -> Response:
    with request.app.state.pool.connection() as conn:
        decision = states.reject(
            conn, refund_id, by=staff.name, tenants=staff.tenants, reason=note
        )
    return _answer(request, staff, decision, "rejected")


@router.post("/refunds/{refund_id}/reopen")
def reopen(request: Request, staff: LoggedIn, refund_id: int) -> Response:
    with request.app.state.pool.connection() as conn:
        decision = states.reopen(conn, refund_id, by=staff.name, tenants=staff.tenants)
    return _answer(request, staff, decision, "reopened")


@router.post("/refunds/{refund_id}/recheck")
def recheck(request: Request, staff: LoggedIn, refund_id: int) -> Response:
    with request.app.state.pool.connection() as conn:
        decision = states.recheck(conn, refund_id, by=staff.name, tenants=staff.tenants)
    return _answer(request, staff, decision, "recheck")


@router.post("/refunds/{refund_id}/settle")
def settle(
    request: Request, staff: LoggedIn, refund_id: int, note: Note = ""
) -> Response:
    with request.app.state.pool.connection() as conn:
        decision = states.settle(
            conn, refund_id, by=staff.name, tenants=staff.tenants, note=note
        )
    return _answer(request, staff, decision, "settled")


def _answer(request: Request, staff: Staff, decision: Decision, done: str) -> Response:
    """When nothing was changed, show the conversation as it is now, and say why."""
    if decision.refund is None:
        return not_found(request, staff, "Refund")
    event_id = decision.refund.requested_by_event
    match decision.result:
        case Result.DONE:
            return back(event_id, done)
        case Result.NEW_MESSAGE:
            status = 409
            message = (
                "Nothing was approved. The customer wrote again. Read the new message,"
                " then decide."
            )
        case Result.PHOTO_REQUIRED:
            status = 400
            message = "Nothing was approved. Tick that you have seen the photo first."
        case Result.NOTE_REQUIRED:
            status = 400
            message = "Nothing was changed. Write the reason or note first."
        case _:
            status, message = 409, _who_was_first(decision.refund)
    return show(request, staff, event_id, status, message)


def _who_was_first(refund: Refund) -> str:
    now = STATE_TEXTS[State(refund.state)]
    message = f"Nothing was changed. {refund.order_id} is now: {now}."
    if refund.decided_by and refund.decided_at:
        did = {State.REJECTED: "rejected", State.SETTLED: "settled"}
        verb = did.get(State(refund.state), "approved")
        when = local_time(refund.decided_at)
        message += f" Already {verb} by {refund.decided_by} at {when}."
    return message
