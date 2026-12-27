"""How every staff page is made: the template, the headers, and how times are written."""

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import Request, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from support_agent.orders.cleaning import Hold

FOLDER = Path(__file__).parent
BANGLADESH = timezone(timedelta(hours=6))

HEADERS = {
    # Only our own files and forms. If customer text ever got into a page as HTML, the
    # browser would still not run it: no script inside a page is allowed
    "Content-Security-Policy": "default-src 'none'; style-src 'self';"
    " script-src 'self'; connect-src 'self';"
    " form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    # A page with customer text is never taken for a script
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",  # not on disk after the person has logged out
}


class StaffFiles(StaticFiles):
    """The style and the script. The browser keeps them, but asks every time whether they
    have changed. Otherwise a new page can appear with the old style after a release."""

    def file_response(self, *args: Any, **kwargs: Any) -> Response:
        answer = super().file_response(*args, **kwargs)
        answer.headers["Cache-Control"] = "no-cache"
        return answer


# Why nobody may act on an order without looking first
HOLDS = {
    Hold.STATUS_UNKNOWN: "The status of the order is not known.",
    Hold.TOTAL_INVALID: "The total in the client's data was not valid.",
    Hold.DATE_INVALID: "The order date in the client's data was not valid.",
    Hold.PAYMENT_UNKNOWN: "It is not known how the order was paid.",
    Hold.POSSIBLE_DOUBLE_ORDER: "The customer may have ordered this twice by mistake.",
    Hold.CONFLICTING_ROWS: "The client's data has two different rows for this order.",
}

BRANDS = {"aurora": "Aurora", "bytekart": "ByteKart", "greenleaf": "GreenLeaf"}


def brand_name(tenant: str) -> str:
    return BRANDS[tenant]


def local_time(moment: datetime) -> str:
    return moment.astimezone(BANGLADESH).strftime("%d %b, %H:%M")


def exact_time(moment: datetime) -> str:
    return moment.astimezone(BANGLADESH).strftime("%d %b, %H:%M:%S")


def local_date(moment: datetime) -> str:
    """With the year: a policy can be older than one."""
    return moment.astimezone(BANGLADESH).strftime("%d %b %Y, %H:%M")


def local_phone(phone: str) -> str:
    """ "+8801711000001" is written as "01711-000001" in Bangladesh."""
    return f"{phone[3:8]}-{phone[8:]}"


def waited(since: datetime) -> str:
    minutes = max(0, int((datetime.now(UTC) - since).total_seconds() // 60))
    days, rest = divmod(minutes, 24 * 60)
    hours, minutes = divmod(rest, 60)
    if days:
        return f"{days} d {hours} h"
    if hours:
        return f"{hours} h {minutes} min"
    return f"{minutes} min" if minutes else "Just now"


# For .html files it escapes every value: `<script>` in a message is shown as text
templates = Jinja2Templates(FOLDER / "templates")
templates.env.filters["time"] = local_time
templates.env.filters["date"] = local_date
templates.env.filters["exact"] = exact_time
templates.env.filters["waited"] = waited
templates.env.filters["phone"] = local_phone
templates.env.filters["brand"] = brand_name


def page(request: Request, name: str, status: int = 200, **values: Any) -> Response:
    values["demo"] = request.app.state.settings.demo_mode  # a link in the menu
    return templates.TemplateResponse(
        request, name, values, status_code=status, headers=HEADERS
    )
