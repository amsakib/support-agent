"""The button that closes a handover. The page around it is in conversation.py.

The person answers in the support team's own channel, then writes here what they did.
We can only answer a webhook call, not start a conversation.
"""

from typing import Annotated

from fastapi import APIRouter, Form, Request, Response
from fastapi.responses import RedirectResponse

from support_agent.messages.handovers import Closing, close
from support_agent.staff.auth import LoggedIn
from support_agent.staff.conversation import back, not_found, show
from support_agent.staff.pages import local_time

router = APIRouter()


@router.get("/handovers")
def old_page(_: LoggedIn) -> Response:
    return RedirectResponse("/queue", 303)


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
    if handover is None:
        return not_found(request, staff, "Handover")
    if result == Closing.DONE:
        return back(handover.event, "answered")
    if result == Closing.NOTE_REQUIRED:
        message = "Nothing was changed. Write what you did first."
        return show(request, staff, handover.event, 400, message)
    assert handover.closed_at is not None
    when = local_time(handover.closed_at)
    message = f"Already closed by {handover.closed_by} at {when}."
    return show(request, staff, handover.event, 409, message)
