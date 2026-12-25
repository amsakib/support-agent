"""How every staff page is made: the template, the headers, and how times are written."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import Request, Response
from fastapi.templating import Jinja2Templates

FOLDER = Path(__file__).parent
BANGLADESH = timezone(timedelta(hours=6))

HEADERS = {
    # Only our own style sheet and forms. If customer text ever got into a page as HTML,
    # the browser would still not run it
    "Content-Security-Policy": "default-src 'none'; style-src 'self';"
    " form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    "Cache-Control": "no-store",  # not on disk after the person has logged out
}


def local_time(moment: datetime) -> str:
    return moment.astimezone(BANGLADESH).strftime("%d %b, %H:%M")


# For .html files it escapes every value: `<script>` in a message is shown as text
templates = Jinja2Templates(FOLDER / "templates")
templates.env.filters["time"] = local_time


def page(request: Request, name: str, status: int = 200, **values: Any) -> Response:
    return templates.TemplateResponse(
        request, name, values, status_code=status, headers=HEADERS
    )
