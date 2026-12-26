"""The background process. One thing at a time, it

- sends approved refunds,
- gives actions to a person that waited too long for a missing message,
- continues messages whose process has died,
- looks once a minute whether somebody should be alerted.

It keeps nothing in memory between two of them, so it can be killed at any moment.
More than one may run. An unexpected error ends the process and Docker starts it
again; the leases keep refunds and messages safe until then.

Run: uv run --env-file .env python -m support_agent.worker
"""

import logging
import signal
import time
from collections.abc import Callable

from psycopg_pool import ConnectionPool

from support_agent.agent.graph import build_graph, open_checkpointer
from support_agent.agent.graph import run as run_agent
from support_agent.agent.models import create_model
from support_agent.agent.runs import continue_one
from support_agent.config import Settings, load_settings
from support_agent.db.pool import create_pool
from support_agent.messages.handovers import hand_over_one_held
from support_agent.monitoring import alerts
from support_agent.refunds.payments import PaymentClient
from support_agent.refunds.sending import send_one

IDLE_SECONDS = 1

log = logging.getLogger(__name__)


class StopSignal:
    """Remembers that Docker asked us to stop. The job in progress is finished first,
    because the loop looks at `received` only between two jobs.

    A plain flag and not a threading.Event: the handler interrupts this same thread,
    and an Event has a lock that the interrupted code may be holding."""

    def __init__(self) -> None:
        self.received = False
        signal.signal(signal.SIGTERM, self._receive)
        signal.signal(signal.SIGINT, self._receive)

    def _receive(self, *_: object) -> None:
        self.received = True


class AlertCheck:
    """Now and then a look at the numbers. It may never stop a refund, so nothing that
    goes wrong in here ends the worker."""

    def __init__(self, pool: ConnectionPool, settings: Settings) -> None:
        self._pool = pool
        self._settings = settings
        self._next = 0.0  # a new worker looks at once

    def __call__(self) -> bool:
        if time.monotonic() >= self._next:
            self._next = time.monotonic() + self._settings.alert_check_seconds
            try:
                with self._pool.connection() as conn:
                    alerts.check(conn, self._settings)
            except Exception:
                log.exception("the alerts were not checked")
        return False  # never a reason to go on without a pause


def run(settings: Settings, stop: StopSignal) -> None:
    client = PaymentClient(
        settings.payment_url,
        send_timeout=settings.payment_timeout_seconds,
        find_timeout=settings.payment_check_timeout_seconds,
    )
    model = create_model(settings)
    with (
        create_pool(settings.database_url, max_size=2) as pool,
        open_checkpointer(settings.database_url) as checkpointer,
    ):
        agent = build_graph(model, checkpointer, pool, settings)

        def hand_over_held() -> bool:
            with pool.connection() as conn:
                return hand_over_one_held(conn)

        # Each does one piece of work, or says that there is none
        jobs: list[Callable[[], bool]] = [
            lambda: send_one(pool, client, settings),
            hand_over_held,
            lambda: continue_one(
                pool, lambda ctx: run_agent(agent, pool, ctx, settings), settings
            ),
            AlertCheck(pool, settings),
        ]
        log.info("worker started")
        while not stop.received:
            busy = False
            for job in jobs:
                if stop.received:
                    break
                still_alive(pool)
                busy = job() or busy
            if not busy and not stop.received:
                time.sleep(IDLE_SECONDS)
    log.info("worker stopped")


def still_alive(pool: ConnectionPool) -> None:
    """For /health, see `Settings.worker_silent_seconds`."""
    with pool.connection() as conn:
        conn.execute(
            "insert into worker_status (name, seen_at) values ('worker', now())"
            " on conflict (name) do update set seen_at = excluded.seen_at"
        )


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)  # a line for every call
    run(load_settings(), StopSignal())
