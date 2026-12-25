"""The web application.

The endpoints are plain functions, not `async`. FastAPI runs each request in a
thread of its own, so one that waits does not stop the others. The one exception is
`check_signature`: the body of a request can only be read with `await`.

Run: uv run --env-file .env python -m support_agent.api
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

import anyio.to_thread
import psycopg
import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from psycopg_pool import ConnectionPool, PoolTimeout
from pydantic import BaseModel

from support_agent.agent.graph import build_graph, open_checkpointer, run
from support_agent.agent.models import FallbackModel, create_model
from support_agent.agent.policy_suggester import create_suggester
from support_agent.agent.runs import answer
from support_agent.config import Settings, load_settings
from support_agent.db.pool import create_pool
from support_agent.messages.intake import (
    Admission,
    IncomingEvent,
    Limits,
    StoredEvent,
    accept,
    too_many,
)
from support_agent.messages.signature import HEADER, is_valid
from support_agent.policies.store import policy_at
from support_agent.staff import (
    approvals,
    auth,
    chat,
    conversation,
    handovers,
    policy_pages,
    queue,
)
from support_agent.staff.pages import FOLDER as STAFF_FOLDER

# FastAPI's default is 40. The load test sends 50 messages at once, and /health must
# still get a thread while all of them wait.
THREADS = 60

TOO_MANY = "Too many messages in the last minute. Send this one again in a minute."


class WebhookReply(BaseModel):
    event_id: str
    status: Literal["done", "waiting", "processing"]
    reply: str | None
    actions: list[dict[str, Any]]
    policy_version: int | None


def create_app(settings: Settings, model: FallbackModel) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        anyio.to_thread.current_default_thread_limiter().total_tokens = THREADS
        with (
            create_pool(settings.database_url) as pool,
            open_checkpointer(settings.database_url) as checkpointer,
        ):
            app.state.pool = pool
            app.state.settings = settings
            app.state.agent = build_graph(model, checkpointer, pool, settings)
            yield

    app = FastAPI(title="Support agent", version=settings.version, lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    def bad_request(_: Request, error: RequestValidationError) -> JSONResponse:
        """Which field and why. FastAPI's own answer also repeats the input. That is
        customer text, and it fails with a 500 when the input is not valid Unicode."""
        problems = [
            {"field": ".".join(map(str, problem["loc"])), "problem": problem["msg"]}
            for problem in error.errors()
        ]
        return JSONResponse({"detail": problems}, status_code=422)

    if settings.session_secret:
        for pages in (auth, queue, conversation, approvals, handovers, policy_pages):
            app.include_router(pages.router)
        if settings.demo_mode:
            app.include_router(chat.router)
        app.mount("/static", StaticFiles(directory=STAFF_FOLDER / "static"))

    @app.exception_handler(auth.NotLoggedIn)
    def ask_to_log_in(_: Request, __: auth.NotLoggedIn) -> RedirectResponse:
        return RedirectResponse("/login", 303)

    limits = Limits(settings.sender_limit_per_minute, settings.total_limit_per_minute)

    def receive(event: IncomingEvent) -> StoredEvent:
        """Everything that happens to a message, whichever way it came in."""
        pool: ConnectionPool = app.state.pool
        with pool.connection() as conn:
            if policy_at(conn, event.tenant, event.sent_at) is None:
                raise HTTPException(422, "sent_at is before the brand's first policy")
            accepted = accept(conn, event)
            if (
                accepted.admission == Admission.NEW
                and accepted.event is not None
                and too_many(conn, accepted.event, limits)
            ):
                # Raised inside the block, so the message is not saved. The channel
                # sends it again later, with the same ID
                raise HTTPException(429, TOO_MANY, {"Retry-After": "60"})
        if accepted.admission == Admission.CONFLICT:
            raise HTTPException(409, "this event_id belongs to another message")
        assert accepted.event is not None
        if accepted.admission == Admission.ANSWERED:
            return accepted.event
        agent = app.state.agent
        event_id = accepted.event.id
        return answer(
            pool, event_id, lambda ctx: run(agent, pool, ctx, settings), settings
        )

    app.state.suggester = create_suggester(settings)

    # For the test chat. `staff/` is below this file and may not import it
    app.state.receive = receive

    async def check_signature(request: Request) -> None:
        """Without a secret everybody may call the webhook, as in the demo."""
        secret = settings.webhook_secret
        if secret and not is_valid(
            secret, await request.body(), request.headers.get(HEADER)
        ):
            raise HTTPException(401, f"{HEADER} is missing or wrong")

    @app.post("/webhook", dependencies=[Depends(check_signature)])
    def webhook(event: IncomingEvent) -> WebhookReply:
        return _reply(receive(event))

    @app.get("/health")
    def health(request: Request) -> JSONResponse:
        database, worker = _look(request.app.state.pool, settings.worker_silent_seconds)
        healthy = database and worker
        return JSONResponse(
            {
                "status": "ok" if healthy else "unhealthy",
                "database": database,
                "worker": worker,
                "version": settings.version,
            },
            status_code=200 if healthy else 503,
        )

    return app


def _reply(event: StoredEvent) -> WebhookReply:
    return WebhookReply(
        event_id=event.event_id,
        status="processing" if event.state == "received" else event.state,
        reply=event.reply,
        actions=event.actions or [],
        policy_version=event.policy_version,
    )


def _look(pool: ConnectionPool, silent_seconds: float) -> tuple[bool, bool]:
    """Is the database reachable, and has the worker been seen lately?"""
    try:
        with pool.connection(timeout=3) as conn:
            alive = conn.execute(
                "select 1 from worker_status"
                " where seen_at > now() - make_interval(secs => %s)",
                [silent_seconds],
            ).fetchone()
    except (psycopg.Error, PoolTimeout):
        return False, False
    return True, alive is not None


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    # All addresses: inside the container, "localhost" is only the container itself.
    # compose.yaml decides who can reach the port.
    settings = load_settings()
    uvicorn.run(create_app(settings, create_model(settings)), host="0.0.0.0", port=8000)
