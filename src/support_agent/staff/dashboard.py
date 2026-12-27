"""The first page: who needs a person, and how the person's own brands are doing.

It only reads. The numbers are worked out for every request, the alerts were saved by the
worker. A worker that has stopped cannot raise an alert, so this page says it itself.
"""

from collections import Counter

from fastapi import APIRouter, Request, Response
from fastapi.responses import RedirectResponse

from support_agent.monitoring.alerts import list_alerts
from support_agent.monitoring.metrics import HOURS, numbers, worker_is_alive
from support_agent.staff.auth import LoggedIn
from support_agent.staff.pages import page
from support_agent.staff.queue import open_needs

TITLES = {
    "cost": "Too expensive",
    "slow": "Slow replies",
    "fallback": "Main model fails often",
    "approval": "Approval is late",
    "unresolved": "Payment not confirmed",
}

# Alerts that somebody can end in the queue. No page explains the other ones
IN_THE_QUEUE = ("approval", "unresolved")

router = APIRouter()


@router.get("/")
def start() -> Response:
    return RedirectResponse("/dashboard", 303)


@router.get("/dashboard")
def dashboard(request: Request, staff: LoggedIn, live: bool = False) -> Response:
    settings = request.app.state.settings
    with request.app.state.pool.connection() as conn:
        brands = numbers(conn, staff.tenants)
        alerts = list_alerts(conn, staff.tenants)
        alive = worker_is_alive(conn, settings.worker_silent_seconds)
        waiting = open_needs(conn, staff.tenants)
    return page(
        request,
        "dashboard_live.html" if live else "dashboard.html",
        address="/dashboard",
        staff=staff,
        needs=len(waiting),
        # Customers and not open things: one with a refund and a handover counts once
        needs_of=Counter(customer.tenant for customer in waiting),
        here="dashboard",
        brands=brands,
        open_alerts=[one for one in alerts if one.closed_at is None],
        ended=[one for one in alerts if one.closed_at is not None],
        titles=TITLES,
        in_the_queue=IN_THE_QUEUE,
        worker_alive=alive,
        hours=HOURS,
    )
