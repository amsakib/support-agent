"""Policies: read every version, and add the next one.

A version is a text for the model and three settings for the code. The settings always
start empty, never as in the version before: text and settings that disagree would
refuse what is allowed, or allow what is not. A model may suggest them, but only a
setting that a person has ticked is saved. An empty one means "always ask a human".
"""

import hashlib
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Form, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from support_agent import audit
from support_agent.agent.policy_suggester import (
    PROMPT_VERSION,
    Suggester,
    Suggestion,
    SuggestionFailed,
)
from support_agent.policies.rules import Policy
from support_agent.policies.store import NotAdded, add_version, list_policies
from support_agent.staff.auth import LoggedIn, Staff
from support_agent.staff.conversation import not_found
from support_agent.staff.pages import BANGLADESH, page
from support_agent.staff.queue import open_needs

MAX_BODY = 20_000  # characters. The longest of the client's has 400
MAX_VERSION = 2**31 - 2  # so that the next one still fits in the column

type Step = Literal["", "packed", "shipped", "delivered"]
type Payment = Literal["", "any", "COD"]

router = APIRouter()


class Entered(BaseModel):
    """What is in the form. A page that changed nothing shows it again."""

    body: str = Field("", max_length=MAX_BODY)
    after: int = Field(1, ge=1, le=MAX_VERSION)  # the newest that this person has seen
    starts: str = Field("", max_length=30)  # empty: now
    cancel_until: Step = ""
    cancel_payment: Payment = ""
    cancel_checked: bool = False
    address_until: Step = ""
    address_checked: bool = False


type Fields = Annotated[Entered, Form()]


@router.get("/policies")
def policies(request: Request, staff: LoggedIn, saved: str = "") -> Response:
    with request.app.state.pool.connection() as conn:
        brands = list_policies(conn, staff.tenants)
    notice = "Saved. New messages use it from its start on." if saved else ""
    return _page(request, staff, "policies.html", brands=brands, notice=notice)


@router.get("/policies/{tenant}/new")
def new_version(request: Request, staff: LoggedIn, tenant: str) -> Response:
    """The text of the newest version to start from. Its settings are not copied."""
    versions = _versions(request, staff, tenant)
    if not versions:
        return not_found(request, staff, "Policy")
    entered = Entered(body=versions[0].body, after=versions[0].version)
    return _form(request, staff, tenant, entered)


@router.post("/policies/{tenant}/suggest")
def suggest(
    request: Request, staff: LoggedIn, tenant: str, entered: Fields
) -> Response:
    """Fills in the settings, but not the ticks."""
    if not _versions(request, staff, tenant):
        return not_found(request, staff, "Policy")
    body = _clean(entered.body)
    if not body:
        return _form(request, staff, tenant, entered, "Paste the text first.", 400)
    suggester: Suggester | None = request.app.state.suggester
    if suggester is None:
        message = "There is no model here. Read the text and choose the settings."
        return _form(request, staff, tenant, entered, message)
    try:
        # No connection is held here. This waits for the model
        suggestion = suggester.suggest(body)
    except SuggestionFailed as error:
        message = (
            f"The model gave no suggestion ({error}). Choose the settings yourself."
        )
        return _form(request, staff, tenant, entered, message)
    with request.app.state.pool.connection() as conn:
        audit.record(
            conn,
            tenant=tenant,
            actor_type="model",
            actor=suggestion.model,
            decision="policy_suggested",
            inputs={
                "asked_by": staff.name,
                "text": _fingerprint(body),
                "cancel_until": suggestion.cancel_until,
                "cancel_payment": suggestion.cancel_payment,
                "address_until": suggestion.address_until,
                "lines": [*suggestion.cancel_lines, *suggestion.address_lines],
                "cost_usd": suggestion.cost_usd,
                "latency_ms": suggestion.latency_ms,
            },
            model=suggestion.model,
            prompt_version=PROMPT_VERSION,
        )
    filled = Entered(
        body=body,
        after=entered.after,
        starts=entered.starts,
        cancel_until=suggestion.cancel_until or "",
        cancel_payment=suggestion.cancel_payment or "",
        address_until=suggestion.address_until or "",
    )
    return _form(request, staff, tenant, filled, suggestion=suggestion)


@router.post("/policies/{tenant}")
def save(request: Request, staff: LoggedIn, tenant: str, entered: Fields) -> Response:
    if not _versions(request, staff, tenant):
        return not_found(request, staff, "Policy")
    body = _clean(entered.body)
    problem, starts = _check(entered, body)
    if problem:
        message = f"Nothing was saved. {problem}"
        return _form(request, staff, tenant, entered, message, 400)
    cancel = entered.cancel_checked
    settings = {
        "cancel_until": entered.cancel_until if cancel else None,
        "cancel_payment": entered.cancel_payment if cancel else None,
        "address_until": entered.address_until if entered.address_checked else None,
    }
    try:
        with request.app.state.pool.connection() as conn:
            policy = add_version(
                conn,
                tenant,
                after=entered.after,
                starts=starts,
                body=body,
                by=staff.name,
                **settings,
            )
            audit.record(
                conn,
                tenant=tenant,
                actor_type="approver",
                actor=staff.name,
                decision="policy_added",
                inputs=settings
                | {
                    "text": _fingerprint(body),
                    "starts": policy.effective_from.isoformat(),
                },
                policy_version=policy.version,
            )
    except NotAdded as error:
        message = f"Nothing was saved. {error}"
        return _form(request, staff, tenant, entered, message, 409)
    return RedirectResponse("/policies?saved=1", 303)


@router.get("/policies/{tenant}/{version}")
def one_version(
    request: Request, staff: LoggedIn, tenant: str, version: int
) -> Response:
    for policy in _versions(request, staff, tenant):
        if policy.version == version:
            return _page(request, staff, "policy.html", policy=policy)
    return not_found(request, staff, "Policy")


def _versions(request: Request, staff: Staff, tenant: str) -> list[Policy]:
    """The newest first. None for a brand that this person may not see."""
    if tenant not in staff.tenants:
        return []
    with request.app.state.pool.connection() as conn:
        return list_policies(conn, [tenant])[tenant]


def _check(entered: Entered, body: str) -> tuple[str, datetime | None]:
    """What is wrong, if anything, and the start."""
    if not body:
        return "The text is empty.", None
    if entered.cancel_checked and not (entered.cancel_until and entered.cancel_payment):
        return "You ticked cancellations. Choose both of its settings.", None
    if entered.address_checked and not entered.address_until:
        return "You ticked address changes. Choose the setting.", None
    if not entered.starts:
        return "", None
    try:
        # The browser sends no time zone. The form says that it is Bangladesh time
        naive = datetime.fromisoformat(entered.starts)
    except ValueError:
        return "The start is not a date and time.", None
    return "", naive.replace(tzinfo=BANGLADESH)


def _clean(body: str) -> str:
    """A form sends Windows line ends. Postgres cannot store the zero character."""
    text = body.replace("\r\n", "\n").replace("\x00", "").strip()
    return f"{text}\n" if text else ""


def _fingerprint(body: str) -> str:
    """Shows in the audit log if the saved text is the one that the model read."""
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def _form(
    request: Request,
    staff: Staff,
    tenant: str,
    entered: Entered,
    message: str = "",
    status: int = 200,
    suggestion: Suggestion | None = None,
) -> Response:
    return _page(
        request,
        staff,
        "policy_form.html",
        status,
        message=message,
        tenant=tenant,
        entered=entered,
        suggestion=suggestion,
        has_model=request.app.state.suggester is not None,
        max_body=MAX_BODY,
    )


def _page(
    request: Request, staff: Staff, name: str, status: int = 200, **values: Any
) -> Response:
    with request.app.state.pool.connection() as conn:
        needs = len(open_needs(conn, staff.tenants))
    return page(
        request, name, status, staff=staff, needs=needs, here="policies", **values
    )
