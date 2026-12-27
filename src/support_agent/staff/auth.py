"""Who is looking at the staff pages, and which brands may they see?

Every page asks `current_staff`, and it reads the database each time. So a person who
loses a brand loses it with their next click, not when their session ends.
"""

import hashlib
import secrets
from dataclasses import dataclass
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from itsdangerous import BadSignature, URLSafeTimedSerializer

from support_agent.staff.pages import page

COOKIE = "staff_session"
SESSION_SECONDS = 12 * 60 * 60  # one working day

router = APIRouter()


@dataclass(frozen=True)
class Staff:
    name: str
    tenants: list[str]


class NotLoggedIn(Exception):
    """api.py answers it with the login page."""


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """SHA-256 without a salt is enough here. Passwords need a slow hash because people
    choose words. This is a random number of 256 bits, which nobody can guess."""
    return hashlib.sha256(token.encode()).hexdigest()


def current_staff(request: Request) -> Staff:
    # `SameSite=Strict` counts other pages under amsakib.com as the same site. The
    # browser says here where a form was really sent from
    sent_from = request.headers.get("sec-fetch-site", "same-origin")
    if request.method == "POST" and sent_from != "same-origin":
        raise HTTPException(403, "This form was sent from another site")
    try:
        session = _signer(request).loads(
            request.cookies.get(COOKIE, ""), max_age=SESSION_SECONDS
        )
    except BadSignature:  # also when there is no cookie, or it is too old
        raise NotLoggedIn from None
    with request.app.state.pool.connection() as conn:
        found = _find(conn, session["token_hash"])
    if found is None:
        raise NotLoggedIn
    return found


type LoggedIn = Annotated[Staff, Depends(current_staff)]


@router.get("/login")
def login_page(request: Request) -> Response:
    return page(request, "login.html")


@router.post("/login")
def login(request: Request, token: Annotated[str, Form()]) -> Response:
    token_hash = hash_token(token.strip())
    with request.app.state.pool.connection() as conn:
        staff = _find(conn, token_hash)
    if staff is None:
        return page(request, "login.html", 401, message="This token is not valid.")
    answer = RedirectResponse("/dashboard", 303)
    answer.set_cookie(
        COOKIE,
        # Signed, so nobody can write their own. It names the token and not the person:
        # a new token for the same person ends the sessions of the old one
        _signer(request).dumps({"token_hash": token_hash}),
        max_age=SESSION_SECONDS,
        httponly=True,  # no script can read it
        secure=True,  # only over HTTPS. Chrome and Firefox make an exception for localhost
        samesite="strict",  # no other site can send it along
    )
    return answer


@router.post("/logout")
def logout(_: LoggedIn) -> Response:
    answer = RedirectResponse("/login", 303)
    answer.delete_cookie(COOKIE, httponly=True, secure=True, samesite="strict")
    return answer


def _signer(request: Request) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(request.app.state.settings.session_secret, COOKIE)


def _find(conn: psycopg.Connection, token_hash: str) -> Staff | None:
    row = conn.execute(
        "select name, tenants from approvers where token_hash = %s", [token_hash]
    ).fetchone()
    return Staff(*row) if row else None
