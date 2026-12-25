"""The queue: every customer who needs a person, the longest wait first.

One row is one customer of one brand, with everything that is open for them. Never one
phone number across brands: most phones have orders in more than one.
"""

from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import psycopg
from fastapi import APIRouter, Request, Response
from fastapi.responses import RedirectResponse
from psycopg.rows import class_row

from support_agent.db.pool import limit_to_brand
from support_agent.messages.handovers import list_handovers
from support_agent.orders.cleaning import Order
from support_agent.orders.store import Customer, find_order
from support_agent.refunds.states import State, list_refunds
from support_agent.staff.auth import LoggedIn
from support_agent.staff.pages import page

CONVERSATIONS_SHOWN = 100  # on the tab with all of them

# What code could not decide. The tool names are the types of the saved actions
TO_CHECK = {
    "cancel_order": "Cancellation to check",
    "change_address": "Address change to check",
    "request_refund": "Refund to check",
}

type Tab = Literal["needs", "progress", "all"]

router = APIRouter()


@dataclass(frozen=True)
class Need:
    """One open thing. The label comes from saved states, never from a model."""

    label: str
    look: str  # decide, check, alarm, running: a class in staff.css
    detail: str
    since: datetime
    event: int
    order_id: str | None = None


@dataclass(frozen=True)
class Cause:
    """The message behind a need."""

    id: int
    tenant: str
    phone: str
    received_at: datetime
    actions: list[dict[str, Any]] | None

    @property
    def customer(self) -> Customer:
        return Customer(self.tenant, self.phone)


@dataclass(frozen=True)
class Latest:
    id: int
    tenant: str
    phone: str
    body: str
    received_at: datetime
    messages: int


@dataclass(frozen=True)
class Row:
    customer: Customer
    needs: list[Need]
    since: datetime  # the longest wait. On the tab with all: the last message
    event: int  # any message of this customer. The address of the conversation
    orders: list[Order]
    latest: Latest


type Needs = dict[Customer, list[Need]]


@router.get("/")
def start() -> Response:
    return RedirectResponse("/queue", 303)


@router.get("/queue")
def queue(
    request: Request,
    staff: LoggedIn,
    tab: Tab = "needs",
    brand: str = "",
    live: bool = False,
) -> Response:
    """With `live` only the parts that change, for static/staff.js. The same login and
    the same brands."""
    # A filter and not a permission: it only ever makes the person's own list shorter
    if brand and brand not in staff.tenants:
        return page(
            request, "message.html", 404, staff=staff, message="Brand not found."
        )
    tenants = [brand] if brand else staff.tenants
    with request.app.state.pool.connection() as conn:
        everything = open_needs(conn, staff.tenants)  # the menu counts all of them
        waiting = {
            customer: needs
            for customer, needs in everything.items()
            if customer.tenant in tenants
        }
        running = in_progress(conn, tenants)
        match tab:
            case "needs":
                rows = _rows(conn, waiting)
            case "progress":
                rows = _rows(conn, running)
            case "all":
                rows = _all(conn, tenants, waiting, running)
    return page(
        request,
        "queue_live.html" if live else "queue.html",
        address=f"/queue?tab={tab}&brand={brand}",
        staff=staff,
        needs=len(everything),
        here="queue",
        rows=rows,
        tab=tab,
        brand=brand,
        waiting=len(waiting),
        running=len(running),
    )


def open_needs(conn: psycopg.Connection, tenants: Collection[str]) -> Needs:
    refunds = list_refunds(
        conn, [State.NEEDS_APPROVAL, State.UNRESOLVED], tenants=tenants
    )
    handovers = list_handovers(conn, "open", tenants=tenants)
    causes = _causes(
        conn,
        [refund.requested_by_event for refund in refunds]
        + [handover.event for handover in handovers],
    )

    needs: Needs = defaultdict(list)
    for refund in refunds:
        cause = causes[refund.requested_by_event]
        amount = f"BDT {refund.amount_bdt:,}"
        if refund.state == State.UNRESOLVED:
            label, look = "Payment not confirmed", "alarm"
            detail = f"{amount}, {refund.attempts} attempts"
        else:
            label, look, detail = f"Approve {amount}", "decide", ""
        needs[cause.customer].append(
            Need(label, look, detail, cause.received_at, cause.id, refund.order_id)
        )
    for handover in handovers:
        cause = causes[handover.event]
        needs[cause.customer].append(
            Need(
                handover_label(cause.actions),
                "check",
                handover.reason,
                cause.received_at,
                cause.id,
                handover.order_id,
            )
        )
    return needs


def handover_label(actions: Iterable[dict[str, Any]] | None) -> str:
    for action in actions or []:
        if action["result"] == "needs_human" and action["type"] in TO_CHECK:
            return TO_CHECK[action["type"]]
    return "Needs a person"


def in_progress(conn: psycopg.Connection, tenants: Collection[str]) -> Needs:
    """Nobody has to do anything here. It goes on by itself."""
    needs: Needs = defaultdict(list)
    refunds = list_refunds(conn, [State.APPROVED, State.SENDING], tenants=tenants)
    causes = _causes(conn, [refund.requested_by_event for refund in refunds])
    for refund in refunds:
        cause = causes[refund.requested_by_event]
        label = f"Sending BDT {refund.amount_bdt:,}"
        needs[cause.customer].append(
            Need(label, "running", "", cause.received_at, cause.id, refund.order_id)
        )
    rows = conn.execute(
        "select id, tenant, phone, received_at, state from events"
        " where state in ('received', 'waiting') and tenant = any(%s) order by id",
        [list(tenants)],
    )
    for event, tenant, phone, received_at, state in rows:
        label = "Being answered" if state == "received" else "Waits for a message"
        detail = "" if state == "received" else "An earlier message is missing"
        needs[Customer(tenant, phone)].append(
            Need(label, "running", detail, received_at, event)
        )
    return needs


def _causes(conn: psycopg.Connection, events: list[int]) -> dict[int, Cause]:
    columns = ", ".join(Cause.__dataclass_fields__)
    with conn.cursor(row_factory=class_row(Cause)) as cursor:
        found = cursor.execute(
            f"select {columns} from events where id = any(%s)", [events]
        ).fetchall()
    return {cause.id: cause for cause in found}


def _rows(conn: psycopg.Connection, needs: Needs) -> list[Row]:
    latest = _latest(conn, needs)
    rows = []
    for customer, open_ones in needs.items():
        since = min(need.since for need in open_ones)
        rows.append(_row(conn, customer, open_ones, latest[customer], since))
    return sorted(rows, key=lambda row: (row.since, row.latest.id))


def _all(
    conn: psycopg.Connection, tenants: Collection[str], waiting: Needs, running: Needs
) -> list[Row]:
    """The last message first, also when the agent has handled it alone."""
    customers = [
        Customer(tenant, phone)
        for tenant, phone in conn.execute(
            "select tenant, phone from events where tenant = any(%s)"
            " group by tenant, phone order by max(id) desc limit %s",
            [list(tenants), CONVERSATIONS_SHOWN],
        )
    ]
    latest = _latest(conn, customers)
    rows = []
    for customer in customers:
        needs = [*waiting.get(customer, []), *running.get(customer, [])]
        last = latest[customer]
        rows.append(_row(conn, customer, needs, last, last.received_at))
    return rows


def _row(
    conn: psycopg.Connection,
    customer: Customer,
    needs: list[Need],
    latest: Latest,
    since: datetime,
) -> Row:
    needs = sorted(needs, key=lambda need: need.since)
    limit_to_brand(conn, customer.tenant)
    order_ids = dict.fromkeys(need.order_id for need in needs if need.order_id)
    orders = [find_order(conn, customer, order_id) for order_id in order_ids]
    return Row(
        customer,
        needs,
        since=since,
        event=needs[0].event if needs else latest.id,
        orders=[order for order in orders if order],
        latest=latest,
    )


def _latest(
    conn: psycopg.Connection, customers: Iterable[Customer]
) -> dict[Customer, Latest]:
    """The message that arrived last, and how many there are."""
    pairs = [(one.tenant, one.phone) for one in customers]
    with conn.cursor(row_factory=class_row(Latest)) as cursor:
        found = cursor.execute(
            "select distinct on (tenant, phone) id, tenant, phone, body, received_at,"
            " count(*) over (partition by tenant, phone) as messages"
            " from events join unnest(%s::text[], %s::text[]) as wanted (tenant, phone)"
            " using (tenant, phone) order by tenant, phone, id desc",
            [[tenant for tenant, _ in pairs], [phone for _, phone in pairs]],
        ).fetchall()
    return {Customer(one.tenant, one.phone): one for one in found}
